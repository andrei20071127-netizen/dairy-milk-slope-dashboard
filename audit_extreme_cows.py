#!/usr/bin/env python3
"""Audit extreme individual milk histories and available LMM residuals."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pandas as pd


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_INPUT_DIR = BASE_DIR / "output_milk"
DEFAULT_OUTPUT_CSV = DEFAULT_INPUT_DIR / "extreme_cows_audit.csv"
DEFAULT_OUTPUT_MD = DEFAULT_INPUT_DIR / "extreme_cows_report.md"
ANALYSIS_START = pd.Timestamp("2025-11-01")
ANALYSIS_END = pd.Timestamp("2026-10-31")

LOW_MILK_KG = 8.0
LOW_STREAK_DAYS = 3
RECOVERY_MILK_KG = 15.0
RECORD_GAP_DAYS = 7
DROP_PERCENT = 0.30
SLOPE_THRESHOLD_KG_PER_DAY = 3.0
RESIDUAL_THRESHOLD_KG = 10.0
MIN_VALID_DAYS = 180
STALE_DAYS = 14

FIELD_ALIASES = {
    "cow_id": (
        "cow_id", "cowid", "cow", "牛號", "牛号", "場內編號", "场内编号",
    ),
    "date": (
        "date", "record_date", "milk_date", "日期", "紀錄日期", "记录日期",
        "採樣日期", "采样日期",
    ),
    "daily_milk": (
        "daily_milk", "actual_yield", "actual_milk", "milk_kg", "milk",
        "日乳量", "日總乳量", "日总乳量", "實際乳量", "实际乳量",
        "今天總奶量", "今天总奶量",
    ),
    "expected_yield": (
        "expected_yield", "lmm_expected_yield", "expected_milk",
        "期望乳量", "預期乳量", "预期乳量",
    ),
    "yield_residual": (
        "yield_residual", "lmm_residual", "milk_residual", "residual",
        "乳量殘差", "乳量残差",
    ),
    "dim": ("dim", "天數", "泌乳天數", "泌乳日數"),
    "parity": ("parity", "胎次"),
    "dim_alignment_status": (
        "dim_alignment_status", "dhi_alignment_status", "dim_status",
        "DIM對齊狀態", "DIM對齐状态",
    ),
    "lmm_status": ("lmm_status", "residual_status", "LMM狀態", "LMM状态"),
}

REPORT_COLUMNS = [
    "cow_id",
    "trigger_types",
    "valid_days",
    "first_record_date",
    "last_record_date",
    "days_since_last_record",
    "minimum_milk_kg",
    "minimum_milk_date",
    "maximum_milk_kg",
    "maximum_milk_date",
    "maximum_absolute_slope_kg_per_day",
    "maximum_drop_percent",
    "maximum_gap_days",
    "maximum_gap_start",
    "maximum_gap_end",
    "low_milk_days_below_8kg",
    "longest_low_streak_days",
    "longest_low_streak_start",
    "longest_low_streak_end",
    "expected_yield_min_kg",
    "expected_yield_max_kg",
    "residual_min_kg",
    "residual_min_date",
    "residual_max_kg",
    "residual_max_date",
    "extreme_residual_days",
    "dim_min",
    "dim_max",
    "parity_values",
    "A_event_count",
    "B_event_count",
    "C_event_count",
    "D_event_count",
    "data_engineering_summary",
    "possible_causes_pending_verification",
    "event_details_json",
    "source_files",
    "record_source_files",
]


def _normalize_header(value: Any) -> str:
    return "".join(
        str(value).strip().casefold().replace("\ufeff", "").split()
    ).replace("_", "").replace("-", "")


def _detect_fields(columns: Any) -> dict[str, str]:
    normalized = {_normalize_header(column): str(column) for column in columns}
    result = {}
    for field, aliases in FIELD_ALIASES.items():
        for alias in aliases:
            found = normalized.get(_normalize_header(alias))
            if found is not None:
                result[field] = found
                break
    return result


def _is_dhi_sample_table(fields: dict[str, str]) -> bool:
    cow_column = _normalize_header(fields.get("cow_id", ""))
    date_column = _normalize_header(fields.get("date", ""))
    return (
        cow_column in {_normalize_header("場內編號"), _normalize_header("场内编号")}
        and date_column in {_normalize_header("採樣日期"), _normalize_header("采样日期")}
        and "parity" in fields
        and "dim" in fields
    )


def _normalize_cow_id(value: Any) -> str | None:
    if pd.isna(value):
        return None
    text = str(value).strip()
    if text.endswith(".0") and text[:-2].isdigit():
        text = text[:-2]
    return text or None


def _standardize_frame(
    frame: pd.DataFrame, fields: dict[str, str], source: str
) -> pd.DataFrame:
    result = pd.DataFrame(index=frame.index)
    if "cow_id" in fields:
        result["cow_id"] = frame[fields["cow_id"]].map(_normalize_cow_id)
    if "date" in fields:
        result["date"] = pd.to_datetime(frame[fields["date"]], errors="coerce")
        result["date"] = result["date"].dt.normalize()
    for field in (
        "daily_milk", "expected_yield", "yield_residual", "dim", "parity",
    ):
        if field in fields:
            result[field] = pd.to_numeric(frame[fields[field]], errors="coerce")
    for field in ("dim_alignment_status", "lmm_status"):
        if field in fields:
            result[field] = frame[fields[field]].astype("string")
    if "source_file" in frame.columns:
        result["record_source_file"] = frame["source_file"].astype("string")
    result["source_file"] = source
    return result.reset_index(drop=True)


def _json_record_frames(value: Any, source: str):
    if isinstance(value, list):
        if value and all(isinstance(item, dict) for item in value):
            yield pd.DataFrame(value), source
        else:
            for index, item in enumerate(value):
                yield from _json_record_frames(item, f"{source}[{index}]")
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _json_record_frames(item, f"{source}.{key}")


def discover_sources(
    input_dir: Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    daily_sources: list[dict[str, Any]] = []
    residual_sources: list[dict[str, Any]] = []
    scanned: list[str] = []
    ignored_names = {
        DEFAULT_OUTPUT_CSV.name,
        DEFAULT_OUTPUT_MD.name,
        "cow_11025_extreme_value_audit.csv",
    }

    for path in sorted(input_dir.rglob("*")):
        if not path.is_file():
            continue
        scanned.append(str(path.relative_to(input_dir)))
        suffix = path.suffix.casefold()
        if suffix in {".csv", ".xlsx", ".xls"}:
            if path.name in ignored_names or "extreme_cows_audit" in path.name:
                continue
            frame = (
                pd.read_csv(path, encoding="utf-8-sig")
                if suffix == ".csv" else pd.read_excel(path)
            )
            fields = _detect_fields(frame.columns)
            if "cow_id" not in fields or "date" not in fields:
                continue
            dhi_sample_table = _is_dhi_sample_table(fields)
            standardized = _standardize_frame(
                frame, fields, str(path.relative_to(input_dir))
            )
            source = {
                "path": str(path.relative_to(input_dir)),
                "rows": len(standardized),
                "fields": fields,
                "frame": standardized,
            }
            if "daily_milk" in fields and not dhi_sample_table:
                daily_sources.append(source)
            if "yield_residual" in fields or "expected_yield" in fields:
                residual_sources.append(source)
        elif suffix == ".json":
            payload = json.loads(path.read_text(encoding="utf-8"))
            for frame, source_name in _json_record_frames(
                payload, str(path.relative_to(input_dir))
            ):
                fields = _detect_fields(frame.columns)
                if "cow_id" not in fields or "date" not in fields:
                    continue
                dhi_sample_table = _is_dhi_sample_table(fields)
                standardized = _standardize_frame(frame, fields, source_name)
                source = {
                    "path": source_name,
                    "rows": len(standardized),
                    "fields": fields,
                    "frame": standardized,
                }
                if "daily_milk" in fields and not dhi_sample_table:
                    daily_sources.append(source)
                if "yield_residual" in fields or "expected_yield" in fields:
                    residual_sources.append(source)

    return daily_sources, residual_sources, scanned


def _combine_daily_sources(sources: list[dict[str, Any]]) -> pd.DataFrame:
    if not sources:
        raise FileNotFoundError(
            "在 output_milk 中找不到同時含牛號、日期與日乳量欄位的 CSV／JSON。"
        )
    ordered = sorted(sources, key=lambda item: item["rows"], reverse=True)
    combined = pd.concat(
        [source["frame"] for source in ordered], ignore_index=True, sort=False
    )
    combined = combined.dropna(subset=["cow_id", "date", "daily_milk"])
    combined = combined[
        combined["date"].between(ANALYSIS_START, ANALYSIS_END)
        & (combined["daily_milk"] >= 0)
    ].copy()
    combined["_source_priority"] = combined["source_file"].map(
        {
            source["path"]: index
            for index, source in enumerate(ordered)
        }
    ).fillna(len(ordered))
    combined = combined.sort_values(
        ["_source_priority", "date", "cow_id"]
    ).drop_duplicates(["cow_id", "date"], keep="first")
    return combined.drop(columns=["_source_priority"]).sort_values(
        ["cow_id", "date"]
    ).reset_index(drop=True)


def _combine_residual_sources(
    sources: list[dict[str, Any]]
) -> pd.DataFrame:
    frames = [
        source["frame"]
        for source in sorted(sources, key=lambda item: item["rows"], reverse=True)
    ]
    if not frames:
        return pd.DataFrame(columns=[
            "cow_id", "date", "expected_yield", "yield_residual",
            "dim", "parity", "dim_alignment_status", "lmm_status",
        ])
    combined = pd.concat(frames, ignore_index=True, sort=False)
    combined = combined.dropna(subset=["cow_id", "date"])
    return combined.groupby(["cow_id", "date"], as_index=False).first()


def calculate_lmm_residuals(panel: pd.DataFrame) -> tuple[pd.DataFrame, str]:
    """Reuse the project's existing DHI alignment and LMM implementation."""
    from backend.main import (
        DATA_DIR,
        load_dhi_records,
        load_exposure_metrics,
    )
    from backend.microclimate import load_barn_observations
    from backend.yield_residuals import (
        analyze_yield_residuals,
        summarize_daily_heat,
    )

    dhi = load_dhi_records()
    if dhi is None:
        return pd.DataFrame(), (
            "找不到兩份 DHI 活頁簿；使用已掃描檔案中的殘差欄位，"
            "不自行推測 DIM 或 LMM 殘差。"
        )
    model_input = panel[["cow_id", "date", "daily_milk"]].rename(
        columns={"cow_id": "牛号"}
    )
    daily_heat = summarize_daily_heat(
        load_barn_observations(DATA_DIR),
        load_exposure_metrics(),
    )
    analysis = analyze_yield_residuals(model_input, dhi, daily_heat)
    records = pd.DataFrame(analysis.get("records", []))
    if not records.empty:
        records["cow_id"] = records["cow_id"].map(_normalize_cow_id)
        records["date"] = pd.to_datetime(
            records["date"], errors="coerce"
        ).dt.normalize()
    if not analysis.get("available"):
        return records, (
            "DHI 已載入，但現有舒適期資料無法估計 LMM："
            f"{analysis.get('reason') or '模型狀態不可用'}"
        )
    return records, (
        "已使用專案既有 DHI 對齊及舒適期 LMM 計算，"
        f"訓練 n={analysis.get('training_samples')}、"
        f"{analysis.get('training_cows')} 頭牛、"
        f"可計算殘差 n={analysis.get('prediction_samples')}。"
    )


