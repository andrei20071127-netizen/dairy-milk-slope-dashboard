from pathlib import Path
import re
import numpy as np
import pandas as pd

BASE_DIR = Path(__file__).resolve().parent
MILK_DIR = BASE_DIR / "data" 
OUT_DIR = BASE_DIR / "output_milk"
OUT_DIR.mkdir(exist_ok=True)

MIN_MILK_KG = 0.5
MAX_MILK_KG = 80.0
MAD_WINDOW_DAYS = 14
MAD_SCALE = 1.4826
ROBUST_Z_THRESHOLD = 3.5
ZERO_MAD_DELTA_KG = 3.0
enable_ampm_check = False


def find_milk_csvs(search_dir: Path) -> list[Path]:
  files = [
      p
      for p in search_dir.rglob("*.csv")
      if p.name.lower().startswith("milkproduction")
  ]
  return sorted(files)

def load_single_milk_csv(csv_path: Path) -> pd.DataFrame:
  raw = csv_path.read_bytes()
  for enc in ("gb18030", "utf-8", "latin1"):
    try:
      text = raw.decode(enc, errors="strict")
      break
    except UnicodeDecodeError:
      continue

  lines = text.splitlines()
  if len(lines) < 6:
    return pd.DataFrame()

  # 優先從第一列「日期: YY.MM.DD」抓日期，抓不到再從檔名 YYMMDD 解析
  m_date = re.search(r"日期:\s*(\d{2})\.(\d{2})\.(\d{2})", lines[0])
  if m_date:
    yy, mm, dd = m_date.groups()
    rec_date = pd.to_datetime(f"20{yy}-{mm}-{dd}", format="%Y-%m-%d")
  else:
    m_file = re.search(r"(\d{6})", csv_path.stem)
    if not m_file:
      return pd.DataFrame()
    rec_date = pd.to_datetime(f"20{m_file.group(1)}", format="%Y%m%d")

  header = [c.strip() for c in lines[4].split(",")]
  rows = [
      [c.strip() for c in line.split(",")][: len(header)]
      for line in lines[5:]
      if line.strip()
  ]
  df = pd.DataFrame(rows, columns=header)
  df["date"] = rec_date
  df["source_file"] = csv_path.name

  num_cols = [
      "昨天的产量 1",
      "今天的产量 1",
      "昨天的产量 2",
      "今天的产量 2",
      "昨天总奶量",
      "今天总奶量",
      "7天的平均产量",
      "平均奶量 14",
      "平均奶量 21",
      "平均奶量 30",
  ]
  for col in num_cols:
    if col in df.columns:
      df[col] = pd.to_numeric(df[col], errors="coerce")

  return df


def _median_absolute_deviation(values: np.ndarray) -> float:
  median = np.median(values)
  return float(np.median(np.abs(values - median)))


def _robust_z_score(
    values: pd.Series, median: pd.Series, mad: pd.Series
) -> pd.Series:
  result = pd.Series(np.nan, index=values.index, dtype=float)
  has_reference = values.notna() & median.notna() & mad.notna()
  zero_mad = has_reference & mad.eq(0)
  # MAD-zero rows use the absolute-difference fallback rather than a z-score.
  result.loc[zero_mad] = 0.0

  nonzero_mad = has_reference & mad.gt(0)
  with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
    scores = (
        values.loc[nonzero_mad] - median.loc[nonzero_mad]
    ) / (MAD_SCALE * mad.loc[nonzero_mad])
  result.loc[nonzero_mad] = scores.where(np.isfinite(scores))
  return result


