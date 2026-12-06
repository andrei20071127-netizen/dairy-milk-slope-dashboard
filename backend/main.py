from __future__ import annotations

import json
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

from backend.cow_audit import build_cow_audit
from backend.cwa_weather import get_weather_bundle
from backend.milk_slope_predictor import fit_and_forecast_slope
from backend.microclimate import (
    ANALYSIS_END,
    ANALYSIS_START,
    add_milk_deviation_features,
    build_lag_response,
    compute_exposure_metrics,
    build_microclimate_comparison,
    load_barn_observations,
    load_station_observations,
    regression_summary,
)
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
import numpy as np
import pandas as pd

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
MILK_DIR = BASE_DIR / "output_milk"
CHART_DIR = BASE_DIR / "output_charts"
FRONTEND_DIR = BASE_DIR / "frontend"

app = FastAPI(title="牛群乳量與微氣候分析平台", version="2.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def classify_season(month: int) -> str:
  if month in (12, 1, 2, 3):
    return "冷季 (12–3月)"
  if month in (6, 7, 8, 9):
    return "熱季 (6–9月)"
  return "涼季 (4–5, 10–11月)"


def load_datasets() -> tuple[pd.DataFrame, pd.DataFrame, dict]:
  herd_path = MILK_DIR / "milk_daily_herd.csv"
  panel_path = MILK_DIR / "milk_panel_individual.csv"
  summary_path = MILK_DIR / "summary_for_demo.json"

  if not herd_path.exists():
    raise HTTPException(
        status_code=404, detail="找不到 output_milk/milk_daily_herd.csv"
    )

  herd = pd.read_csv(herd_path, parse_dates=["date"], encoding="utf-8-sig")
  herd["date"] = pd.to_datetime(herd["date"]).dt.normalize()
  herd = herd[
      herd["date"].between(ANALYSIS_START.normalize(), ANALYSIS_END.normalize())
  ].copy()
  herd["season"] = herd["date"].dt.month.map(classify_season)
  herd = herd.sort_values("date").reset_index(drop=True)
  herd["herd_prev_date"] = herd["date"].shift(1)
  herd["herd_day_gap"] = (
      herd["date"] - herd["herd_prev_date"]
  ).dt.days
  herd["herd_total_diff"] = herd["herd_total_milk"].diff()
  herd["herd_total_slope_per_day"] = (
      herd["herd_total_diff"] / herd["herd_day_gap"]
  )
  herd["mean_slope_per_day"] = (
      herd["herd_mean_milk"].diff() / herd["herd_day_gap"]
  )

  panel = pd.DataFrame()
  if panel_path.exists():
    panel = pd.read_csv(panel_path, parse_dates=["date"], encoding="utf-8-sig")
    panel["date"] = pd.to_datetime(panel["date"]).dt.normalize()
    panel["牛号"] = panel["牛号"].astype(str)
    panel = panel[
        panel["date"].between(ANALYSIS_START.normalize(), ANALYSIS_END.normalize())
    ].copy()
    panel["season"] = panel["date"].dt.month.map(classify_season)
    panel = panel.sort_values(["牛号", "date"]).reset_index(drop=True)
    panel["prev_date"] = panel.groupby("牛号")["date"].shift(1)
    panel["day_gap"] = (
        panel["date"] - panel["prev_date"]
    ).dt.days
    panel["milk_diff"] = (
        panel["daily_milk"] - panel.groupby("牛号")["daily_milk"].shift(1)
    )
    panel["milk_slope_per_day"] = panel["milk_diff"] / panel["day_gap"]
    panel = add_milk_deviation_features(panel)

  summary = (
      json.loads(summary_path.read_text(encoding="utf-8"))
      if summary_path.exists()
      else {}
  )
  return herd, panel, summary


@lru_cache(maxsize=1)
def load_exposure_metrics() -> pd.DataFrame:
  observations = load_barn_observations(DATA_DIR)
  metrics = compute_exposure_metrics(observations)
  if metrics.empty:
    return metrics
  return metrics[
      metrics["date"].between(
          ANALYSIS_START.normalize(), ANALYSIS_END.normalize()
      )
  ].reset_index(drop=True)


@lru_cache(maxsize=1)
def load_microclimate_data() -> dict:
  barn = load_barn_observations(DATA_DIR)
  station = load_station_observations(DATA_DIR)
  return build_microclimate_comparison(barn, station)


def current_microclimate_summary(summary: dict) -> dict:
  microclimate = dict(summary.get("microclimate_comparison") or {})
  comparison = load_microclimate_data()
  microclimate["available"] = comparison["available"]
  microclimate["has_station_comparison"] = comparison["available"]
  microclimate["delta"] = comparison["historical_delta"]
  if comparison["historical_delta"]:
    delta = comparison["historical_delta"]
    microclimate["plain_summary"] = (
        f"分析年度內共對齊 {delta['aligned_hours']} 小時；牛舍相對 CWA 外站"
        f" ΔTemp {delta['temp_diff_c']:+.2f}°C、ΔRH {delta['rh_diff_pct_pts']:+.2f} 個百分點、"
        f"ΔTHI {delta['thi_diff']:+.2f}；夜間 18:00–06:00 ΔTHI "
        f"{delta['night_18plus_thi_diff']:+.2f}。"
    )
  else:
    microclimate["plain_summary"] = (
        "分析年度內沒有可配對的舍內與 CWA 外站逐時資料。"
    )
  return microclimate


def load_night_heat_observations() -> pd.DataFrame:
  metrics = load_exposure_metrics().copy()
  if metrics.empty:
    return pd.DataFrame(columns=[
        "date", "night_mod_pct", "night_observations",
        "night_thi78_hours", "night_thi_below68_longest_hours",
    ])
  metrics.loc[
      metrics["night_observations"] < 4, "night_thi78_pct"
  ] = np.nan
  return metrics.rename(columns={
      "night_thi78_pct": "night_mod_pct",
  })


@app.get("/api/operations")
def get_operations():
  _, panel, _ = load_datasets()
  if panel.empty:
    return {
        "night_environment": None,
        "milk_data": None,
        "priority_cows": [],
        "night_heat_by_milk_date": [],
    }

  latest_milk_date = panel["date"].max()
  milk_data_age_days = (date.today() - latest_milk_date.date()).days
  milk_data = {
      "date": latest_milk_date.strftime("%Y-%m-%d"),
      "days_old": milk_data_age_days,
      "is_stale": milk_data_age_days > 1,
  }

  night_heat = load_night_heat_observations()
  available_nights = (
      night_heat.dropna(subset=["night_observations"])
      if not night_heat.empty else night_heat
  )
  night_environment = None
  if not available_nights.empty:
    latest = available_nights.iloc[-1]
    latest_date = latest["date"].date()
    days_old = (date.today() - latest_date).days
    night_pct = (
        round(float(latest["night_mod_pct"]), 1)
        if pd.notna(latest["night_mod_pct"])
        else None
    )
    if night_pct is None:
      status = "夜間樣本不足"
    elif night_pct >= 50:
      status = "高熱負荷，優先檢查降溫"
    elif night_pct > 0:
      status = "有夜間熱緊迫時段"
    else:
      status = "該夜未觀測到 THI ≥ 78"
    night_environment = {
        "date": latest_date.isoformat(),
        "days_old": days_old,
        "is_stale": days_old > 1,
        "night_heat_pct": night_pct,
        "observations": int(latest["night_observations"]),
        "status": status,
    }

  heat_for_milk = available_nights.copy()
  if not heat_for_milk.empty:
    heat_for_milk["milk_date"] = heat_for_milk["date"] + pd.Timedelta(days=1)
  night_heat_by_milk_date = [
      {
          "date": row["milk_date"].strftime("%Y-%m-%d"),
          "night_heat_pct": (
              round(float(row["night_mod_pct"]), 1)
              if pd.notna(row["night_mod_pct"])
              else None
          ),
          "observations": int(row["night_observations"]),
      }
      for _, row in heat_for_milk.iterrows()
  ]
  sensitivity = {}
  if not heat_for_milk.empty:
    matched = panel.merge(
        heat_for_milk[["milk_date", "night_mod_pct"]],
        left_on="date",
        right_on="milk_date",
        how="inner",
    )
    matched = matched[
        (matched["day_gap"] == 1)
        & matched["milk_slope_per_day"].notna()
        & matched["night_mod_pct"].notna()
    ]
    for cow_id, records in matched.groupby("牛号"):
      if len(records) < 15 or records["night_mod_pct"].nunique() < 2:
        continue
      slope, _ = np.polyfit(
          records["night_mod_pct"], records["milk_slope_per_day"], 1
      )
      if slope < 0:
        sensitivity[str(cow_id)] = {
            "slope_per_10pct": round(float(slope * 10), 3),
            "observations": int(len(records)),
        }

  priority_cows = []
  for cow_id, records in panel.groupby("牛号"):
    latest = records.sort_values("date").iloc[-1]
    gap = (
        int(latest["day_gap"])
        if pd.notna(latest["day_gap"])
        else None
    )
    latest_slope = (
        float(latest["milk_slope_per_day"])
        if pd.notna(latest["milk_slope_per_day"])
        else None
    )
    is_daily_drop = (
        latest["date"] == latest_milk_date
        and gap == 1
        and latest_slope is not None
        and latest_slope < -0.5
    )
    heat_result = sensitivity.get(str(cow_id))
    data_quality_flags = []
    lag_from_herd_days = int((latest_milk_date - latest["date"]).days)
    if lag_from_herd_days > 1:
      data_quality_flags.append(
          f"個體最新紀錄較群體基準早 {lag_from_herd_days} 天"
      )
    if gap is not None and gap > 1:
      data_quality_flags.append(f"個體乳量紀錄間隔 {gap} 天")
    audit_records = build_cow_audit(records, str(cow_id))
    recent_audit_records = [
        row for row in audit_records
        if row["date"]
        and pd.Timestamp(row["date"]) >= latest["date"] - pd.Timedelta(days=7)
    ]
    if recent_audit_records:
      latest_audit = max(
          recent_audit_records,
          key=lambda row: row["date"] or "",
      )
      audit_flags = latest_audit["flags"]
      if audit_flags:
        data_quality_flags.append(
            f"原始乳量候選異常（{latest_audit['date']}）："
            + "、".join(audit_flags)
        )
    if not is_daily_drop and heat_result is None and not data_quality_flags:
      continue

    priority_cows.append({
        "cow_id": str(cow_id),
        "date": latest["date"].strftime("%Y-%m-%d"),
        "milk_data_stale": milk_data["is_stale"],
        "milk_data_age_days": (
            date.today() - latest["date"].date()
        ).days,
        "daily_milk": (
            round(float(latest["daily_milk"]), 1)
            if pd.notna(latest["daily_milk"])
            else None
        ),
        "slope_per_day": (
            round(latest_slope, 2) if latest_slope is not None else None
        ),
        "day_gap": gap,
        "daily_drop_alert": is_daily_drop,
        "heat_sensitivity_per_10pct": (
            heat_result["slope_per_10pct"] if heat_result else None
        ),
        "sensitivity_observations": (
            heat_result["observations"] if heat_result else 0
        ),
        "data_quality_flags": data_quality_flags,
        "reasons": [
            *(
                ["最新單日斜率 < -0.5 kg/頭/天"]
                if is_daily_drop
                else []
            ),
            *(
                ["歷史資料顯示對夜間熱累積較敏感"]
                if heat_result
                else []
            ),
        ],
    })

  priority_cows.sort(
      key=lambda cow: (
          not cow["daily_drop_alert"],
          cow["heat_sensitivity_per_10pct"]
          if cow["heat_sensitivity_per_10pct"] is not None
          else 0,
          cow["slope_per_day"] if cow["slope_per_day"] is not None else 0,
      )
  )
  return {
      "night_environment": night_environment,
      "milk_data": milk_data,
      "night_heat_by_milk_date": night_heat_by_milk_date,
      "priority_cows": priority_cows,
      "thresholds": {
          "daily_drop_slope": -0.5,
          "minimum_sensitivity_observations": 15,
          "minimum_night_observations": 4,
      },
  }


@app.get("/api/cows")
def get_cow_list():
  _, panel, _ = load_datasets()
  if panel.empty or "牛号" not in panel.columns:
    return {"cows": []}
  return {"cows": sorted(panel["牛号"].dropna().unique().tolist())}


@app.get("/api/heat-metrics")
def get_heat_metrics(
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
):
  metrics = load_exposure_metrics()
  start = max(
      pd.to_datetime(start_date) if start_date else ANALYSIS_START,
      ANALYSIS_START,
  )
  end = min(
      pd.to_datetime(end_date) if end_date else ANALYSIS_END,
      ANALYSIS_END,
  )
  if start > end:
    raise HTTPException(status_code=400, detail="起始日期不能晚於結束日期")
  selected = metrics[metrics["date"].between(start, end)]
  rows = selected.replace({np.nan: None}).to_dict(orient="records")
  for row in rows:
    row["date"] = pd.Timestamp(row["date"]).strftime("%Y-%m-%d")
  return {
      "analysis_range": {
          "start": ANALYSIS_START.strftime("%Y-%m-%d"),
          "end": ANALYSIS_END.strftime("%Y-%m-%d"),
          "night_window": "18:00–翌日 06:00",
      },
      "sample_assumption": "每筆有效逐時感測值代表 1 小時；缺測時不補值、不延長連續時數。",
      "records": rows,
  }


@app.get("/api/lag-response")
def get_lag_response():
  herd, _, _ = load_datasets()
  exposure = load_exposure_metrics()
  outcomes = herd.rename(columns={"herd_mean_milk": "daily_milk"}).copy()
  outcomes["牛号"] = "全群"
  outcomes = add_milk_deviation_features(outcomes)
  return build_lag_response(exposure, outcomes)


@app.get("/api/cow-audit/{cow_id}")
def get_cow_audit(cow_id: str = "11025"):
  _, panel, _ = load_datasets()
  return {
      "cow_id": cow_id,
      "basis": "保留在個體 CSV 的原始日乳量及雙時段欄位；僅標記候選異常，不自動刪除或修正。",
      "records": build_cow_audit(panel, cow_id),
  }


@app.get("/api/session-analysis")
def get_session_analysis():
  _, panel, _ = load_datasets()
  exposure = load_exposure_metrics()
  if panel.empty:
    return {
        "available": False,
        "reason": "找不到個體乳量資料。",
        "records": [],
        "associations": [],
    }

  session_specs = [
      ("今天的产量 1", "今天挤奶时间 1"),
      ("今天的产量 2", "今天挤奶时间 2"),
  ]
  records = []
  for _, row in panel.iterrows():
    for milk_column, time_column in session_specs:
      if milk_column not in panel.columns or time_column not in panel.columns:
        continue
      milk = pd.to_numeric(row.get(milk_column), errors="coerce")
      time_value = row.get(time_column)
      parsed_time = pd.to_datetime(
          str(time_value), format="%H:%M:%S", errors="coerce"
      )
      if pd.isna(milk) or pd.isna(parsed_time):
        continue
      hour = int(parsed_time.hour)
      records.append({
          "Cow_ID": str(row["牛号"]),
          "Date": row["date"].strftime("%Y-%m-%d"),
          "Session_AM_PM": "AM" if hour < 12 else "PM",
          "milk_kg": round(float(milk), 3),
          "observed_time": str(time_value),
      })

  if not records:
    return {
        "available": False,
        "reason": "原始檔沒有可解析的今日擠乳時段與時間欄位。",
        "records": [],
        "associations": [],
    }

  session_frame = pd.DataFrame(records)
  session_frame["Date"] = pd.to_datetime(session_frame["Date"])
  daily_session = session_frame.groupby(
      ["Date", "Session_AM_PM"], as_index=False
  )["milk_kg"].mean()
  links = []
  for session, metric, shift in (
      ("PM", "thi72_excess_unit_hours", 0),
      ("AM", "night_thi78_excess_unit_hours", -1),
  ):
    rows = daily_session[daily_session["Session_AM_PM"] == session].copy()
    rows["exposure_date"] = rows["Date"] + pd.Timedelta(days=shift)
    joined = rows.merge(
        exposure[["date", metric]],
        left_on="exposure_date",
        right_on="date",
        how="inner",
    )
    association = regression_summary(joined[metric], joined["milk_kg"])
    association["points"] = [
        {
            "x": round(float(row[metric]), 4),
            "y": round(float(row["milk_kg"]), 4),
        }
        for _, row in joined[[metric, "milk_kg"]].dropna().iterrows()
    ]
    links.append({
        "session": session,
        "exposure": (
            "same-day THI ≥ 72 excess" if session == "PM"
            else "previous-night THI ≥ 78 excess"
        ),
        **association,
    })
  return {
      "available": True,
      "structure": "(Cow_ID, Date, Session_AM_PM)",
      "time_basis": "按資料中的擠乳時間分 AM（<12:00）／PM（≥12:00），沒有依欄位序號臆測。",
      "records": [
          {
              **record,
              "Date": pd.Timestamp(record["Date"]).strftime("%Y-%m-%d"),
          }
          for record in records
      ],
      "associations": links,
  }


@app.get("/api/weather")
def get_weather():
  return get_weather_bundle()


@app.get("/api/microclimate-comparison")
def get_microclimate_comparison():
  comparison = load_microclimate_data()
  return {
      "source": "data/weather_xinyi 月檔（CWA Multifield Hourly）與舍內逐時資料，依本地時間逐時配對",
      "historical_delta": comparison["historical_delta"],
      "barn_diurnal": comparison["diurnal"],
      "station_diurnal_available": comparison["available"],
      "station_diurnal_note": (
          f"年度有效配對 {comparison['aligned_hours']} 小時；日內線為每小時的年度平均，Δ 為舍內減外站。"
          if comparison["available"]
          else "分析年度內沒有可配對的舍內與外站逐時資料。"
      ),
  }


@app.get("/api/overview-summary")
def get_overview_summary():
  _, _, summary = load_datasets()
  return {
      "date_bounds": {
          "min": ANALYSIS_START.strftime("%Y-%m-%d"),
          "max": ANALYSIS_END.strftime("%Y-%m-%d"),
      },
      "microclimate": current_microclimate_summary(summary),
  }


@app.get("/api/overview")
def get_overview(
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    season: str = Query(default="全部季節"),
    cow_id: str = Query(default="ALL"),
    herd_size: int = Query(default=40, ge=1, le=2000),
    base_price: float = Query(default=34.0, ge=5.0, le=200.0),
):
  herd, panel, summary = load_datasets()
  min_d = ANALYSIS_START.strftime("%Y-%m-%d")
  max_d = ANALYSIS_END.strftime("%Y-%m-%d")

  s_dt = max(
      pd.to_datetime(start_date) if start_date else ANALYSIS_START,
      ANALYSIS_START,
  )
  e_dt = min(
      pd.to_datetime(end_date) if end_date else ANALYSIS_END,
      ANALYSIS_END,
  )
  if s_dt > e_dt:
    raise HTTPException(status_code=400, detail="起始日期不能晚於結束日期")

  # 依選擇對象（全群平均 或 單一牛號）決定明細來源
  available_data_range = None
  if cow_id != "ALL" and not panel.empty:
    individual_records = panel[panel["牛号"] == cow_id].copy()
    if not individual_records.empty:
      available_data_range = {
          "start": individual_records["date"].min().strftime("%Y-%m-%d"),
          "end": individual_records["date"].max().strftime("%Y-%m-%d"),
          "record_count": int(len(individual_records)),
      }
    target_df = individual_records
    target_df = target_df.rename(
        columns={
            "daily_milk": "milk_val",
            "milk_slope_per_day": "slope_val",
            "day_gap": "gap_val",
            "prev_date": "prev_date_val",
            "milk_deviation_7d": "milk_deviation_7d",
            "milk_deviation_cold_season": "milk_deviation_cold_season",
            "dim_adjusted_deviation": "dim_adjusted_deviation",
            "milk_7d_prior_mean": "milk_7d_prior_mean",
            "cold_season_baseline": "cold_season_baseline",
            "dim_parity_status": "dim_parity_status",
        }
    )
    target_label = f"個別牛號：{cow_id}"
  else:
    target_df = herd.copy()
    if not target_df.empty:
      available_data_range = {
          "start": target_df["date"].min().strftime("%Y-%m-%d"),
          "end": target_df["date"].max().strftime("%Y-%m-%d"),
          "record_count": int(len(target_df)),
      }
    herd_for_features = herd.rename(
        columns={"herd_mean_milk": "daily_milk"}
    ).copy()
    herd_for_features["牛号"] = "全群"
    herd_features = add_milk_deviation_features(herd_for_features)
    target_df = target_df.merge(
        herd_features[[
            "date", "milk_deviation_7d", "milk_deviation_cold_season",
            "dim_adjusted_deviation", "milk_7d_prior_mean",
            "cold_season_baseline", "dim_parity_status",
        ]],
        on="date",
        how="left",
    )
    target_df = target_df.rename(
        columns={
            "herd_mean_milk": "milk_val",
            "mean_slope_per_day": "slope_val",
            "herd_day_gap": "gap_val",
            "herd_prev_date": "prev_date_val",
        }
    )
    target_label = "全群每日平均"

  date_sub = target_df[
      (target_df["date"] >= s_dt) & (target_df["date"] <= e_dt)
  ].copy()
  available_seasons = sorted(date_sub["season"].dropna().unique().tolist())

  if season != "全部季節":
    filtered = date_sub[date_sub["season"] == season].copy()
    if not date_sub.empty and filtered.empty:
      raise HTTPException(
          status_code=400,
          detail=(
              f"所選日期區間（{s_dt.date()} ～ {e_dt.date()}，季別為"
              f" {'、'.join(available_seasons)}）與「{season}」不符"
          ),
      )
  else:
    filtered = date_sub

  heat_metrics = load_exposure_metrics()
  if not heat_metrics.empty:
    filtered = filtered.merge(heat_metrics, on="date", how="left")

  mult_map = (summary.get("assumptions") or {}).get(
      "season_price_multiplier"
  ) or {
      "冷季 (12–3月)": 0.96,
      "涼季 (4–5, 10–11月)": 1.00,
      "熱季 (6–9月)": 1.06,
  }
  active_season = (
      season
      if season != "全部季節"
      else (available_seasons[0] if available_seasons else "涼季 (4–5, 10–11月)")
  )
  eff_price = round(base_price * float(mult_map.get(active_season, 1.0)), 2)

  # 價值換算一律以全群該區間表現估算牧場影響
  herd_date_sub = herd[(herd["date"] >= s_dt) & (herd["date"] <= e_dt)]
  if season != "全部季節":
    herd_date_sub = herd_date_sub[herd_date_sub["season"] == season]
  valid_herd = herd_date_sub[herd_date_sub["herd_day_gap"] == 1]

  avg_slope = (
      float(valid_herd["mean_slope_per_day"].mean())
      if not valid_herd.empty
      else 0.0
  )
  drop_days = valid_herd[valid_herd["mean_slope_per_day"] < 0]
  neg_slope = (
      float(drop_days["mean_slope_per_day"].mean())
      if not drop_days.empty
      else None
  )

  def calc_pack(slope_val: float | None, cows: int):
    if slope_val is None:
      return None
    total_kg = slope_val * cows
    value_ntd = total_kg * eff_price
    total_ml = (total_kg / 1.03) * 1000.0
    return {
        "slope_per_cow": round(slope_val, 3),
        "total_kg": round(total_kg, 1),
        "value_ntd": round(value_ntd, 0),
        "bottles_936ml": round(total_ml / 936.0, 1),
        "bottles_1000ml": round(total_ml / 1000.0, 1),
        "cups_250ml": round(total_ml / 250.0, 0),
    }

  scale_comparison = []
  if neg_slope is not None:
    for size in [20, 40, 80, 120]:
      pack = calc_pack(neg_slope, size)
      scale_comparison.append({
          "herd_size": size,
          "loss_kg": abs(pack["total_kg"]),
          "loss_ntd": abs(pack["value_ntd"]),
          "loss_bottles_936": abs(pack["bottles_936ml"]),
      })

  records = [
      {
          "date": r["date"].strftime("%Y-%m-%d"),
          "prev_date": (
              pd.to_datetime(r["prev_date_val"]).strftime("%Y-%m-%d")
              if pd.notna(r["prev_date_val"])
              else None
          ),
          "season": r["season"],
          "target": target_label,
          "milk": (
              round(float(r["milk_val"]), 2) if pd.notna(r["milk_val"]) else None
          ),
          "slope": (
              round(float(r["slope_val"]), 3)
              if pd.notna(r["slope_val"])
              else None
          ),
          "day_gap": int(r["gap_val"]) if pd.notna(r["gap_val"]) else None,
          "valid_observations": (
              int(r["valid_observations"])
              if pd.notna(r.get("valid_observations")) else None
          ),
          "night_observations": (
              int(r["night_observations"])
              if pd.notna(r.get("night_observations")) else None
          ),
          "thi72_hours": (
              int(r["thi72_hours"]) if pd.notna(r.get("thi72_hours")) else None
          ),
          "thi72_pct": (
              float(r["thi72_pct"]) if pd.notna(r.get("thi72_pct")) else None
          ),
          "thi72_longest_hours": (
              int(r["thi72_longest_hours"])
              if pd.notna(r.get("thi72_longest_hours")) else None
          ),
          "thi72_excess_unit_hours": (
              float(r["thi72_excess_unit_hours"])
              if pd.notna(r.get("thi72_excess_unit_hours")) else None
          ),
          "thi78_hours": (
              int(r["thi78_hours"]) if pd.notna(r.get("thi78_hours")) else None
          ),
          "thi78_pct": (
              float(r["thi78_pct"]) if pd.notna(r.get("thi78_pct")) else None
          ),
          "thi78_longest_hours": (
              int(r["thi78_longest_hours"])
              if pd.notna(r.get("thi78_longest_hours")) else None
          ),
          "thi78_excess_unit_hours": (
              float(r["thi78_excess_unit_hours"])
              if pd.notna(r.get("thi78_excess_unit_hours")) else None
          ),
          "night_thi_below68_longest_hours": (
              int(r["night_thi_below68_longest_hours"])
              if pd.notna(r.get("night_thi_below68_longest_hours")) else None
          ),
          "night_thi78_hours": (
              int(r["night_thi78_hours"])
              if pd.notna(r.get("night_thi78_hours")) else None
          ),
          "night_thi78_pct": (
              float(r["night_thi78_pct"])
              if pd.notna(r.get("night_thi78_pct")) else None
          ),
          "night_thi78_excess_unit_hours": (
              float(r["night_thi78_excess_unit_hours"])
              if pd.notna(r.get("night_thi78_excess_unit_hours")) else None
          ),
          "milk_deviation_7d": (
              float(r["milk_deviation_7d"])
              if pd.notna(r.get("milk_deviation_7d")) else None
          ),
          "milk_deviation_cold_season": (
              float(r["milk_deviation_cold_season"])
              if pd.notna(r.get("milk_deviation_cold_season")) else None
          ),
          "dim_adjusted_deviation": (
              float(r["dim_adjusted_deviation"])
              if pd.notna(r.get("dim_adjusted_deviation")) else None
          ),
          "dim_parity_status": r.get(
              "dim_parity_status", "未校正：資料尚未提供 DIM/Parity"
          ),
      }
      for _, r in filtered.iterrows()
  ]

  return {
      "date_bounds": {"min": min_d, "max": max_d},
      "applied_range": {
          "start": s_dt.strftime("%Y-%m-%d"),
          "end": e_dt.strftime("%Y-%m-%d"),
          "season": season,
          "target_label": target_label,
      },
      "available_data_range": available_data_range,
      "effective_price_per_kg": eff_price,
      "microclimate": current_microclimate_summary(summary),
      "avg_daily_impact": calc_pack(avg_slope, herd_size),
      "drop_day_impact": calc_pack(neg_slope, herd_size),
      "scale_comparison": scale_comparison,
      "has_drop_days": neg_slope is not None,
      "records": records,
  }


@app.get("/api/forecast")
def get_forecast(
    horizon_days: int = Query(default=3, ge=1, le=7),
    temp_shift_c: float = Query(default=0.0, ge=-2.0, le=5.0),
    herd_size: int = Query(default=40, ge=1, le=2000),
    base_price: float = Query(default=34.0, ge=5.0, le=200.0),
    weather_basis: Literal["latest", "cwa"] = Query(default="latest"),
):
  herd, _, summary = load_datasets()
  weather_bundle = get_weather_bundle()
  external_forecasts = (
      weather_bundle["forecast"].get("data")
      if isinstance(weather_bundle["forecast"].get("data"), list)
      else []
  )
  latest_milk_date = herd["date"].max()
  target_dates = [
      (latest_milk_date + pd.Timedelta(days=step)).strftime("%Y-%m-%d")
      for step in range(1, horizon_days + 1)
  ]
  forecast_by_date = {row["date"]: row for row in external_forecasts}
  date_matched_weather = [forecast_by_date.get(day) for day in target_dates]
  matched_weather = (
      date_matched_weather
      if weather_basis == "cwa"
      else [None] * len(target_dates)
  )
  exposure = load_exposure_metrics()
  history = herd[["date", "mean_slope_per_day", "herd_day_gap"]].merge(
      exposure[["date", "thi72_excess_unit_hours"]],
      on="date",
      how="inner",
  )
  history = history[history["herd_day_gap"] == 1]
  association = regression_summary(
      history["thi72_excess_unit_hours"], history["mean_slope_per_day"]
  )
  typical_excess = (
      float(history["thi72_excess_unit_hours"].median())
      if not history.empty else None
  )
  microclimate = load_microclimate_data()
  barn_delta = float(
      (microclimate["historical_delta"] or {}).get("thi_diff", 0.0)
  )
  adjustments = []
  projected_weather = []
  for row in matched_weather:
    if row is None or typical_excess is None or association["slope"] is None:
      adjustments.append(0.0)
      projected_weather.append(None if row is None else {
          **row,
          "estimated_barn_thi": round(float(row["thi"]) + barn_delta, 2),
          "thi72_excess_proxy_unit_hours": None,
      })
      continue
    barn_thi = float(row["thi"]) + barn_delta
    excess_proxy = max(0.0, barn_thi - 72.0) * 24.0
    adjustments.append(
        float(association["slope"]) * (excess_proxy - typical_excess)
    )
    projected_weather.append({
        **row,
        "estimated_barn_thi": round(barn_thi, 2),
        "thi72_excess_proxy_unit_hours": round(excess_proxy, 2),
    })
  daily_weather = []
  for row in external_forecasts:
    barn_thi = float(row["thi"]) + barn_delta
    daily_weather.append({
        **row,
        "estimated_barn_thi": round(barn_thi, 2),
        "heat_risk_level": (
            "高熱負荷（THI≥78）" if barn_thi >= 78
            else "留意（THI≥72）" if barn_thi >= 72
            else "低於 THI 72"
        ),
    })
  forecast_dates = [row["date"] for row in daily_weather]
  as_of_date = date.today().isoformat()

  result = fit_and_forecast_slope(
      herd_df=herd,
      summary_data=summary,
      horizon_days=horizon_days,
      temp_shift_c=temp_shift_c,
      herd_size=herd_size,
      effective_price_per_kg=base_price,
      forecast_slope_adjustments=adjustments,
  )
  for forecast, weather in zip(result["forecasts"], projected_weather):
    forecast["weather"] = weather
  forecast_baseline = herd[
      (herd["herd_day_gap"] == 1) & herd["herd_mean_milk"].notna()
  ].tail(5)
  result["history_baseline"] = [
      {
          "date": row.date.strftime("%Y-%m-%d"),
          "milk_per_cow": round(float(row.herd_mean_milk), 2),
      }
      for row in forecast_baseline[["date", "herd_mean_milk"]].itertuples(index=False)
  ]
  matched_count = sum(row is not None for row in date_matched_weather)
  result["weather_forecast"] = {
      "station_id": weather_bundle["station_id"],
      "station_url": weather_bundle["station_url"],
      "forecast_source": weather_bundle["forecast"]["source"],
      "forecast_stale": weather_bundle["forecast"]["stale"],
      "forecast_warning": weather_bundle["forecast"]["warning"],
      "matched_days": matched_count,
      "weather_basis": weather_basis,
      "weather_adjusted": weather_basis == "cwa" and matched_count > 0,
      "weather_basis_note": (
          "CWA 模式只在預報日期與乳量預測日期相同時套用；"
          "日期未對齊時維持最新實測基準，不作日期平移。"
          if weather_basis == "cwa"
          else "目前使用最新乳量與歷史趨勢基準；CWA 天氣資料不調整乳量斜率。"
      ),
      "requested_days": len(target_dates),
      "daily_forecast": daily_weather,
      "available_future_days": sum(
          forecast_date > as_of_date for forecast_date in forecast_dates
      ),
      "forecast_date_range": (
          {"start": forecast_dates[0], "end": forecast_dates[-1]}
          if forecast_dates else None
      ),
      "observation": weather_bundle["observation"]["data"],
      "as_of_date": as_of_date,
      "milk_data_as_of": latest_milk_date.strftime("%Y-%m-%d"),
      "milk_data_age_days": max(0, (date.today() - latest_milk_date.date()).days),
      "milk_data_stale": (
          date.today() - latest_milk_date.date()
      ).days > 1,
      "projection_note": (
          f"推估基準資料截至 {latest_milk_date.strftime('%Y-%m-%d')}；"
          f"曲線為由該基準延伸的未來 {horizon_days} 天情境推估，非即時乳量觀測。"
      ),
      "barn_thi_delta_assumption": barn_delta,
      "barn_thi_delta_aligned_hours": microclimate["aligned_hours"],
      "heat_slope_association": association,
      "association_note": (
          "歷史描述性 OLS（THI≥72 超額時數對全群日斜率）；非因果估計。"
      ),
      "excess_proxy_note": (
          "以每日預報平均 THI 推估 max(THI−72, 0)×24，並加歷史舍內外平均 ΔTHI；"
          "不是逐時預報，且僅在預報日期與乳量預測日期相同時套用。"
      ),
  }
  return result


if CHART_DIR.exists():
  app.mount("/charts", StaticFiles(directory=str(CHART_DIR)), name="charts")

if FRONTEND_DIR.exists():
  app.mount(
      "/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static"
  )


@app.get("/api/research-gallery")
def get_research_gallery():
  glossary = [
      {
          "term": "THI（溫濕度指數）",
          "desc": (
              "結合氣溫與相對濕度評估熱緊迫的指標；一般以 THI 72"
              " 為留意起點、THI 78 為中度熱緊迫門檻。"
          ),
      },
      {
          "term": "每日乳量斜率（kg/頭/天）",
          "desc": (
              "當日乳量減去昨日乳量的變化幅度；負值代表較前一日下滑，低於"
              " -0.5 kg/頭/天 視為明顯下滑。"
          ),
      },
      {
          "term": "每日超標時數／最長連續時數",
          "desc": (
              "分別加總 THI ≥72 或 ≥78 的有效逐時觀測數，以及當日最長連續超標小時數；缺測不插補。"
          ),
      },
      {
          "term": "THI 超額累積（THI-unit-hours）",
          "desc": (
              "對每筆有效逐時觀測加總 max(THI−門檻, 0)；分別以 72 與 78 為門檻，呈現超標幅度與持續時間。"
          ),
      },
      {
          "term": "夜間散熱（18:00–翌日 06:00）",
          "desc": (
              "夜間 THI <68 的最長連續小時數。跨日以 18:00 所在日期標記；每筆感測值代表 1 小時，缺測會中斷連續時數。"
          ),
      },
      {
          "term": "乳量偏差與 DIM/Parity 校正",
          "desc": (
              "前 7 個曆日的有效乳量平均與冷季（12–3 月）個體基準偏差；DIM/Parity 欄位尚未提供，因此校正欄留空、不宣稱已校正。"
          ),
      },
      {
          "term": "L0–L7 延遲關聯",
          "desc": (
              "Lk 將日期 t−k 的熱負荷與日期 t 的乳量偏差配對；呈現 Pearson r、OLS 斜率 95% CI、R²、p-value 與有效日期數。"
          ),
      },
  ]

  chart_guides = {
      "diurnal_heating_cooling.png": {
          "title": "牛舍內外 24 小時升溫、散熱與 THI 落差",
          "metrics": "逐時中度熱緊迫佔比（78 ≤ THI < 89）；逐時 ΔTHI 中位數（舍內 − 外站）",
          "description": (
              "上圖比較牛舍內與信義外站在一天 0–23 時的中度熱緊迫時段比例；"
              "下圖顯示每小時舍內 THI 減去外站 THI 的中位數。正 ΔTHI 表示該時段牛舍"
              "的熱負荷指數通常高於外站。"
          ),
          "interpretation": (
              "比較兩條佔比曲線何時開始上升、何時回落，再看下方 ΔTHI 是否在清晨"
              "或傍晚仍為正值。佔比高代表更多觀測時段超過 THI 78，不代表當日有相同比例"
              "的牛隻受到影響；時段差異可用來定位升溫和散熱較慢的時窗。"
          ),
          "management_use": (
              "將高佔比時段與風扇、噴霧或通風設備的啟停紀錄對照，檢視改善是否縮短"
              "高 THI 時間，以及傍晚至夜間是否仍有熱滯留。"
          ),
          "research_use": (
              "比較舍內外逐時分布與 ΔTHI 中位數；若要估計處置效果，需再納入日期、"
              "季節、設備運轉和樣本數等因素，不能僅憑曲線推論因果。"
          ),
          "takeaway": "用同一個 24 小時時鐘，定位熱緊迫最常出現及舍內外差距最大的時段。",
      },
      "monthly_24h_thi_curves.png": {
          "title": "各月份舍內外 24 小時平均 THI 曲線",
          "metrics": "每月逐時平均 THI；THI 72 與 78 參考線；10:00–15:00 日間區段",
          "description": (
              "每個小圖代表一個月份，橫軸為小時、縱軸為該月該時段平均 THI。藍線是"
              "舍內平均，虛線為有對齊資料時的外站平均；水平線 THI 72、78 是熱緊迫"
              "參考門檻，陰影標出 10:00–15:00。"
          ),
          "interpretation": (
              "比較曲線超過 72 或 78 的起訖時間與連續長度，以及各月份和舍內外的差異。"
              "若夜間仍高於參考線，代表該月夜間也有持續熱負荷；逐時平均不代表每一筆"
              "個別觀測都超標。"
          ),
          "management_use": (
              "用來安排季節性降溫措施與夜間通風檢查，特別留意高 THI 維持到晚間的月份；"
              "實際啟動門檻仍應配合牛群狀況與牧場設備。"
          ),
          "research_use": (
              "可作為月份和時段的描述性比較；比較前需確認各月資料涵蓋時數、缺值與"
              "舍內外資料對齊狀況，避免將採樣差異誤認為季節效應。"
          ),
          "takeaway": "比較各月高於 THI 72／78 的時段，可辨識熱負荷季節性及夜間延續情形。",
      },
      "herd_milk_slope_timeline.png": {
          "title": "全群每頭乳量、7 日均線與每日斜率時間序列",
          "metrics": "每日每頭平均乳量（kg/頭）；7 日滾動平均；斜率（kg/頭/天）；前晚 THI ≥ 78 佔比 > 50% 標記",
          "description": (
              "上圖為全群每日每頭平均乳量及 7 日滾動平均；粉紅底色標出前一晚 18:00"
              "後 THI ≥ 78 的觀測佔比大於 50% 的日期。下圖為相鄰有效日的乳量差分斜率。"
          ),
          "interpretation": (
              "上圖看乳量水準與均線是否持續改變；下圖斜率大於零表示較前日增加，小於零"
              "表示減少。多日負斜率比單日波動更值得追查。粉紅底色是前夜熱環境標記，"
              "不等同證明熱緊迫造成乳量變化。"
          ),
          "management_use": (
              "將持續負斜率日期與飼料、健康、繁殖、擠乳及環控紀錄交叉檢查；若負斜率"
              "與高夜間熱負荷反覆同時出現，可優先檢查夜間散熱、飲水和風扇運作。"
          ),
          "research_use": (
              "7 日均線用於降低日常雜訊，斜率以相鄰日資料計算；解讀時需留意缺日、"
              "群體組成改變及日乳量平均值分母是否一致。"
          ),
          "takeaway": "乳量水準呈現產出，日斜率呈現變化方向；兩者合看有助於及早發現下滑。",
      },
      "individual_milk_slope_timeline.png": {
          "title": "代表性高產牛隻個別乳量與斜率時間序列",
          "metrics": "個別日乳量（左軸，kg）；每日乳量斜率（右軸，kg/天）；依平均乳量選出代表牛",
          "description": (
              "每個小圖是一頭代表牛：深色線為日乳量，橘色線為相鄰有效日乳量斜率。"
              "圖表依資料期間平均乳量排序選出代表牛（最多 6 頭），並非隨機抽樣或全體牛隻。"
          ),
          "interpretation": (
              "乳量線觀察個體產出水準及長期變化，斜率線觀察短期增減；不同牛隻的乳量"
              "尺度不同，應以各自趨勢為主，不宜直接用斜率線高度跨牛排名。"
          ),
          "management_use": (
              "可作為個體追蹤起點：對照斜率持續轉負的牛號，檢查健康、採食、泌乳期"
              "與飼養紀錄；不要只依單日斜率採取處置。"
          ),
          "research_use": (
              "由於選圖偏向高平均產乳量的牛隻，不能代表低產牛或整體牛群。正式分析應"
              "使用完整個體資料，並控制泌乳天數、胎次、健康狀況及重複量測。"
          ),
          "takeaway": "用個體曲線找出全群平均可能掩蓋的差異，但此圖只呈現代表性高產牛。",
      },
      "herd_night_heat_vs_slope.png": {
          "title": "前晚夜間熱累積與全群隔日乳量斜率",
          "metrics": "前一日 18:00 後 THI ≥ 78 佔比；隔日每頭平均斜率；分級箱型圖及有效日數",
          "description": (
              "左圖每點代表一個有效日期，橫軸是前晚中度熱緊迫佔比，縱軸是隔日全群"
              "每頭乳量斜率；資料足夠時加上線性趨勢與相關係數。右圖依夜間佔比"
              "分為 0%、0–25%、25–60% 和 >60%，呈現各組隔日斜率分布與平均值。"
          ),
          "interpretation": (
              "左圖趨勢線向下表示樣本中夜間熱緊迫佔比增加時，隔日斜率傾向降低；"
              "相關係數描述線性關聯，不代表因果。右圖箱體反映分布與離散程度，需同時"
              "看各組 n 值；空組或小樣本不宜過度解讀。"
          ),
          "management_use": (
              "若高佔比組的隔日斜率分布較差，可將夜間環控列為檢查項目，並持續監測"
              "風扇、噴霧、通風及夜間舍內 THI。"
          ),
          "research_use": (
              "僅使用乳量與微氣候日期相鄰且有效的觀測。應處理日期的時間自相關，並控制"
              "季節、日間熱負荷、群體組成及其他混雜因子後再估計效應。"
          ),
          "takeaway": "檢視夜間熱緊迫程度和隔日乳量變化是否同向變動，並以分組樣本數衡量證據。",
      },
      "individual_night_heat_slopes.png": {
          "title": "個別牛隻夜間熱累積敏感度比較",
          "metrics": "每增加 10 個百分點夜間 THI ≥ 78 佔比的斜率變化；0% 與 ≥50% 夜間佔比日的平均斜率",
          "description": (
              "左圖依每頭牛的線性回歸係數排序，顯示夜間中度熱緊迫佔比每增加 10 個"
              "百分點時，隔日乳量斜率的估計變化量。右圖比較最敏感的 8 頭牛在 0% 與"
              "≥50% 夜間熱緊迫日的平均斜率。每頭牛至少需有 15 筆有效觀測才納入。"
          ),
          "interpretation": (
              "左圖負值表示樣本中的夜間熱佔比越高，該牛隔日斜率傾向越低；右圖兩組"
              "差異是描述性平均，且各組筆數可能不同。回歸斜率不是個體因果效應，亦受"
              "觀測期間和其他未控制因素影響。"
          ),
          "management_use": (
              "可把負向敏感度較大的牛列入觀察名單，配合個體健康、採食、泌乳期及環控"
              "紀錄確認，再安排個別巡查；不應只憑排序診斷或淘汰牛隻。"
          ),
          "research_use": (
              "個體樣本數門檻為 n ≥ 15；建議報告每牛有效筆數與不確定性，並用混合效應"
              "模型或個體固定效果評估異質性，避免把不穩定的單牛係數當成確定敏感度。"
          ),
          "takeaway": "個體間的估計反應可能不同；把排序當作後續查證線索，而不是定論。",
      },
      "night_heat_drop_probability.png": {
          "title": "夜間熱累積分級、隔日下滑機率與季節差異",
          "metrics": "夜間 THI ≥ 78 佔比分級（0%、0–60%、>60%）；全群斜率 < 0 與 < -0.5 kg/頭/天",
          "description": (
              "左圖比較全群在三種前晚熱累積分級下的隔日乳量下降機率（斜率 < 0）"
              "與明顯下降機率（全群斜率 < -0.5 kg/頭/天）。右圖按冷、涼、熱季拆分"
              "個體牛日的隔日下降機率，柱上標示該組有效牛日數。"
          ),
          "interpretation": (
              "機率是樣本中符合下降定義的比例，不是預測模型輸出的個別風險。比較柱高時"
              "也要看 n 值；不同季節的氣候、泌乳階段和樣本組成可能不同。全群明顯下降"
              "門檻與個體牛日統計不是同一個分析層級。"
          ),
          "management_use": (
              "可用於辨識值得加強監測的夜間熱累積級別與季節，並規劃環控與乳量追蹤；"
              "若高風險組樣本少，先累積更多資料再調整管理策略。"
          ),
          "research_use": (
              "事件以隔日前後相鄰的有效日計算；分季節比較宜提供信賴區間或正式檢定，"
              "並考慮同一牛隻重複觀測、月份和季節乳價等因素。圖表中的發生率本身不含乳價計算。"
          ),
          "takeaway": "將全群與個體層級、夜間分級與季節拆開看，避免把不同定義的機率混為一談。",
      },
      "production_recovery_lag1_3.png": {
          "title": "全群明顯下滑事件後 Lag 1–3 斜率與乳量回復",
          "metrics": "事件定義：斜率 < -0.5 kg/頭/天；前晚夜間佔比 >60% 分組；後續 1–3 日斜率與累計乳量差",
          "description": (
              "左圖呈現明顯下降事件後第 1、2、3 日的平均乳量斜率，並按事件前晚夜間"
              "THI ≥ 78 佔比是否大於 60% 分組。右圖顯示各 Lag 日乳量相對事件日的"
              "平均累計差（kg/頭）。"
          ),
          "interpretation": (
              "左圖斜率往零或正值移動，表示後續單日乳量變化有改善；右圖仍低於零，"
              "表示該 Lag 日平均乳量仍低於事件日基準。斜率改善不一定代表累計產量已回到"
              "事件日水準。"
          ),
          "management_use": (
              "可作為下滑事件後的追蹤視窗，觀察接下來數日是否回穩；若持續低迷，結合"
              "個體健康、採食與設備紀錄進一步查因。"
          ),
          "research_use": (
              "事件日以全群相鄰日斜率低於 -0.5 定義；分組依前一日夜間佔比 >60%。"
              "同一時段可能有重疊事件，缺少後續資料的事件也會影響各 Lag 樣本數；"
              "此圖不等同生理恢復或因果證據。"
          ),
          "takeaway": "分開閱讀斜率回升與乳量累計差，確認改善速度及是否真正回到事件日產量。",
      },
  }

  def describe_chart(filename: str) -> tuple[str, str, str]:
    lower = filename.lower()
    if "monthly" in lower and ("thi" in lower or "hour" in lower):
      return (
          f"各月份 24 小時 THI 曲線（{filename}）",
          "指標：月平均 THI、24 小時曲線、THI 72 / 78 門檻、10:00–15:00 時段",
          "對照各月份 0–23 小時 THI 變化與跨越 72／78 門檻的時段，辨識熱季與高熱負荷月份。",
      )
    if "diurnal" in lower or "heating" in lower or "cooling" in lower:
      return (
          f"牛舍微氣候 24 小時日內節奏（{filename}）",
          "指標：中度熱緊迫佔比（78 ≤ THI < 89, %）、ΔTHI 中位數（舍內 − 外站）",
          "對比牛舍內部與外部氣象站逐時中度熱緊迫佔比及 ΔTHI 柱狀圖，掌握上午升溫與傍晚餘熱滯留節奏。",
      )
    if "individual" in lower:
      return (
          f"個別牛隻夜間熱緊迫敏感度（{filename}）",
          "指標：每 +10% 夜間熱緊迫之隔日斜率變化、0% vs. ≥50% 夜間熱累積隔日斜率",
          "比較不同牛號對夜間熱緊迫的敏感度差異，並聚焦高敏感牛隻在無熱緊迫與高熱累積日的表現。",
      )
    if "slope" in lower and "milk" in lower:
      return (
          f"全群乳量走勢與每日斜率變化（{filename}）",
          "指標：每日每頭平均乳量、7 日滾動平均、每日斜率（kg/頭/天）、夜間熱緊迫底色",
          "結合乳量水準線、7 日均線與每日斜率柱狀圖，對照夜間高熱緊迫出現時機與乳量波動。",
      )
    if "probability" in lower or "prrobability" in lower or "乳價" in filename:
      return (
          f"乳量下滑機率與季節乳價對照（{filename}）",
          "指標：隔日下降機率（斜率 < 0）、明顯下降機率（斜率 < -0.5）、冷／涼／熱季分組",
          "對照不同夜間熱累積程度與季節分組下的乳量下滑發生率，結合季節乳價評估風險與價值。",
      )
    if "回復" in filename or "recovery" in lower:
      return (
          f"乳量下降後 Lag 1～3 回復軌跡（{filename}）",
          "指標：Lag +1／+2／+3 平均單日斜率、相對下降日累計乳量變化（kg/頭）",
          "追蹤乳量下滑後 1～3 天的斜率回升與累計乳量回補情形，並比較前晚高夜間熱累積與否的差異。",
      )
    return (
        f"{Path(filename).stem}",
        "指標：專題分析圖表",
        "由 output_charts 自動載入之分析圖檔。",
    )

  chart_paths = {}
  if CHART_DIR.exists():
    chart_paths.update({path.name: path for path in CHART_DIR.glob("*.png")})
  legacy_diurnal_chart = BASE_DIR / "diurnal_heating_cooling.png"
  if legacy_diurnal_chart.is_file():
    chart_paths[legacy_diurnal_chart.name] = legacy_diurnal_chart

  charts = []
  for filename in sorted(chart_paths):
    if filename in chart_guides:
      guide = chart_guides[filename]
    else:
      title, metrics, takeaway = describe_chart(filename)
      guide = {
          "title": title,
          "metrics": metrics,
          "description": "此圖檔位於 output_charts/，尚未設定專屬圖表說明。",
          "interpretation": "請依圖中的標題、座標軸、單位及圖例判讀。",
          "management_use": "請結合牧場現場紀錄與其他指標，不宜單獨據此作成管理決策。",
          "research_use": "分析前請確認指標定義、樣本數、缺值和分析期間。",
          "takeaway": takeaway,
      }
    charts.append({
        "file": filename,
        **guide,
        "url": f"/api/research-gallery/charts/{filename}",
    })

  return {"glossary": glossary, "charts": charts}


@app.get("/api/research-gallery/charts/{filename}")
def get_research_chart(filename: str):
  if Path(filename).name != filename or not filename.endswith(".png"):
    raise HTTPException(status_code=404, detail="找不到圖表")

  chart_path = CHART_DIR / filename
  if filename == "diurnal_heating_cooling.png":
    chart_path = BASE_DIR / filename
  if not chart_path.is_file():
    raise HTTPException(status_code=404, detail="找不到圖表")
  return FileResponse(str(chart_path), media_type="image/png")

if FRONTEND_DIR.exists():
  app.mount(
      "/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static"
  )


@app.get("/")
def serve_index():
  index_file = FRONTEND_DIR / "index.html"
  if index_file.exists():
    return FileResponse(str(index_file))
  return {"message": "找不到 frontend/index.html"}