def _date_text(value: Any) -> str:
    if pd.isna(value):
        return ""
    return pd.Timestamp(value).strftime("%Y-%m-%d")


def _round_or_none(value: Any, digits: int = 2):
    if value is None or pd.isna(value):
        return None
    return round(float(value), digits)


def _longest_low_streak(rows: pd.DataFrame) -> dict[str, Any]:
    best: list[pd.Series] = []
    current: list[pd.Series] = []
    previous_date = None
    for _, row in rows.iterrows():
        low = row["daily_milk"] < LOW_MILK_KG
        gap = (
            (row["date"] - previous_date).days
            if previous_date is not None else None
        )
        if low:
            if current and gap == 1:
                current.append(row)
            else:
                current = [row]
        else:
            current = []
        if len(current) > len(best):
            best = current.copy()
        previous_date = row["date"]
    return {
        "days": len(best),
        "start": best[0]["date"] if best else pd.NaT,
        "end": best[-1]["date"] if best else pd.NaT,
    }


def _possible_causes(trigger_types: list[str], events: list[dict[str, Any]]) -> str:
    causes = []
    if "A" in trigger_types:
        causes.append(
            "單次漏擠、識別／感測讀取異常，或真實短期乳量變化；待核對原始擠乳紀錄與設備。"
        )
    if "B" in trigger_types:
        causes.append(
            "低乳量或斷點後回升可與乾乳／停乳、移群隔離、疾病治療後恢復或資料缺漏相符；"
            "若懷疑重新分娩與 DIM 重置，須以 DHI／分娩紀錄核實。以上均待核對。"
        )
    if "C" in trigger_types:
        causes.append(
            "極端殘差可能來自 DIM／胎次對齊或模型適用性、紀錄跳動，"
            "也可能反映未記錄的生理或管理變化；需核對 DHI、分娩、健康與飼養紀錄。"
        )
    if "D" in trigger_types:
        causes.append(
            "資料偏少或提早停更可能是匯入／感測中斷、移群、乾乳停乳或淘汰；"
            "須核對來源檔、牧場名冊與管理紀錄，不能由停更日期判定原因。"
        )
    if not causes:
        causes.append("目前未觸發四類規則。")
    return " ".join(causes)


