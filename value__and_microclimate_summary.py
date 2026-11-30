from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
from typing import Any

import numpy as np
import pandas as pd

from data_cleaning import clean_single_internal_excel

try:
  from thi_analysis import cal_thi
except ImportError:
  from thi_analysis import calc_thi as cal_thi

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
MILK_OUT_DIR = BASE_DIR / "output_milk"
MILK_OUT_DIR.mkdir(exist_ok=True)


@dataclass
class EconomicAssumptions:
  """乳量與日常牛奶價值換算假設（可依牧場與市場現況調整）。"""

  herd_size: int = 40
  milk_price_per_kg: float = 34.0
  season_price_multiplier: dict[str, float] = None
  milk_density_kg_per_l: float = 1.03
  bottle_1l_ml: float = 1000.0
  bottle_936ml_ml: float = 936.0
  cup_ml: float = 250.0

  def __post_init__(self) -> None:
    if self.season_price_multiplier is None:
      self.season_price_multiplier = {
          "冷季 (12–3月)": 0.96,
          "涼季 (4–5, 10–11月)": 1.00,
          "熱季 (6–9月)": 1.06,
      }


def get_season(month: int) -> str:
  if month in (12, 1, 2, 3):
    return "冷季 (12–3月)"
  if month in (6, 7, 8, 9):
    return "熱季 (6–9月)"
  return "涼季 (4–5, 10–11月)"


def _classify_source(file_path: Path, df: pd.DataFrame) -> str:
  """辨識檔案屬於外部氣象站（station）或牛舍內部（barn）。"""
  path_text = str(file_path).lower()
  name = file_path.name.lower()
  cols_text = " ".join(str(c).lower() for c in df.columns)
  combined = f"{path_text} {name} {cols_text}"

  station_keywords = [
      "weather_xinyi",
      "xinyi",
      "weather",
      "氣象",
      "測站",
      "cwa",
      "station",
      "室外",
      "戶外",
      "outdoor",
  ]
  barn_keywords = ["牛舍", "舍內", "barn", "indoor", "溫濕度", "溫溼度"]

  if any(k in combined for k in station_keywords):
    return "station"
  if any(k in combined for k in barn_keywords):
    return "barn"
  return "unknown"


def _read_text_lines(path: Path) -> list[str]:
  for enc in ("utf-8-sig", "cp950", "big5", "latin1"):
    try:
      return path.read_text(encoding=enc, errors="strict").splitlines()
    except Exception:
      continue
  return path.read_text(encoding="utf-8-sig", errors="replace").splitlines()