def annotate_milk_quality(panel: pd.DataFrame) -> pd.DataFrame:
  """Add audit and modeling flags without dropping any individual-day rows."""
  result = panel.copy().reset_index(drop=True)
  cow_groups = result.groupby("牛号", sort=False)
  result["gap_days"] = cow_groups["date"].diff().dt.days

  milk = pd.to_numeric(result["daily_milk"], errors="coerce")
  finite_milk = milk.where(np.isfinite(milk))
  result["daily_delta"] = (
      finite_milk.groupby(result["牛号"], sort=False)
      .diff()
      .where(result["gap_days"].eq(1))
  )
  result["daily_delta"] = result["daily_delta"].where(
      np.isfinite(result["daily_delta"])
  )
  result["physical_out_of_range"] = (
      milk.lt(MIN_MILK_KG) | milk.gt(MAX_MILK_KG)
  ).fillna(False).astype(bool)
  result["needs_new_lactation_check"] = (
      result["gap_days"].ge(7).fillna(False).astype(bool)
  )
  result["segment_id"] = (
      result["needs_new_lactation_check"]
      .groupby(result["牛号"], sort=False)
      .cumsum()
      .add(1)
      .astype(int)
  )

  valid_milk = milk.where(milk.between(MIN_MILK_KG, MAX_MILK_KG))
  previous_milk = valid_milk.groupby(result["牛号"], sort=False).shift(1)
  valid_delta = result["daily_delta"].where(
      valid_milk.notna() & previous_milk.notna()
  )

  references = {
      "cow_level_median_14d": pd.Series(np.nan, index=result.index),
      "cow_level_mad_14d": pd.Series(np.nan, index=result.index),
      "delta_median_14d": pd.Series(np.nan, index=result.index),
      "delta_mad_14d": pd.Series(np.nan, index=result.index),
  }
  grouped_indices = result.groupby("牛号", sort=False).groups.values()
  for indices in grouped_indices:
    dates = pd.DatetimeIndex(result.loc[indices, "date"]).normalize()
    daily_index = pd.date_range(dates.min(), dates.max(), freq="D")

    for values, median_name, mad_name in (
        (valid_milk.loc[indices], "cow_level_median_14d", "cow_level_mad_14d"),
        (valid_delta.loc[indices], "delta_median_14d", "delta_mad_14d"),
    ):
      daily_values = pd.Series(values.to_numpy(), index=dates).reindex(daily_index)
      rolling = daily_values.rolling(MAD_WINDOW_DAYS, min_periods=1)
      past_median = rolling.median().shift(1)
      past_mad = rolling.apply(
          _median_absolute_deviation, raw=True
      ).shift(1)
      references[median_name].loc[indices] = past_median.reindex(dates).to_numpy()
      references[mad_name].loc[indices] = past_mad.reindex(dates).to_numpy()

  for name, values in references.items():
    result[name] = values

  result["cow_mad_is_zero"] = (
      result["cow_level_mad_14d"].eq(0)
      & result["cow_level_median_14d"].notna()
      & valid_milk.notna()
  ).astype(bool)
  result["delta_mad_is_zero"] = (
      result["delta_mad_14d"].eq(0)
      & result["delta_median_14d"].notna()
      & valid_delta.notna()
  ).astype(bool)
  result["cow_level_rz"] = _robust_z_score(
      valid_milk, result["cow_level_median_14d"], result["cow_level_mad_14d"]
  )
  result["delta_rz"] = _robust_z_score(
      valid_delta, result["delta_median_14d"], result["delta_mad_14d"]
  )

  cow_zero_mad_outlier = (
      result["cow_mad_is_zero"]
      & (valid_milk - result["cow_level_median_14d"]).abs().ge(
          ZERO_MAD_DELTA_KG
      )
  )
  delta_zero_mad_outlier = (
      result["delta_mad_is_zero"]
      & (valid_delta - result["delta_median_14d"]).abs().ge(
          ZERO_MAD_DELTA_KG
      )
  )
  result["cow_level_outlier"] = (
      result["cow_level_rz"].abs().ge(ROBUST_Z_THRESHOLD)
      | cow_zero_mad_outlier
  ).fillna(False).astype(bool)
  result["delta_outlier"] = (
      result["delta_rz"].abs().ge(ROBUST_Z_THRESHOLD)
      | delta_zero_mad_outlier
  ).fillna(False).astype(bool)

  # Cohort deviation is retained for audit only and is not used as a flag.
  herd_daily_delta = result.groupby("date")["daily_delta"].transform("median")
  result["herd_delta_diff"] = result["daily_delta"] - herd_daily_delta
  result["herd_delta_diff"] = result["herd_delta_diff"].where(
      np.isfinite(result["herd_delta_diff"])
  )

  result["is_outlier_modeling"] = (
      result["physical_out_of_range"]
      | result["cow_level_outlier"]
      | result["delta_outlier"]
  ).astype(bool)
  result["needs_record_audit"] = (
      result["is_outlier_modeling"] | result["needs_new_lactation_check"]
  ).astype(bool)

  reason_flags = (
      ("physical_out_of_range", result["physical_out_of_range"]),
      ("cow_level_mad_outlier", result["cow_level_outlier"]),
      ("daily_delta_mad_outlier", result["delta_outlier"]),
      ("needs_new_lactation_check", result["needs_new_lactation_check"]),
  )
  result["outlier_reason"] = [
      "|".join(reason for reason, flags in reason_flags if flags.iloc[index])
      for index in result.index
  ]
  return result


