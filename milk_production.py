from pathlib import Path
import re
import numpy as np
import pandas as pd

BASE_DIR = Path(__file__).resolve().parent
MILK_DIR = BASE_DIR / "data" 
OUT_DIR = BASE_DIR / "output_milk"
OUT_DIR.mkdir(exist_ok=True)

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


if __name__ == "__main__":
  milk_panel, daily_herd = build_milk_datasets(MILK_DIR)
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