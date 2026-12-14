from __future__ import annotations

import math
import random
from typing import Any

import pandas as pd

from backend.alert_rules import (
    ALERT_THRESHOLDS,
    FORECAST_RECORD_FIELDS,
    apply_alert_rules,
)

SIMULATION_SCENARIOS = {
    "normal": {
        "label": "正常波動",
        "mean_temp_c": 18.5,
        "temp_amplitude_c": 3.0,
        "mean_rh_pct": 67.0,
    },
    "heat_stress": {
        "label": "熱緊迫超標",
        "mean_temp_c": 29.0,
        "temp_amplitude_c": 3.0,
        "mean_rh_pct": 76.0,
    },
    "milk_drop": {
        "label": "明顯乳量下滑",
        "mean_temp_c": 18.5,
        "temp_amplitude_c": 3.0,
        "mean_rh_pct": 67.0,
    },
    "data_gap": {
        "label": "資料缺漏／日期未對齊",
        "mean_temp_c": 23.0,
        "temp_amplitude_c": 3.0,
        "mean_rh_pct": 69.0,
    },
}


def _temperature_humidity_profile(
    scenario: str, forecast_day: int, seed: int
) -> tuple[list[float | None], list[float | None], list[float | None]]:
    profile = SIMULATION_SCENARIOS[scenario]
    rng = random.Random(seed + forecast_day * 997)
    temperatures: list[float | None] = []
    humidities: list[float | None] = []
    thi_values: list[float | None] = []
    for hour in range(24):
        temperature = (
            profile["mean_temp_c"]
            + profile["temp_amplitude_c"] * math.cos((hour - 14) * math.pi / 12)
            + rng.uniform(-0.25, 0.25)
        )
        humidity = max(
            35.0,
            min(95.0, profile["mean_rh_pct"] - max(0.0, temperature - 20) * 0.35
                + rng.uniform(-2.0, 2.0)),
        )
        if scenario == "data_gap" and hour < 8:
            temperatures.append(None)
            humidities.append(None)
            thi_values.append(None)
            continue
        temp_f = 1.8 * temperature + 32.0
        thi = temp_f - (0.55 - 0.0055 * humidity) * (temp_f - 58.0)
        temperatures.append(round(temperature, 2))
        humidities.append(round(humidity, 1))
        thi_values.append(round(thi, 2))
    return temperatures, humidities, thi_values


def _scenario_extra_change_for(
    scenario: str, cow_index: int, day_index: int, seed: int
) -> float:
    rng = random.Random(seed + cow_index * 1009 + day_index * 101)
    if scenario == "heat_stress":
        change = -0.22 - 0.08 * day_index + rng.uniform(-0.04, 0.04)
    elif scenario == "milk_drop":
        change = -0.68 + rng.uniform(-0.06, 0.04)
    elif scenario == "normal":
        change = 0.02 * math.sin(cow_index + day_index) + rng.uniform(-0.04, 0.04)
    else:
        change = -0.12 + rng.uniform(-0.04, 0.04)
    return round(change, 3)


def _scenario_component_label(scenario: str) -> str:
    return {
        "normal": "合成正常波動（非實測）",
        "heat_stress": "合成熱緊迫額外變化（非實測因果）",
        "milk_drop": "合成乳量下滑額外變化（原因未指定）",
        "data_gap": "合成資料缺漏情境額外變化",
    }[scenario]


def _individual_history_baselines(
    panel: pd.DataFrame,
    cow_ids: set[str],
    baseline_date: pd.Timestamp,
) -> list[dict[str, Any]]:
    history = panel[panel["date"] <= baseline_date]
    return [
        {
            "cow_id": str(cow_id),
            "records": [
                {
                    "date": row["date"].strftime("%Y-%m-%d"),
                    "milk_kg": round(float(row["daily_milk"]), 2),
                }
                for _, row in history[history["牛号"].astype(str) == cow_id]
                .sort_values("date")
                .tail(7)
                .iterrows()
            ],
        }
        for cow_id in sorted(cow_ids)
    ]