def audit_cow(cow_id: str, rows: pd.DataFrame) -> dict[str, Any] | None:
    rows = rows.sort_values("date").reset_index(drop=True)
    if rows.empty:
        return None

    events: list[dict[str, Any]] = []
    slopes = []
    drop_pcts = []
    gaps = []
    for index in range(1, len(rows)):
        previous = rows.iloc[index - 1]
        current = rows.iloc[index]
        gap = int((current["date"] - previous["date"]).days)
        if gap <= 0:
            continue
        difference = float(current["daily_milk"] - previous["daily_milk"])
        slope = difference / gap
        drop_pct = (
            (float(previous["daily_milk"]) - float(current["daily_milk"]))
            / float(previous["daily_milk"])
            if gap == 1 and previous["daily_milk"] > 0 else 0.0
        )
        slopes.append((abs(slope), slope, previous["date"], current["date"]))
        drop_pcts.append((drop_pct, previous["date"], current["date"]))
        gaps.append((gap, previous["date"], current["date"]))
        reasons = []
        if gap == 1 and drop_pct >= DROP_PERCENT:
            reasons.append(f"相鄰日跌幅 {drop_pct:.1%}")
        if slope < -SLOPE_THRESHOLD_KG_PER_DAY:
            reasons.append(f"乳量斜率 {slope:+.2f} kg/天")
        elif slope > SLOPE_THRESHOLD_KG_PER_DAY:
            reasons.append(f"乳量斜率 {slope:+.2f} kg/天")
        if reasons:
            events.append({
                "type": "A",
                "start_date": _date_text(previous["date"]),
                "end_date": _date_text(current["date"]),
                "previous_milk_kg": _round_or_none(previous["daily_milk"]),
                "current_milk_kg": _round_or_none(current["daily_milk"]),
                "gap_days": gap,
                "slope_kg_per_day": round(slope, 2),
                "drop_percent": round(drop_pct * 100, 1),
                "summary": "；".join(reasons),
            })

    low_streak = _longest_low_streak(rows)
    low_days = int(rows["daily_milk"].lt(LOW_MILK_KG).sum())
    low_runs = []
    current_run = []
    previous_date = None
    for _, row in rows.iterrows():
        gap = (
            (row["date"] - previous_date).days
            if previous_date is not None else None
        )
        if row["daily_milk"] < LOW_MILK_KG:
            current_run = (
                current_run + [row] if current_run and gap == 1 else [row]
            )
        else:
            if len(current_run) >= LOW_STREAK_DAYS:
                low_runs.append(current_run)
            current_run = []
        previous_date = row["date"]
    if len(current_run) >= LOW_STREAK_DAYS:
        low_runs.append(current_run)
    for run in low_runs:
        later = rows[rows["date"] > run[-1]["date"]]
        recovered = later[later["daily_milk"] > RECOVERY_MILK_KG]
        recovery_date = recovered.iloc[0]["date"] if not recovered.empty else pd.NaT
        events.append({
            "type": "B",
            "start_date": _date_text(run[0]["date"]),
            "end_date": _date_text(run[-1]["date"]),
            "low_streak_days": len(run),
            "minimum_milk_kg": _round_or_none(
                min(float(row["daily_milk"]) for row in run)
            ),
            "recovery_date": _date_text(recovery_date),
            "summary": (
                f"連續 {len(run)} 個有效日乳量 <{LOW_MILK_KG:g} kg"
                + (
                    f"，之後於 {_date_text(recovery_date)} 回到 "
                    f">{RECOVERY_MILK_KG:g} kg"
                    if not pd.isna(recovery_date) else ""
                )
            ),
        })

    gap_recoveries = []
    for gap, start, end in gaps:
        if gap > RECORD_GAP_DAYS:
            after = rows[rows["date"] == end]
            milk_after = float(after.iloc[0]["daily_milk"])
            if milk_after > RECOVERY_MILK_KG:
                gap_recoveries.append((gap, start, end, milk_after))
                events.append({
                    "type": "B",
                    "start_date": _date_text(start),
                    "end_date": _date_text(end),
                    "gap_days": gap,
                    "recovery_milk_kg": round(milk_after, 2),
                    "summary": (
                        f"紀錄中斷 {gap} 天後，乳量為 "
                        f"{milk_after:.2f} kg（>{RECOVERY_MILK_KG:g} kg）"
                    ),
                })

    residuals = rows.dropna(subset=["yield_residual"]).sort_values("date")
    extreme_residuals = residuals[
        residuals["yield_residual"].abs() >= RESIDUAL_THRESHOLD_KG
    ]
    if not extreme_residuals.empty:
        events.append({
            "type": "C",
            "start_date": _date_text(extreme_residuals["date"].min()),
            "end_date": _date_text(extreme_residuals["date"].max()),
            "extreme_days": len(extreme_residuals),
            "minimum_residual_kg": _round_or_none(
                extreme_residuals["yield_residual"].min()
            ),
            "maximum_residual_kg": _round_or_none(
                extreme_residuals["yield_residual"].max()
            ),
            "summary": (
                f"{len(extreme_residuals)} 個日期 |殘差|≥"
                f"{RESIDUAL_THRESHOLD_KG:g} kg"
            ),
        })

    reversal = None
    last_extreme = None
    for _, row in residuals.iterrows():
        residual = float(row["yield_residual"])
        if abs(residual) < RESIDUAL_THRESHOLD_KG:
            continue
        sign = 1 if residual > 0 else -1
        if last_extreme is not None and sign != last_extreme["sign"]:
            reversal = {
                "type": "C",
                "start_date": _date_text(last_extreme["date"]),
                "end_date": _date_text(row["date"]),
                "from_residual_kg": round(last_extreme["residual"], 2),
                "to_residual_kg": round(residual, 2),
                "summary": (
                    f"跨期殘差由 {last_extreme['residual']:+.2f} "
                    f"反轉至 {residual:+.2f} kg"
                ),
            }
            break
        last_extreme = {
            "sign": sign,
            "date": row["date"],
            "residual": residual,
        }
    if reversal:
        events.append(reversal)

    last_date = rows["date"].max()
    days_since_last = int((ANALYSIS_END - last_date).days)
    d_events = []
    if len(rows) < MIN_VALID_DAYS:
        d_events.append({
            "type": "D",
            "summary": (
                f"有效紀錄 {len(rows)} 天，少於 {MIN_VALID_DAYS} 天門檻"
            ),
        })
    if days_since_last > STALE_DAYS:
        d_events.append({
            "type": "D",
            "start_date": _date_text(last_date),
            "end_date": _date_text(ANALYSIS_END),
            "days_without_record": days_since_last,
            "summary": (
                f"最後紀錄距研究期末 {days_since_last} 天，"
                f"超過 {STALE_DAYS} 天停更門檻"
            ),
        })
    events.extend(d_events)

    trigger_types = sorted({event["type"] for event in events})
    if not trigger_types:
        return None

    min_milk = rows.loc[rows["daily_milk"].idxmin()]
    max_milk = rows.loc[rows["daily_milk"].idxmax()]
    max_gap = max(gaps, default=(0, pd.NaT, pd.NaT), key=lambda item: item[0])
    max_slope = max(slopes, default=(None, None, pd.NaT, pd.NaT))
    max_drop = max(drop_pcts, default=(0.0, pd.NaT, pd.NaT))
    resid_min = residuals.loc[residuals["yield_residual"].idxmin()] if not residuals.empty else None
    resid_max = residuals.loc[residuals["yield_residual"].idxmax()] if not residuals.empty else None
    expected = pd.to_numeric(rows.get("expected_yield"), errors="coerce").dropna()
    dim = pd.to_numeric(rows.get("dim"), errors="coerce").dropna()
    parity = sorted(
        set(
            str(int(value)) if float(value).is_integer() else str(value)
            for value in pd.to_numeric(rows.get("parity"), errors="coerce").dropna()
        )
    )

    engineering = (
        f"乳量範圍 {_round_or_none(rows['daily_milk'].min())}–"
        f"{_round_or_none(rows['daily_milk'].max())} kg；"
        f"最大紀錄間隔 {max_gap[0]} 天；"
        f"最大 |斜率| {_round_or_none(max_slope[0])} kg/天；"
        f"殘差範圍 "
        f"{_round_or_none(residuals['yield_residual'].min()) if not residuals.empty else '無'}–"
        f"{_round_or_none(residuals['yield_residual'].max()) if not residuals.empty else '無'} kg。"
    )
    row = {
        "cow_id": cow_id,
        "trigger_types": ",".join(trigger_types),
        "valid_days": len(rows),
        "first_record_date": _date_text(rows["date"].min()),
        "last_record_date": _date_text(last_date),
        "days_since_last_record": days_since_last,
        "minimum_milk_kg": _round_or_none(min_milk["daily_milk"]),
        "minimum_milk_date": _date_text(min_milk["date"]),
        "maximum_milk_kg": _round_or_none(max_milk["daily_milk"]),
        "maximum_milk_date": _date_text(max_milk["date"]),
        "maximum_absolute_slope_kg_per_day": _round_or_none(max_slope[0]),
        "maximum_drop_percent": round(max_drop[0] * 100, 1),
        "maximum_gap_days": max_gap[0],
        "maximum_gap_start": _date_text(max_gap[1]),
        "maximum_gap_end": _date_text(max_gap[2]),
        "low_milk_days_below_8kg": low_days,
        "longest_low_streak_days": low_streak["days"],
        "longest_low_streak_start": _date_text(low_streak["start"]),
        "longest_low_streak_end": _date_text(low_streak["end"]),
        "expected_yield_min_kg": _round_or_none(expected.min()) if not expected.empty else None,
        "expected_yield_max_kg": _round_or_none(expected.max()) if not expected.empty else None,
        "residual_min_kg": _round_or_none(resid_min["yield_residual"]) if resid_min is not None else None,
        "residual_min_date": _date_text(resid_min["date"]) if resid_min is not None else "",
        "residual_max_kg": _round_or_none(resid_max["yield_residual"]) if resid_max is not None else None,
        "residual_max_date": _date_text(resid_max["date"]) if resid_max is not None else "",
        "extreme_residual_days": len(extreme_residuals),
        "dim_min": _round_or_none(dim.min(), 0) if not dim.empty else None,
        "dim_max": _round_or_none(dim.max(), 0) if not dim.empty else None,
        "parity_values": ",".join(parity),
        "A_event_count": sum(event["type"] == "A" for event in events),
        "B_event_count": sum(event["type"] == "B" for event in events),
        "C_event_count": sum(event["type"] == "C" for event in events),
        "D_event_count": len(d_events),
        "data_engineering_summary": engineering,
        "possible_causes_pending_verification": _possible_causes(
            trigger_types, events
        ),
        "event_details_json": json.dumps(events, ensure_ascii=False),
        "source_files": ";".join(sorted(set(rows["source_file"].dropna().astype(str)))),
        "record_source_files": ";".join(
            sorted(set(rows["record_source_file"].dropna().astype(str)))
        ) if "record_source_file" in rows else "",
    }
    return row