def _parse_mh_hourly_file(path: Path) -> pd.DataFrame | None:
  """解析 CWA/MH 小時資料（支援逗號分隔 '# stno, yyyymmddhh, TX01, RH01' 與定寬格式）。"""
  lines = _read_text_lines(path)

  header_line: str | None = None
  data_lines: list[str] = []
  for line in lines:
    stripped = line.strip()
    if not stripped or stripped.startswith("*"):
      continue
    if stripped.startswith("#"):
      header_line = stripped
    else:
      data_lines.append(line)

  if not header_line or not data_lines:
    return None

  body_header = header_line.lstrip("#").strip()
  missing_tokens = {
      "",
      "na",
      "--",
      "...",
      "-999",
      "-9991",
      "-9996",
      "-9997",
      "-9998",
      "-9999",
  }

  # 1. 逗號分隔格式（例如: stno, yyyymmddhh,     TX01,     RH01）
  if "," in body_header:
    col_names = [c.strip() for c in body_header.split(",") if c.strip()]
    low_cols = [c.lower() for c in col_names]

    time_col_idx = next(
        (
            i
            for i, c in enumerate(low_cols)
            if c in ("yyyymmddhh", "datetime", "time", "obsdate")
            or "time" in c
            or "date" in c
        ),
        1 if len(col_names) > 1 else 0,
    )
    temp_col_idx = next(
        (
            i
            for i, c in enumerate(low_cols)
            if c.startswith("tx") or "temp" in c or "溫度" in c or "氣溫" in c
        ),
        None,
    )
    rh_col_idx = next(
        (
            i
            for i, c in enumerate(low_cols)
            if c.startswith("rh") or "humid" in c or "濕度" in c or "溼度" in c
        ),
        None,
    )

    if temp_col_idx is None or rh_col_idx is None:
      return None

    rows: list[dict[str, Any]] = []
    for line in data_lines:
      s = line.strip()
      if not s or s.startswith("*"):
        continue
      parts = [p.strip() for p in s.split(",")]
      if len(parts) <= max(time_col_idx, temp_col_idx, rh_col_idx):
        continue

      raw_time = re.sub(r"\D", "", parts[time_col_idx])
      if len(raw_time) == 10:
        dt = pd.to_datetime(raw_time, format="%Y%m%d%H", errors="coerce")
      else:
        dt = pd.to_datetime(parts[time_col_idx], errors="coerce")
      if pd.isna(dt):
        continue

      t_str = parts[temp_col_idx].lower()
      rh_str = parts[rh_col_idx].lower()
      if t_str in missing_tokens or rh_str in missing_tokens:
        continue

      t_val = pd.to_numeric(parts[temp_col_idx], errors="coerce")
      rh_val = pd.to_numeric(parts[rh_col_idx], errors="coerce")
      if (
          pd.isna(t_val)
          or pd.isna(rh_val)
          or t_val < -50
          or t_val > 60
          or rh_val < 0
          or rh_val > 100
      ):
        continue

      rows.append({"datetime": dt, "Temp": float(t_val), "RH": float(rh_val)})

    return pd.DataFrame(rows) if rows else None

  # 2. 定寬格式備援
  field_names = [
      body_header[i : i + 9].strip()
      for i in range(0, len(body_header), 9)
      if body_header[i : i + 9].strip()
  ]
  temp_idx = next(
      (
          i
          for i, f in enumerate(field_names)
          if "tx" in f.lower() or "temp" in f.lower() or "溫度" in f
      ),
      None,
  )
  rh_idx = next(
      (
          i
          for i, f in enumerate(field_names)
          if "rh" in f.lower() or "humid" in f.lower() or "濕度" in f or "溼度" in f
      ),
      None,
  )
  if temp_idx is None or rh_idx is None:
    return None

  rows = []
  for line in data_lines:
    if len(line) < 17:
      continue
    time_chunk = line[7:17].strip()
    dt = pd.to_datetime(time_chunk, format="%Y%m%d%H", errors="coerce")
    if pd.isna(dt):
      continue
    obs_area = line[17:]
    vals: list[float] = []
    for i in range(0, len(obs_area), 9):
      cell = obs_area[i : i + 9].strip()
      if cell.lower() in missing_tokens:
        vals.append(np.nan)
      else:
        num = pd.to_numeric(cell, errors="coerce")
        vals.append(float(num) if pd.notna(num) else np.nan)

    if temp_idx >= len(vals) or rh_idx >= len(vals):
      continue
    t_val, rh_val = vals[temp_idx], vals[rh_idx]
    if (
        pd.isna(t_val)
        or pd.isna(rh_val)
        or t_val < -50
        or t_val > 60
        or rh_val < 0
        or rh_val > 100
    ):
      continue
    rows.append({"datetime": dt, "Temp": t_val, "RH": rh_val})

  return pd.DataFrame(rows) if rows else None


def _load_weather_or_climate_file(path: Path) -> pd.DataFrame | None:
  """先嘗試 MH 格式；再走既有清潔函式；最後容錯讀 CSV。"""
  if "weather_xinyi" in str(path).lower() or path.suffix.lower() == ".csv":
    mh_df = _parse_mh_hourly_file(path)
    if mh_df is not None and not mh_df.empty:
      return mh_df

  try:
    cleaned = clean_single_internal_excel(path)
    if cleaned is not None and not cleaned.empty:
      return cleaned
  except Exception:
    pass

  for enc in ("utf-8-sig", "cp950", "big5", "latin1"):
    try:
      raw = pd.read_csv(path, encoding=enc)
      if raw is not None and not raw.empty:
        return raw
    except Exception:
      continue

  return None


def _normalize_climate_columns(df: pd.DataFrame) -> pd.DataFrame | None:
  """將不同來源的欄位統一整理為 datetime、Temp、RH。"""
  sub = df.copy()

  if "datetime" not in sub.columns:
    time_candidates = [
        c
        for c in sub.columns
        if any(
            k in str(c).lower()
            for k in ("datetime", "time", "date", "時間", "日期")
        )
    ]
    if time_candidates:
      sub["datetime"] = pd.to_datetime(sub[time_candidates[0]], errors="coerce")

  if "Temp" not in sub.columns:
    temp_candidates = [
        c
        for c in sub.columns
        if any(k in str(c).lower() for k in ("temp", "溫度", "氣溫"))
    ]
    if temp_candidates:
      sub["Temp"] = pd.to_numeric(sub[temp_candidates[0]], errors="coerce")

  if "RH" not in sub.columns:
    rh_candidates = [
        c
        for c in sub.columns
        if any(k in str(c).lower() for k in ("rh", "humid", "濕度", "溼度"))
    ]
    if rh_candidates:
      sub["RH"] = pd.to_numeric(sub[rh_candidates[0]], errors="coerce")

  if not {"datetime", "Temp", "RH"}.issubset(sub.columns):
    return None

  sub["datetime"] = pd.to_datetime(sub["datetime"], errors="coerce")
  sub["Temp"] = pd.to_numeric(sub["Temp"], errors="coerce")
  sub["RH"] = pd.to_numeric(sub["RH"], errors="coerce")
  sub = sub.dropna(subset=["datetime", "Temp", "RH"]).copy()
  return sub if not sub.empty else None