def generate_simulation_forecast(
    panel: pd.DataFrame,
    baseline_date: Any,
    days: int = 7,
    scenario: str = "all",
    seed: int = 42,
    forecast_start_date: Any | None = None,
    physiological_projection: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if scenario != "all" and scenario not in SIMULATION_SCENARIOS:
        raise ValueError(f"未知模擬情境：{scenario}")
    if not 1 <= int(days) <= 7:
        raise ValueError("模擬天數必須介於 1 至 7 天")
    if panel.empty:
        raise ValueError("沒有可用的個體乳量基準資料")

    baseline = pd.Timestamp(baseline_date).normalize()
    forecast_start = (
        pd.Timestamp(forecast_start_date).normalize()
        if forecast_start_date is not None
        else baseline + pd.Timedelta(days=1)
    )
    if forecast_start <= baseline:
        raise ValueError("模擬推估起始日必須晚於乳量基準日")
    milk = panel.copy()
    milk["date"] = pd.to_datetime(milk["date"]).dt.normalize()
    milk["daily_milk"] = pd.to_numeric(milk["daily_milk"], errors="coerce")
    milk = milk.dropna(subset=["牛号", "date", "daily_milk"])
    scenarios = list(SIMULATION_SCENARIOS) if scenario == "all" else [scenario]
    cows: list[tuple[str, pd.Timestamp, float]] = []
    for cow_id, records in milk[milk["date"] <= baseline].groupby("牛号", sort=True):
        latest = records.sort_values("date").iloc[-1]
        baseline_milk = float(latest["daily_milk"])
        if baseline_milk < ALERT_THRESHOLDS["minimum_baseline_milk_kg"]:
            continue
        cows.append((str(cow_id), latest["date"], baseline_milk))

    if not cows:
        raise ValueError("找不到基準乳量至少 5 kg/頭的個體")

    records: list[dict[str, Any]] = []
    cumulative_changes: dict[tuple[str, str], float] = {}
    for scenario_id in scenarios:
        for day_index in range(1, int(days) + 1):
            forecast_date = forecast_start + pd.Timedelta(days=day_index - 1)
            temperatures, humidities, thi = _temperature_humidity_profile(
                scenario_id, day_index, seed
            )
            for cow_index, (cow_id, milk_date, baseline_milk) in enumerate(cows):
                scenario_extra_change = _scenario_extra_change_for(
                    scenario_id, cow_index, day_index, seed
                )
                change_key = (scenario_id, cow_id)
                previous_changes = cumulative_changes.get(change_key, 0.0)
                cow_projection = (
                    (physiological_projection or {}).get("cows", {}).get(cow_id)
                )
                expected_yields = (
                    cow_projection.get("expected_yields", {})
                    if cow_projection else {}
                )
                expected_natural_yield = expected_yields.get(
                    forecast_date.strftime("%Y-%m-%d")
                )
                if cow_projection and expected_natural_yield is not None:
                    prior_expected = (
                        float(cow_projection["baseline_expected_yield"])
                        if day_index == 1
                        else float(expected_yields.get(
                            (forecast_date - pd.Timedelta(days=1)).strftime("%Y-%m-%d"),
                            cow_projection["baseline_expected_yield"],
                        ))
                    )
                    natural_change = float(expected_natural_yield) - prior_expected
                    cumulative_natural_change = (
                        float(expected_natural_yield)
                        - float(cow_projection["baseline_expected_yield"])
                    )
                else:
                    natural_change = None
                    cumulative_natural_change = 0.0
                slope = round((natural_change or 0.0) + scenario_extra_change, 3)
                aligned = (baseline - milk_date).days <= 1
                scenario_change_total = previous_changes + scenario_extra_change
                record = {
                    "source": "simulation",
                    "is_simulated": True,
                    "scenario": scenario_id,
                    "baseline_date": baseline.strftime("%Y-%m-%d"),
                    "forecast_date": forecast_date.strftime("%Y-%m-%d"),
                    "cow_id": cow_id,
                    "milk_baseline_date": milk_date.strftime("%Y-%m-%d"),
                    "baseline_milk_kg": round(baseline_milk, 2),
                    "predicted_milk_kg": round(
                        max(
                            0.0,
                            baseline_milk + cumulative_natural_change
                            + scenario_change_total,
                        ),
                        2,
                    ),
                    "physiological_baseline_available": cow_projection is not None,
                    "expected_natural_yield_kg": (
                        round(float(expected_natural_yield), 3)
                        if expected_natural_yield is not None else None
                    ),
                    "expected_natural_change_kg": (
                        round(natural_change, 3) if natural_change is not None else None
                    ),
                    "scenario_extra_change_kg": scenario_extra_change,
                    "scenario_component_label": _scenario_component_label(scenario_id),
                    "predicted_slope_kg_per_day": slope,
                    "temperature_c_hourly": temperatures,
                    "relative_humidity_pct_hourly": humidities,
                    "thi_hourly": thi,
                    "valid_sensor_hours": 0,
                    "night_sensor_hours": 0,
                    "thi72_hours": 0,
                    "thi78_hours": 0,
                    "night_thi_below68_max_consecutive_hours": 0,
                    "milk_baseline_aligned": aligned,
                    "data_quality_flags": [],
                    "warning_level": "",
                    "trigger_reasons": [],
                    "recommended_actions": "",
                }
                apply_alert_rules(record)
                if tuple(record) != FORECAST_RECORD_FIELDS:
                    missing = set(FORECAST_RECORD_FIELDS) - record.keys()
                    extra = record.keys() - set(FORECAST_RECORD_FIELDS)
                    raise ValueError(f"模擬資料欄位不符：missing={missing}, extra={extra}")
                records.append(record)
                cumulative_changes[change_key] = scenario_change_total

    eligible_cow_ids = {cow_id for cow_id, _, _ in cows}
    return {
        "source": "simulation",
        "is_simulated": True,
        "baseline_date": baseline.strftime("%Y-%m-%d"),
        "projection_start_date": forecast_start.strftime("%Y-%m-%d"),
        "days": int(days),
        "scenario": scenario,
        "scenario_labels": {
            scenario_id: SIMULATION_SCENARIOS[scenario_id]["label"]
            for scenario_id in scenarios
        },
        "assumption": (
            "所有未來乳量、逐時溫濕度與 THI 均為可重現的合成測試資料；"
            "基準乳量取自指定基準日前每頭牛最近一筆真實記錄，低於 5 kg/頭者排除。"
        ),
        "physiological_projection": physiological_projection or {
            "available": False,
            "available_cows": 0,
            "reason": "尚未提供個體 LMM 生理基線；不以合成資料代替。",
        },
        "history_baseline_by_cow": _individual_history_baselines(
            milk, eligible_cow_ids, baseline
        ),
        "records": records,
        "record_fields": list(FORECAST_RECORD_FIELDS),
        "alert_thresholds": ALERT_THRESHOLDS,
    }