def build_milk_datasets(milk_dir: Path):
  files = find_milk_csvs(milk_dir)
  frames = [load_single_milk_csv(p) for p in files]
  frames = [f for f in frames if not f.empty]
  if not frames:
    raise FileNotFoundError(f"在 {milk_dir} 找不到有效的 Milkproduction*.csv")

  panel = pd.concat(frames, ignore_index=True)
  panel = panel.dropna(subset=["牛号", "date"]).sort_values(["牛号", "date"])
  panel = panel.drop_duplicates(subset=["牛号", "date"], keep="last").reset_index(
      drop=True
  )

  # 個體逐日乳量與斜率（kg/天，考量缺漏日 day_gap）
  g = panel.groupby("牛号", group_keys=False)
  panel["prev_date"] = g["date"].shift(1)
  panel["day_gap"] = (panel["date"] - panel["prev_date"]).dt.days
  panel["daily_milk"] = panel["今天总奶量"]
  panel["milk_diff"] = g["daily_milk"].diff()
  panel["milk_slope_per_day"] = np.where(
      panel["day_gap"] > 0, panel["milk_diff"] / panel["day_gap"], np.nan
  )

  for k in (1, 2, 3):
    panel[f"milk_lag{k}"] = g["daily_milk"].shift(k)
    panel[f"slope_lag{k}"] = g["milk_slope_per_day"].shift(k)

  panel = annotate_milk_quality(panel)

  # 全群逐日彙總
  daily_herd = (
      panel.groupby("date", as_index=False)
      .agg(
          cow_count=("牛号", "nunique"),
          herd_total_milk=("daily_milk", "sum"),
          herd_mean_milk=("daily_milk", "mean"),
          herd_median_milk=("daily_milk", "median"),
          herd_std_milk=("daily_milk", "std"),
          mean_slope_per_day=("milk_slope_per_day", "mean"),
          median_slope_per_day=("milk_slope_per_day", "median"),
      )
      .sort_values("date")
      .reset_index(drop=True)
  )
  daily_herd["herd_prev_date"] = daily_herd["date"].shift(1)
  daily_herd["herd_day_gap"] = (
      daily_herd["date"] - daily_herd["herd_prev_date"]
  ).dt.days
  daily_herd["herd_total_diff"] = daily_herd["herd_total_milk"].diff()
  daily_herd["herd_total_slope_per_day"] = np.where(
      daily_herd["herd_day_gap"] > 0,
      daily_herd["herd_total_diff"] / daily_herd["herd_day_gap"],
      np.nan,
  )

  return panel, daily_herd


def print_quality_validation(panel: pd.DataFrame) -> None:
  print("\n=== 乳量資料品質驗證 ===")
  print("MAD = 0 觸發比例：")
  print("  cow_mad_is_zero.mean():", panel["cow_mad_is_zero"].mean())
  print("  delta_mad_is_zero.mean():", panel["delta_mad_is_zero"].mean())

  numeric_columns = [
      "daily_delta",
      "cow_level_rz",
      "delta_rz",
      "herd_delta_diff",
  ]
  print("數值安全性（是否含 inf / -inf）：")
  for column in numeric_columns:
    values = pd.to_numeric(panel[column], errors="coerce").to_numpy(dtype=float)
    print(f"  {column}: {bool(np.isinf(values).any())}")

  print("指定牛號 MAD = 0 觸發筆數：")
  for cow_id in ("11109", "11112", "11119"):
    cow_rows = panel[panel["牛号"].astype(str).str.replace(r"\.0$", "", regex=True) == cow_id]
    print(
        f"  {cow_id}: cow_mad_is_zero={int(cow_rows['cow_mad_is_zero'].sum())}, "
        f"delta_mad_is_zero={int(cow_rows['delta_mad_is_zero'].sum())}"
    )

  print("指定牛號 segment_id 分段：")
  for cow_id in ("11203", "11207"):
    cow_rows = panel[
        panel["牛号"].astype(str).str.replace(r"\.0$", "", regex=True) == cow_id
    ]
    print(f"  {cow_id}:")
    if cow_rows.empty:
      print("    無資料")
      continue
    segments = (
        cow_rows.groupby("segment_id", as_index=False)
        .agg(
            start_date=("date", "min"),
            end_date=("date", "max"),
            record_count=("date", "size"),
        )
        .sort_values("segment_id")
    )
    for row in segments.itertuples(index=False):
      print(
          f"    segment_id={row.segment_id}, "
          f"{row.start_date:%Y-%m-%d} ~ {row.end_date:%Y-%m-%d}, "
          f"筆數={row.record_count}"
      )


if __name__ == "__main__":
  milk_panel, daily_herd = build_milk_datasets(MILK_DIR)
  print_quality_validation(milk_panel)
  print("成功讀取檔案數／日期數：", daily_herd["date"].nunique(), "天")
  print(
      "日期範圍：",
      daily_herd["date"].min().date(),
      "~",
      daily_herd["date"].max().date(),
  )
  print("個體逐日總筆數：", len(milk_panel))
  print("\n=== 全群每日乳量與斜率（前 10 天）===")
  print(
      daily_herd[[
          "date",
          "cow_count",
          "herd_total_milk",
          "herd_mean_milk",
          "herd_total_slope_per_day",
          "mean_slope_per_day",
      ]]
      .head(10)
      .to_string(index=False)
  )

  milk_panel.to_csv(OUT_DIR / "milk_panel_individual.csv", index=False)
  daily_herd.to_csv(OUT_DIR / "milk_daily_herd.csv", index=False)
  print("\n已輸出至：", OUT_DIR)