def _attach_residual_data(
    panel: pd.DataFrame,
    file_residuals: pd.DataFrame,
    computed_residuals: pd.DataFrame,
) -> pd.DataFrame:
    result = panel.copy()
    for source in (computed_residuals, file_residuals):
        if source.empty:
            continue
        source = source.copy()
        source["cow_id"] = source["cow_id"].map(_normalize_cow_id)
        source["date"] = pd.to_datetime(source["date"], errors="coerce").dt.normalize()
        source = source.dropna(subset=["cow_id", "date"])
        source = source.drop_duplicates(["cow_id", "date"], keep="first")
        source = source.set_index(["cow_id", "date"])
        target = result.set_index(["cow_id", "date"])
        for field in (
            "expected_yield", "yield_residual", "dim", "parity",
            "dim_alignment_status", "lmm_status",
        ):
            if field not in source:
                continue
            new_values = source[field].reindex(target.index)
            if field not in target:
                target[field] = new_values
            else:
                target[field] = new_values.combine_first(target[field])
        result = target.reset_index()
    for field in (
        "expected_yield", "yield_residual", "dim", "parity",
        "dim_alignment_status", "lmm_status",
    ):
        if field not in result:
            result[field] = pd.NA
    return result


def _type_counts(report: pd.DataFrame) -> dict[str, tuple[int, int]]:
    result = {}
    for code in ("A", "B", "C", "D"):
        column = f"{code}_event_count"
        counts = pd.to_numeric(report[column], errors="coerce").fillna(0)
        result[code] = (int(counts.gt(0).sum()), int(counts.sum()))
    return result


