from __future__ import annotations

from typing import Any


FORECAST_RECORD_FIELDS = (
    "source",
    "is_simulated",
    "scenario",
    "baseline_date",
    "forecast_date",
    "cow_id",
    "milk_baseline_date",
    "baseline_milk_kg",
    "predicted_milk_kg",
    "physiological_baseline_available",
    "expected_natural_yield_kg",
    "expected_natural_change_kg",
    "scenario_extra_change_kg",
    "scenario_component_label",
    "predicted_slope_kg_per_day",
    "temperature_c_hourly",
    "relative_humidity_pct_hourly",
    "thi_hourly",
    "valid_sensor_hours",
    "night_sensor_hours",
    "thi72_hours",
    "thi78_hours",
    "night_thi_below68_max_consecutive_hours",
    "milk_baseline_aligned",
    "data_quality_flags",
    "warning_level",
    "trigger_reasons",
    "recommended_actions",
)

ALERT_THRESHOLDS = {
    "night_recovery_thi_below": 68.0,
    "basic_heat_thi": 72.0,
    "high_heat_thi": 78.0,
    "basic_heat_hours": 6,
    "high_heat_hours": 6,
    "night_recovery_min_consecutive_hours": 4,
    "minimum_sensor_hours": 18,
    "minimum_night_sensor_hours": 4,
    "milk_slope_observation_kg_per_day": -0.2,
    "milk_slope_drop_kg_per_day": -0.5,
    "milk_slope_high_risk_kg_per_day": -0.6,
    "minimum_baseline_milk_kg": 5.0,
}


def _night_recovery_run(thi_hourly: list[float | None]) -> tuple[int, int]:
    night_hours = [*range(18, 24), *range(0, 6)]
    night_values = [
        thi_hourly[hour] if hour < len(thi_hourly) else None
        for hour in night_hours
    ]
    valid_hours = sum(value is not None for value in night_values)
    longest = run = 0
    for value in night_values:
        if value is not None and value < ALERT_THRESHOLDS["night_recovery_thi_below"]:
            run += 1
            longest = max(longest, run)
        else:
            run = 0
    return valid_hours, longest


def apply_alert_rules(record: dict[str, Any]) -> dict[str, Any]:
    thi_values = record.get("thi_hourly") or []
    valid_thi = [float(value) for value in thi_values if value is not None]
    thi72_hours = sum(
        value >= ALERT_THRESHOLDS["basic_heat_thi"] for value in valid_thi
    )
    thi78_hours = sum(
        value >= ALERT_THRESHOLDS["high_heat_thi"] for value in valid_thi
    )
    night_sensor_hours, night_recovery_hours = _night_recovery_run(thi_values)
    record.update({
        "valid_sensor_hours": len(valid_thi),
        "night_sensor_hours": night_sensor_hours,
        "thi72_hours": thi72_hours,
        "thi78_hours": thi78_hours,
        "night_thi_below68_max_consecutive_hours": night_recovery_hours,
    })

    reasons: list[str] = []
    quality_flags = list(record.get("data_quality_flags") or [])
    if len(valid_thi) < ALERT_THRESHOLDS["minimum_sensor_hours"]:
        quality_flags.append(
            f"有效感測時數 {len(valid_thi)} 小時，少於 "
            f"{ALERT_THRESHOLDS['minimum_sensor_hours']} 小時"
        )
    if night_sensor_hours < ALERT_THRESHOLDS["minimum_night_sensor_hours"]:
        quality_flags.append("夜間有效感測不足，無法判讀散熱恢復")
    if not record.get("milk_baseline_aligned", False):
        quality_flags.append("乳量基準日與全群基準日未對齊")

    slope = record.get("predicted_slope_kg_per_day")
    slope = float(slope) if slope is not None else None
    if thi78_hours >= ALERT_THRESHOLDS["high_heat_hours"]:
        reasons.append(f"THI≥78 達 {thi78_hours} 小時")
    if thi72_hours >= ALERT_THRESHOLDS["basic_heat_hours"]:
        reasons.append(f"THI≥72 達 {thi72_hours} 小時")
    if night_recovery_hours < ALERT_THRESHOLDS["night_recovery_min_consecutive_hours"]:
        reasons.append(
            f"夜間 THI<68 最長連續 {night_recovery_hours} 小時，少於 4 小時"
        )
    if slope is not None and slope <= ALERT_THRESHOLDS["milk_slope_high_risk_kg_per_day"]:
        reasons.append(f"乳量斜率 {slope:+.2f} kg/頭/天，達高風險下滑門檻")
    elif slope is not None and slope <= ALERT_THRESHOLDS["milk_slope_drop_kg_per_day"]:
        reasons.append(f"乳量斜率 {slope:+.2f} kg/頭/天，達下滑追查門檻")
    elif slope is not None and slope <= ALERT_THRESHOLDS["milk_slope_observation_kg_per_day"]:
        reasons.append(f"乳量斜率 {slope:+.2f} kg/頭/天，建議觀察")

    is_incomplete = (
        len(valid_thi) < ALERT_THRESHOLDS["minimum_sensor_hours"]
        or night_sensor_hours < ALERT_THRESHOLDS["minimum_night_sensor_hours"]
        or not record.get("milk_baseline_aligned", False)
    )
    if thi78_hours >= ALERT_THRESHOLDS["high_heat_hours"]:
        heat_level = "高風險預警"
    elif (
        thi72_hours >= ALERT_THRESHOLDS["basic_heat_hours"]
        or night_recovery_hours < ALERT_THRESHOLDS["night_recovery_min_consecutive_hours"]
    ):
        heat_level = "中度提醒"
    else:
        heat_level = "正常／觀察"

    if slope is not None:
        if slope <= ALERT_THRESHOLDS["milk_slope_high_risk_kg_per_day"]:
            slope_level = "高風險預警"
        elif slope <= ALERT_THRESHOLDS["milk_slope_observation_kg_per_day"]:
            slope_level = "中度提醒"
        else:
            slope_level = "正常／觀察"
    else:
        slope_level = "正常／觀察"

    level_rank = {"正常／觀察": 0, "中度提醒": 1, "高風險預警": 2}
    if is_incomplete:
        warning_level = "情境待核對／資料不足"
        reasons.extend(quality_flags)
        actions = (
            "先核對乳量與感測日期、補齊有效逐時資料；再檢查乾乳／停乳、移群與健康紀錄，"
            "目前不應把此列當成已確認的熱緊迫警報。"
        )
    else:
        warning_level = max(
            (heat_level, slope_level), key=lambda level: level_rank[level]
        )
        if warning_level == "高風險預警":
            actions = (
                "優先檢查通風、噴霧降溫與供水；同步查看飼料採食、個別牛隻健康，"
                "並核對乾乳／停乳與移群紀錄。"
            )
        elif warning_level == "中度提醒":
            actions = (
                "追蹤乳量、採食與反芻；巡查通風、噴霧及供水，並核對健康與乾乳／移群紀錄。"
            )
        else:
            actions = "按例巡查通風與供水，持續記錄乳量及牛舍逐時溫濕度。"
        if not reasons:
            reasons.append("熱負荷與乳量斜率均未達提醒門檻")

    record.update({
        "data_quality_flags": quality_flags,
        "warning_level": warning_level,
        "trigger_reasons": reasons,
        "recommended_actions": actions,
    })
    return record