def analyze_barn_vs_station(data_dir: Path) -> dict[str, Any]:
  """比對牛舍內部與氣象站溫濕度及 THI 落差，輸出專業指標與白話解說。"""
  weather_dir = data_dir / "weather_xinyi"
  all_excel = list(data_dir.rglob("*.xlsx")) + list(data_dir.rglob("*.xls"))
  all_csv = list(weather_dir.rglob("*.csv")) if weather_dir.exists() else []
  candidates = sorted(set(all_excel + all_csv))

  files: list[Path] = []
  for p in candidates:
    if p.name.startswith("~$"):
      continue
    in_xinyi = "weather_xinyi" in str(p).lower()
    has_kw = any(k in p.name for k in ("溫濕度", "溫溼度", "氣象", "測站"))
    if in_xinyi or has_kw:
      files.append(p)

  barn_frames: list[pd.DataFrame] = []
  station_frames: list[pd.DataFrame] = []
  unlabeled_frames: list[pd.DataFrame] = []
  skipped_files: list[str] = []

  for f in files:
    raw = _load_weather_or_climate_file(f)
    if raw is None or raw.empty:
      skipped_files.append(f.name)
      continue

    sub = _normalize_climate_columns(raw)
    if sub is None or sub.empty:
      skipped_files.append(f.name)
      continue

    sub["thi"] = cal_thi(sub["Temp"], sub["RH"])
    sub["hour"] = sub["datetime"].dt.hour
    sub["source_file"] = f.name

    role = _classify_source(f, sub)
    if role == "station":
      station_frames.append(sub)
    elif role == "barn":
      barn_frames.append(sub)
    else:
      unlabeled_frames.append(sub)

  if not barn_frames and unlabeled_frames:
    barn_frames = unlabeled_frames

  station_files = sorted({
      str(v)
      for df_item in station_frames
      if "source_file" in df_item.columns
      for v in df_item["source_file"].dropna().unique()
  })
  print("[Info] 辨識到的氣象站檔案數量：", len(station_files))
  if skipped_files:
    print("[Info] 略過無法解析的檔案：", skipped_files)

  if not barn_frames:
    return {
        "available": False,
        "plain_summary": "目前尚未找到可用的牛舍溫濕度資料。",
        "metrics": {},
    }

  barn_df = pd.concat(barn_frames, ignore_index=True)
  barn_night = barn_df[barn_df["hour"] >= 18]

  barn_metrics = {
      "n_records": int(len(barn_df)),
      "source_files": sorted(barn_df["source_file"].unique().tolist()),
      "temp_mean": round(float(barn_df["Temp"].mean()), 2),
      "rh_mean": round(float(barn_df["RH"].mean()), 1),
      "thi_mean": round(float(barn_df["thi"].mean()), 2),
      "thi_ge_78_pct": round(float((barn_df["thi"] >= 78).mean() * 100), 1),
      "night_18plus_thi_mean": (
          round(float(barn_night["thi"].mean()), 2)
          if not barn_night.empty
          else None
      ),
      "night_18plus_thi_ge_78_pct": (
          round(float((barn_night["thi"] >= 78).mean() * 100), 1)
          if not barn_night.empty
          else None
      ),
  }

  if not station_frames:
    plain_text = (
        f"牛舍內部平均溫度 {barn_metrics['temp_mean']}°C、平均濕度"
        f" {barn_metrics['rh_mean']}%、平均 THI {barn_metrics['thi_mean']}；"
        f"傍晚 18:00 後 THI ≥ 78 的時間佔比約"
        f" {barn_metrics['night_18plus_thi_ge_78_pct']}%。"
        "（目前尚未成功解析出外部氣象站檔案。）"
    )
    return {
        "available": True,
        "has_station_comparison": False,
        "plain_summary": plain_text,
        "barn": barn_metrics,
        "station": None,
        "delta": None,
        "skipped_files": skipped_files,
    }

  station_df = pd.concat(station_frames, ignore_index=True)
  station_night = station_df[station_df["hour"] >= 18]

  station_metrics = {
      "n_records": int(len(station_df)),
      "source_files": station_files,
      "temp_mean": round(float(station_df["Temp"].mean()), 2),
      "rh_mean": round(float(station_df["RH"].mean()), 1),
      "thi_mean": round(float(station_df["thi"].mean()), 2),
      "thi_ge_78_pct": round(float((station_df["thi"] >= 78).mean() * 100), 1),
      "night_18plus_thi_mean": (
          round(float(station_night["thi"].mean()), 2)
          if not station_night.empty
          else None
      ),
      "night_18plus_thi_ge_78_pct": (
          round(float((station_night["thi"] >= 78).mean() * 100), 1)
          if not station_night.empty
          else None
      ),
  }

  b_hourly = barn_df.groupby(barn_df["datetime"].dt.floor("h")).agg(
      barn_temp=("Temp", "mean"),
      barn_rh=("RH", "mean"),
      barn_thi=("thi", "mean"),
  )
  s_hourly = station_df.groupby(station_df["datetime"].dt.floor("h")).agg(
      station_temp=("Temp", "mean"),
      station_rh=("RH", "mean"),
      station_thi=("thi", "mean"),
  )
  aligned = b_hourly.join(s_hourly, how="inner")

  delta_temp = (
      round(float((aligned["barn_temp"] - aligned["station_temp"]).mean()), 2)
      if not aligned.empty
      else round(barn_metrics["temp_mean"] - station_metrics["temp_mean"], 2)
  )
  delta_rh = (
      round(float((aligned["barn_rh"] - aligned["station_rh"]).mean()), 1)
      if not aligned.empty
      else round(barn_metrics["rh_mean"] - station_metrics["rh_mean"], 1)
  )
  delta_thi = (
      round(float((aligned["barn_thi"] - aligned["station_thi"]).mean()), 2)
      if not aligned.empty
      else round(barn_metrics["thi_mean"] - station_metrics["thi_mean"], 2)
  )

  aligned_night = aligned[aligned.index.hour >= 18]
  delta_night_thi = (
      round(
          float(
              (aligned_night["barn_thi"] - aligned_night["station_thi"]).mean()
          ),
          2,
      )
      if not aligned_night.empty
      else None
  )

  delta_metrics = {
      "aligned_hours": int(len(aligned)),
      "temp_diff_c": delta_temp,
      "rh_diff_pct_pts": delta_rh,
      "thi_diff": delta_thi,
      "night_18plus_thi_diff": delta_night_thi,
  }

  temp_phrase = (
      f"高出 {delta_temp:+.2f}°C"
      if delta_temp >= 0
      else f"低 {abs(delta_temp):.2f}°C"
  )
  thi_phrase = (
      f"高出 {delta_thi:+.2f} THI"
      if delta_thi >= 0
      else f"低 {abs(delta_thi):.2f} THI"
  )
  night_phrase = (
      f"傍晚 18:00 後牛舍 THI 平均比氣象站 {delta_night_thi:+.2f}，"
      if delta_night_thi is not None
      else ""
  )

  plain_text = (
      f"牛舍內部平均氣溫比外部氣象站{temp_phrase}、體感熱緊迫指數（THI）{thi_phrase}；"
      f"{night_phrase}"
      "白話來說，不能只看氣象站預報就以為牛隻很涼快，牛舍內遮蔽與散熱累積會讓體感落差更明顯。"
  )

  return {
      "available": True,
      "has_station_comparison": True,
      "plain_summary": plain_text,
      "barn": barn_metrics,
      "station": station_metrics,
      "delta": delta_metrics,
      "skipped_files": skipped_files,
  }