def write_markdown(
    path: Path,
    report: pd.DataFrame,
    scanned_files: list[str],
    input_sources: list[str],
    lmm_note: str,
    total_cows: int,
) -> None:
    counts = _type_counts(report)
    lines = [
        "# 極端牛隻盤點報告",
        "",
        f"- 研究期間：{ANALYSIS_START:%Y-%m-%d}～{ANALYSIS_END:%Y-%m-%d}",
        f"- 掃描個體：{total_cows} 頭；觸發至少一項規則：{len(report)} 頭",
        f"- 個體日乳量來源：{', '.join(input_sources) or '無'}",
        f"- LMM／DHI：{lmm_note}",
        "",
        "## 篩選門檻",
        "",
        f"- A：相鄰日跌幅 ≥{DROP_PERCENT:.0%}，或相鄰有效觀測的日化斜率 <-{SLOPE_THRESHOLD_KG_PER_DAY:g}／>+{SLOPE_THRESHOLD_KG_PER_DAY:g} kg/天。跌幅百分比只對相鄰日（間隔 1 天）計算。",
        f"- B：連續至少 {LOW_STREAK_DAYS} 個有效日乳量 <{LOW_MILK_KG:g} kg；或紀錄間隔 >{RECORD_GAP_DAYS} 天後乳量 >{RECOVERY_MILK_KG:g} kg。",
        f"- C：LMM 殘差 |實際−期望| ≥{RESIDUAL_THRESHOLD_KG:g} kg，並檢查大幅負殘差與正殘差的跨期反轉。",
        f"- D：有效紀錄少於 {MIN_VALID_DAYS} 天，或最後紀錄距研究期末超過 {STALE_DAYS} 天。",
        "",
        "## 異常類型統計",
        "",
        "| 類型 | 觸發牛數 | 事件／日期數 |",
        "|---|---:|---:|",
    ]
    names = {
        "A": "單日劇烈驟降／暴衝",
        "B": "低谷或斷點後回升",
        "C": "LMM 殘差劇烈偏離",
        "D": "有效天數不足／提早停更",
    }
    for code in ("A", "B", "C", "D"):
        cows, events = counts[code]
        lines.append(f"| {code}｜{names[code]} | {cows} | {events} |")
    lines += [
        "",
        "## 極端牛隻總覽",
        "",
        "| 牛號 | 類型 | 有效天數 | 最後紀錄 | 乳量 min–max kg | 最大斷點 | 殘差 min–max kg |",
        "|---|---|---:|---|---:|---:|---:|",
    ]
    for _, row in report.iterrows():
        residual_range = (
            f"{row['residual_min_kg']}–{row['residual_max_kg']}"
            if pd.notna(row["residual_min_kg"])
            else "無可用殘差"
        )
        lines.append(
            f"| {row['cow_id']} | {row['trigger_types']} | {row['valid_days']} | "
            f"{row['last_record_date']} | {row['minimum_milk_kg']}–{row['maximum_milk_kg']} | "
            f"{row['maximum_gap_days']} 天 | {residual_range} |"
        )
    lines += ["", "## 個體資料與待核對推論", ""]
    for _, row in report.iterrows():
        lines += [
            f"### 牛號 {row['cow_id']}｜類型 {row['trigger_types']}",
            "",
            f"- **資料／工程特徵：**有效 {row['valid_days']} 天（{row['first_record_date']}～{row['last_record_date']}）；"
            f"乳量最低 {row['minimum_milk_kg']} kg（{row['minimum_milk_date']}）、最高 "
            f"{row['maximum_milk_kg']} kg（{row['maximum_milk_date']}）；"
            f"最大紀錄間隔 {row['maximum_gap_days']} 天（{row['maximum_gap_start']}～{row['maximum_gap_end']}）；"
            f"殘差最低 {row['residual_min_kg']} kg（{row['residual_min_date']}）、最高 "
            f"{row['residual_max_kg']} kg（{row['residual_max_date']}）；DIM 範圍 "
            f"{row['dim_min']}～{row['dim_max']}，胎次 {row['parity_values'] or '無可用對齊'}。",
            f"- **摘要：**{row['data_engineering_summary']}",
            f"- **現場可能原因（均待核對，非因果判定）：**{row['possible_causes_pending_verification']}",
        ]
        events = json.loads(row["event_details_json"])
        if events:
            lines.append("- **觸發事件：**")
            for event in events[:8]:
                period = event.get("start_date", "")
                if event.get("end_date") and event["end_date"] != period:
                    period += f"～{event['end_date']}"
                lines.append(
                    f"  - {event['type']}｜{period or '研究期統計'}："
                    f"{event.get('summary', '')}"
                )
            if len(events) > 8:
                lines.append(f"  - 另有 {len(events) - 8} 項事件，詳見 CSV 的 JSON 欄位。")
        lines.append("")
    lines += [
        "## 判讀限制與建議核對",
        "",
        "本報告是規則式資料盤點，不是疾病診斷或因果分析。若 A 類觸發比例偏高，代表目前斜率門檻適合作為人工複核候選，不表示全群都發生疾病。乳量尖峰／驟降可能是漏擠、資料讀取、真實生理變化或管理事件；低谷、斷點與回升也不能單憑乳量推斷乾乳、分娩、疾病或移群。LMM 殘差會受 DHI／DIM 對齊及未納入因素影響。建議逐頭核對原始擠乳與感測紀錄、DHI／胎次／分娩日期、乾乳停乳、健康治療、飼料、移群及淘汰紀錄。",
        "",
        "掃描檔案：" + (", ".join(scanned_files) or "無"),
        "",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="掃描研究年度個體乳量與 LMM 殘差，輸出極端牛隻盤點報告。"
    )
    parser.add_argument("--input-dir", type=Path, default=DEFAULT_INPUT_DIR)
    parser.add_argument("--output-csv", type=Path, default=DEFAULT_OUTPUT_CSV)
    parser.add_argument("--output-md", type=Path, default=DEFAULT_OUTPUT_MD)
    args = parser.parse_args()
    if not args.input_dir.is_dir():
        parser.error(f"找不到輸入資料夾：{args.input_dir}")

    daily_sources, residual_sources, scanned_files = discover_sources(
        args.input_dir
    )
    panel = _combine_daily_sources(daily_sources)
    file_residuals = _combine_residual_sources(residual_sources)
    computed_residuals, lmm_note = calculate_lmm_residuals(panel)
    panel = _attach_residual_data(
        panel, file_residuals, computed_residuals
    )

    results = []
    for cow_id, rows in panel.groupby("cow_id", sort=True):
        result = audit_cow(str(cow_id), rows)
        if result is not None:
            results.append(result)
    report = pd.DataFrame(results, columns=REPORT_COLUMNS)
    if not report.empty:
        report = report.sort_values(
            [
                "extreme_residual_days",
                "maximum_drop_percent",
                "maximum_absolute_slope_kg_per_day",
                "maximum_gap_days",
            ],
            ascending=False,
        ).reset_index(drop=True)
    args.output_csv.parent.mkdir(parents=True, exist_ok=True)
    report.to_csv(args.output_csv, index=False, encoding="utf-8-sig")
    input_sources = sorted({source["path"] for source in daily_sources})
    residual_file_sources = sorted(
        {source["path"] for source in residual_sources}
    )
    if residual_file_sources:
        lmm_note = (
            "偵測到落盤殘差／DHI 對齊來源："
            + ", ".join(residual_file_sources)
            + "；落盤非空欄位優先，缺漏才由下述分析補齊。"
            + lmm_note
        )
    else:
        lmm_note = "output_milk 未找到落盤 LMM 殘差欄位；" + lmm_note
    write_markdown(
        args.output_md,
        report,
        scanned_files,
        input_sources,
        lmm_note,
        panel["cow_id"].nunique(),
    )

    counts = _type_counts(report)
    print(
        f"研究期間 {ANALYSIS_START:%Y-%m-%d}～{ANALYSIS_END:%Y-%m-%d}｜"
        f"掃描 {panel['cow_id'].nunique()} 頭牛、{len(panel)} 筆有效個體日"
    )
    print(f"LMM／DHI：{lmm_note}")
    print(
        f"觸發至少一項規則：{len(report)} 頭｜"
        + "；".join(
            f"{code} {counts[code][0]} 頭/{counts[code][1]} 件"
            for code in ("A", "B", "C", "D")
        )
    )
    if report.empty:
        print("沒有牛隻觸發目前設定的極端異常規則。")
    else:
        display_columns = [
            "cow_id", "trigger_types", "valid_days", "last_record_date",
            "minimum_milk_kg", "maximum_milk_kg", "maximum_gap_days",
            "residual_min_kg", "residual_max_kg",
        ]
        print(report[display_columns].to_string(index=False))
    print(f"CSV：{args.output_csv}")
    print(f"Markdown：{args.output_md}")


if __name__ == "__main__":
    main()