def translate_milk_change_to_value(
    delta_milk_per_cow_kg: float,
    assumptions: EconomicAssumptions,
    season: str = "涼季 (4–5, 10–11月)",
    label: str = "單日平均乳量變化",
) -> dict[str, Any]:
  """將每頭乳量變化（kg/頭）轉譯為全群公斤數、產值（元）與日常鮮奶瓶數／杯數。"""
  mult = assumptions.season_price_multiplier.get(season, 1.0)
  effective_price = assumptions.milk_price_per_kg * mult

  total_herd_kg = delta_milk_per_cow_kg * assumptions.herd_size
  value_ntd = total_herd_kg * effective_price

  total_liters = total_herd_kg / assumptions.milk_density_kg_per_l
  total_ml = total_liters * 1000.0

  bottles_1000ml = total_ml / assumptions.bottle_1l_ml
  bottles_936ml = total_ml / assumptions.bottle_936ml_ml
  cups_250ml = total_ml / assumptions.cup_ml

  direction = "增加" if total_herd_kg >= 0 else "減少"
  abs_kg = abs(total_herd_kg)
  abs_val = abs(value_ntd)
  abs_1000 = abs(bottles_1000ml)
  abs_936 = abs(bottles_936ml)
  abs_cups = abs(cups_250ml)

  everyday_text = (
      f"以 {assumptions.herd_size} 頭牛、乳價約 {effective_price:.1f} 元/kg 估算，"
      f"{label}讓全群生乳{direction}約 {abs_kg:.1f} kg"
      f"（產值{direction}約 {abs_val:,.0f} 元）；"
      f"白話換算相當於每天少／多約 {abs_936:.0f} 瓶（936 mL）"
      f"或 {abs_1000:.0f} 瓶（1,000 mL）鮮乳，約 {abs_cups:.0f} 杯（250 mL）鮮奶的原料。"
  )

  return {
      "label": label,
      "season": season,
      "herd_size": assumptions.herd_size,
      "effective_price_per_kg": round(effective_price, 2),
      "delta_milk_per_cow_kg": round(delta_milk_per_cow_kg, 3),
      "total_herd_milk_kg": round(total_herd_kg, 2),
      "estimated_value_ntd": round(value_ntd, 0),
      "equiv_bottles_936ml": round(bottles_936ml, 1),
      "equiv_bottles_1000ml": round(bottles_1000ml, 1),
      "equiv_cups_250ml": round(cups_250ml, 1),
      "everyday_summary": everyday_text,
  }


def build_summary_payload(
    data_dir: Path = DATA_DIR,
    milk_out_dir: Path = MILK_OUT_DIR,
    assumptions: EconomicAssumptions | None = None,
) -> dict[str, Any]:
  if assumptions is None:
    assumptions = EconomicAssumptions()

  microclimate = analyze_barn_vs_station(data_dir)

  herd_path = milk_out_dir / "milk_daily_herd.csv"
  economic_items: dict[str, Any] = {}

  if herd_path.exists():
    herd = pd.read_csv(herd_path, parse_dates=["date"]).sort_values("date")
    valid = herd[herd["herd_day_gap"] == 1].copy()
    valid["season"] = valid["date"].dt.month.map(get_season)

    overall_slope = (
        float(valid["mean_slope_per_day"].mean()) if not valid.empty else 0.0
    )
    neg_slope = (
        float(
            valid.loc[valid["mean_slope_per_day"] < 0, "mean_slope_per_day"].mean()
        )
        if (valid["mean_slope_per_day"] < 0).any()
        else 0.0
    )

    economic_items["overall_avg_daily_slope"] = translate_milk_change_to_value(
        overall_slope,
        assumptions,
        season="涼季 (4–5, 10–11月)",
        label="全群平均每日乳量斜率",
    )
    economic_items["avg_drop_day_slope"] = translate_milk_change_to_value(
        neg_slope,
        assumptions,
        season="熱季 (6–9月)",
        label="乳量下滑日的平均單日跌幅（熱季基準）",
    )

    by_season = {}
    for s_name, grp in valid.groupby("season", observed=False):
      s_slope = (
          float(grp["mean_slope_per_day"].mean()) if not grp.empty else 0.0
      )
      by_season[str(s_name)] = translate_milk_change_to_value(
          s_slope,
          assumptions,
          season=str(s_name),
          label=f"{s_name}平均每日斜率",
      )
    economic_items["by_season"] = by_season

  return {
      "assumptions": asdict(assumptions),
      "microclimate_comparison": microclimate,
      "economic_translation": economic_items,
  }


if __name__ == "__main__":
  payload = build_summary_payload()
  out_json = MILK_OUT_DIR / "summary_for_demo.json"
  with open(out_json, "w", encoding="utf-8") as f:
    json.dump(payload, f, ensure_ascii=False, indent=2)

  print("=== 1. 氣象站 vs. 牛舍內部摘要 ===")
  print(payload["microclimate_comparison"]["plain_summary"])

  print("\n=== 2. 乳量變化 → 產值與日常牛奶價值換算 ===")
  for key, item in payload["economic_translation"].items():
    if key == "by_season":
      for s_key, s_item in item.items():
        print(f"[{s_key}] {s_item['everyday_summary']}")
    else:
      print(f"[{key}] {item['everyday_summary']}")

  print(f"\n已匯出 JSON 摘要至：{out_json}")