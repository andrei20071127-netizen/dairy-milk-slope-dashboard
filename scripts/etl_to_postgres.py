#!/usr/bin/env python3
"""Validate local audit and Step 4 outputs, then upsert them into PostgreSQL."""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys
import time
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
AUDIT_FIELDS = (
    "cow_id",
    "record_date",
    "dim",
    "parity",
    "segment_id",
    "fit_status",
    "fit_method",
    "fallback_used",
    "fallback_reason",
    "d_wood_all_data",
    "residual_wood_all_data",
    "pred_wood_random_slope",
    "residual_wood_random_slope",
    "dim_alignment_status",
    "model_group_id",
    "is_outlier",
    "daily_milk",
    "thi_mean",
    "pred_quad",
    "residual_quad",
    "pred_wood",
    "gap_days",
    "outlier_reason",
)
SUMMARY_JSON_FIELDS = (
    "wood_parameter_constraints",
    "fit_status_thresholds",
    "core_250d_coverage",
    "fit_status_distribution",
    "fit_method_distribution",
    "fallback_reason_distribution",
    "health_summary",
    "comfort_rmse_top10",
    "model_diff_rmse_top10",
    "cross_parity_missing_early_cows",
)
COHORT_DATA_GROUPS = {
    "legacy": "old_legacy",
    "cleaned_all": "new_clean_all",
}
BEST_KEY_BY_COHORT = {
    "legacy": "legacy",
    "cleaned_all": "cleaned_all",
    "core_herd": "core_herd",
}


def json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str) and value.strip().casefold() in {
        "nan", "inf", "+inf", "-inf", "infinity", "+infinity", "-infinity",
    }:
        return None
    if isinstance(value, int | str | bool) or value is None:
        return value
    return value


def read_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as file:
        value = json.load(file)
    if not isinstance(value, dict):
        raise ValueError(f"{path} 必須是 JSON object。")
    nested = value.get("data")
    if isinstance(nested, dict) and "records" in nested:
        value = nested
    return json_safe(value)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def first_value(row: dict[str, Any], *names: str) -> Any:
    for name in names:
        if name in row:
            return row[name]
    return None


def text_value(value: Any) -> str | None:
    if value is None:
        return None
    result = str(value).strip()
    if not result or result.casefold() in {"nan", "none", "null", "nat"}:
        return None
    return result


def cow_id_value(value: Any) -> str | None:
    value = text_value(value)
    if value is None:
        return None
    try:
        number = float(value)
    except ValueError:
        return value
    return str(int(number)) if number.is_integer() else value


def segment_value(value: Any) -> str:
    result = text_value(value)
    if result is None:
        return "unsegmented"
    try:
        number = float(result)
    except ValueError:
        return result
    return str(int(number)) if number.is_integer() else result


def number_value(value: Any) -> float | None:
    if value is None or isinstance(value, str) and not value.strip():
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def integer_value(value: Any) -> int | None:
    number = number_value(value)
    return int(number) if number is not None and number.is_integer() else None


def bool_value(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().casefold() in {"true", "1", "yes", "y"}


def date_value(value: Any) -> date:
    raw = text_value(value)
    if raw is None:
        raise ValueError("稽核紀錄缺少 record_date/date。")
    try:
        return date.fromisoformat(raw[:10])
    except ValueError as exc:
        raise ValueError(f"無效的紀錄日期：{raw}") from exc


def normalize_record(row: dict[str, Any]) -> dict[str, Any]:
    cow_id = cow_id_value(first_value(row, "cow_id", "牛號"))
    if cow_id is None:
        raise ValueError("稽核紀錄缺少 cow_id。")
    is_outlier = bool_value(
        first_value(row, "is_outlier", "is_outlier_modeling")
    )
    date_field = first_value(row, "record_date", "date")
    result = {
        "cow_id": cow_id,
        "is_core_250d": bool_value(row.get("is_core_250d")),
        "record_date": date_value(date_field),
        "dim": number_value(row.get("dim")),
        "parity": integer_value(row.get("parity")),
        "segment_id": segment_value(row.get("segment_id")),
        "fit_status": text_value(row.get("fit_status")),
        "fit_method": text_value(row.get("fit_method")),
        "fallback_used": bool_value(row.get("fallback_used")),
        "fallback_reason": text_value(row.get("fallback_reason")),
        "d_wood_all_data": number_value(
            first_value(row, "d_wood_all_data", "pred_wood_all_data")
        ),
        "residual_wood_all_data": number_value(
            row.get("residual_wood_all_data")
        ),
        "pred_wood_random_slope": number_value(
            row.get("pred_wood_random_slope")
        ),
        "residual_wood_random_slope": number_value(
            row.get("residual_wood_random_slope")
        ),
        "dim_alignment_status": text_value(row.get("dim_alignment_status")),
        "model_group_id": text_value(row.get("model_group_id")),
        "is_outlier": is_outlier,
        "daily_milk": number_value(row.get("daily_milk")),
        "thi_mean": number_value(row.get("thi_mean")),
        "pred_quad": number_value(row.get("pred_quad")),
        "residual_quad": number_value(row.get("residual_quad")),
        "pred_wood": number_value(row.get("pred_wood")),
        "gap_days": integer_value(row.get("gap_days")),
        "outlier_reason": text_value(row.get("outlier_reason")),
    }
    return result


def read_optional_csv(path: Path) -> list[dict[str, str]]:
    return read_csv(path) if path.is_file() else []


def build_summary(
    payload: dict[str, Any] | None,
    records: list[dict[str, Any]],
    output_dir: Path,
) -> dict[str, Any]:
    source = payload or {}
    summary = {
        "key": "latest",
        "comfort_threshold": source.get("comfort_threshold", "THI < 68"),
        "quadratic_grouping": source.get("quadratic_grouping"),
        "wood_curve": source.get("wood_curve"),
    }
    for field in SUMMARY_JSON_FIELDS:
        if field in source:
            summary[field] = source[field]
        else:
            filename = {
                "health_summary": "milk_model_health_summary.csv",
                "comfort_rmse_top10": "comfort_rmse_top10.csv",
                "model_diff_rmse_top10": "model_diff_rmse_top10.csv",
                "cross_parity_missing_early_cows":
                    "cross_parity_missing_early_cows.csv",
            }.get(field)
            if filename:
                summary[field] = read_optional_csv(output_dir / filename)
            else:
                summary[field] = {}
    status_counts = Counter(
        row["fit_status"] for row in records if row["fit_status"]
    )
    method_counts = Counter(
        row["fit_method"] for row in records if row["fit_method"]
    )
    fallback_counts = Counter(
        row["fallback_reason"] for row in records if row["fallback_reason"]
    )
    summary["fit_status_distribution"] = (
        summary["fit_status_distribution"] or dict(status_counts)
    )
    summary["fit_method_distribution"] = (
        summary["fit_method_distribution"] or dict(method_counts)
    )
    summary["fallback_reason_distribution"] = (
        summary["fallback_reason_distribution"] or dict(fallback_counts)
    )
    summary["core_250d_coverage"] = (
        summary["core_250d_coverage"]
        or {
            "core_cows": len({
                row["cow_id"] for row in records
                if bool_value(row.get("is_core_250d"))
            }),
            "total_cows": len({row["cow_id"] for row in records}),
            "core_records": sum(
                bool_value(row.get("is_core_250d")) for row in records
            ),
            "total_records": len(records),
        }
    )
    if not summary["quadratic_grouping"]:
        summary["quadratic_grouping"] = (
            "cow_id × parity × segment_id"
        )
    if not summary["wood_curve"]:
        summary["wood_curve"] = "y = a * DIM**b * exp(-c * DIM)"
    summary["wood_parameter_constraints"] = (
        summary["wood_parameter_constraints"]
        or {"a": "> 0", "b": "> 0", "c": "> 0", "t_peak_days": [30, 100]}
    )
    summary["fit_status_thresholds"] = summary["fit_status_thresholds"] or {}
    summary["health_summary"] = summary["health_summary"] or []
    summary["comfort_rmse_top10"] = summary["comfort_rmse_top10"] or []
    summary["model_diff_rmse_top10"] = (
        summary["model_diff_rmse_top10"] or []
    )
    summary["cross_parity_missing_early_cows"] = (
        summary["cross_parity_missing_early_cows"] or []
    )
    return json_safe(summary)


def build_cows(records: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    by_cow: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in records:
        by_cow[row["cow_id"]].append(row)
    result = []
    for cow_id, cow_records in sorted(by_cow.items()):
        latest_parity = max(
            (row for row in cow_records if row["parity"] is not None),
            key=lambda row: row["record_date"],
            default=None,
        )
        is_core = any(bool_value(row.get("is_core_250d")) for row in cow_records)
        reasons = sorted({
            row["outlier_reason"]
            for row in cow_records
            if row["is_outlier"] and row["outlier_reason"]
        })
        flags = []
        if cow_id == "11232":
            flags.append("legacy exclusion: cow_id 11232")
        if reasons:
            flags.append("outlier records: " + "; ".join(reasons))
        result.append((
            cow_id,
            latest_parity["parity"] if latest_parity else None,
            is_core,
            " | ".join(flags) or None,
        ))
    return result


def read_step4_metrics(
    step4_json: Path,
    old_new_csv: Path,
    all_core_csv: Path,
) -> list[tuple[Any, ...]]:
    step4 = read_json(step4_json)
    best = step4.get("best_correlations")
    if not isinstance(best, dict):
        raise ValueError(f"{step4_json} 缺少 best_correlations。")
    exclusion_notes = json_safe(step4.get("exclusion_impact") or {})
    old_new = read_csv(old_new_csv)
    all_core = read_csv(all_core_csv)
    result: list[tuple[Any, ...]] = []

    for cohort, data_group in COHORT_DATA_GROUPS.items():
        selected = [row for row in old_new if row.get("data_group") == data_group]
        if not selected:
            raise ValueError(
                f"{old_new_csv} 缺少 data_group={data_group!r}。"
            )
        for row in selected:
            result.append(make_metric_row(
                row,
                cohort,
                row.get("n"),
                row.get("pearson_r"),
                row.get("linear_slope"),
                row.get("r2_linear"),
                best,
                exclusion_notes,
            ))

    for row in all_core:
        result.append(make_metric_row(
            row,
            "core_herd",
            row.get("n_core"),
            row.get("pearson_r_core"),
            row.get("linear_slope_core"),
            row.get("r2_linear_core"),
            best,
            exclusion_notes,
        ))

    keys = [(row[0], row[1], row[2]) for row in result]
    if len(keys) != len(set(keys)):
        raise ValueError("Step 4 輸入包含重複的 (cohort, metric, lag_days)。")
    return result


def make_metric_row(
    row: dict[str, str],
    cohort: str,
    n_value: Any,
    pearson_value: Any,
    slope_value: Any,
    r2_value: Any,
    best: dict[str, Any],
    exclusion_notes: dict[str, Any],
) -> tuple[Any, ...]:
    metric = text_value(row.get("metric"))
    lag_days = integer_value(row.get("lag_days"))
    if not metric or lag_days is None or not 0 <= lag_days <= 7:
        raise ValueError(f"Step 4 指標或 lag_days 無效：{row!r}")
    best_entry = best.get(BEST_KEY_BY_COHORT[cohort])
    if not isinstance(best_entry, dict):
        raise ValueError(f"Step 4 摘要缺少 cohort {cohort!r} 的最佳關聯。")
    is_best = (
        metric == text_value(best_entry.get("metric"))
        and lag_days == integer_value(best_entry.get("lag_days"))
    )
    notes = dict(exclusion_notes)
    notes["cohort"] = cohort
    return (
        cohort,
        metric,
        lag_days,
        integer_value(n_value) or 0,
        number_value(pearson_value),
        number_value(slope_value),
        number_value(r2_value),
        is_best,
        json_safe(notes),
    )


def load_inputs(args: argparse.Namespace) -> dict[str, Any]:
    audit_json = args.audit_json or Path("/tmp/audit_body.json")
    payload: dict[str, Any] | None = None
    if audit_json.is_file():
        payload = read_json(audit_json)
        raw_records = payload.get("records")
        if not isinstance(raw_records, list):
            raise ValueError(f"{audit_json} 缺少 records array。")
    else:
        if args.audit_json:
            raise FileNotFoundError(f"找不到指定稽核 JSON：{audit_json}")
        predictions_path = args.output_dir / "milk_model_predictions.csv"
        if not predictions_path.is_file():
            raise FileNotFoundError(
                "找不到 /tmp/audit_body.json 或 "
                f"{predictions_path}。請先產生本機模型稽核資料。"
            )
        raw_records = read_csv(predictions_path)

    records = [normalize_record(row) for row in raw_records]
    if not records:
        raise ValueError("稽核來源沒有任何 records。")
    record_keys = [
        (row["cow_id"], row["record_date"], row["segment_id"])
        for row in records
    ]
    if len(record_keys) != len(set(record_keys)):
        raise ValueError(
            "稽核 records 的 (cow_id, record_date, segment_id) 有重複值。"
        )
    summary = build_summary(payload, records, args.output_dir)
    metrics = read_step4_metrics(
        args.step4_json,
        args.old_new_csv,
        args.all_core_csv,
    )
    json.dumps(summary, allow_nan=False)
    for metric_row in metrics:
        json.dumps(metric_row[-1], allow_nan=False)
    return {
        "cows": build_cows(records),
        "records": records,
        "summary": summary,
        "metrics": metrics,
    }


def upsert_all(
    data: dict[str, Any], database_url: str
) -> dict[str, float]:
    try:
        import psycopg
        from psycopg.types.json import Jsonb
    except ImportError as exc:
        raise RuntimeError(
            "缺少 psycopg，請先安裝 requirements.txt。"
        ) from exc

    if not database_url.startswith(("postgresql://", "postgres://")):
        raise ValueError(
            "DATABASE_URL 必須使用 postgresql:// 或 postgres:// 連線字串。"
        )

    cow_sql = """
        INSERT INTO cows (cow_id, parity, is_core_250d, exclusion_flag)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (cow_id) DO UPDATE SET
            parity = EXCLUDED.parity,
            is_core_250d = EXCLUDED.is_core_250d,
            exclusion_flag = EXCLUDED.exclusion_flag,
            updated_at = NOW()
    """
    record_columns = AUDIT_FIELDS
    record_sql = f"""
        INSERT INTO milk_model_records ({", ".join(record_columns)})
        VALUES ({", ".join(["%s"] * len(record_columns))})
        ON CONFLICT (cow_id, record_date, segment_id) DO UPDATE SET
            {", ".join(
                f"{column} = EXCLUDED.{column}"
                for column in record_columns
                if column not in {"cow_id", "record_date", "segment_id"}
            )},
            updated_at = NOW()
    """
    summary_fields = (
        "wood_parameter_constraints",
        "fit_status_thresholds",
        "core_250d_coverage",
        "fit_status_distribution",
        "fit_method_distribution",
        "fallback_reason_distribution",
        "health_summary",
        "comfort_rmse_top10",
        "model_diff_rmse_top10",
        "cross_parity_missing_early_cows",
    )
    summary_columns = (
        "key",
        "comfort_threshold",
        "quadratic_grouping",
        "wood_curve",
        *summary_fields,
    )
    summary_sql = f"""
        INSERT INTO audit_summary ({", ".join(summary_columns)})
        VALUES ({", ".join(["%s"] * len(summary_columns))})
        ON CONFLICT (key) DO UPDATE SET
            {", ".join(
                f"{column} = EXCLUDED.{column}"
                for column in summary_columns if column != "key"
            )},
            updated_at = NOW()
    """
    metric_columns = (
        "cohort",
        "metric",
        "lag_days",
        "n",
        "pearson_r",
        "linear_slope",
        "r2_linear",
        "is_best_for_cohort",
        "exclusion_notes",
    )
    metric_sql = f"""
        INSERT INTO thi_step4_metrics ({", ".join(metric_columns)})
        VALUES ({", ".join(["%s"] * len(metric_columns))})
        ON CONFLICT (cohort, metric, lag_days) DO UPDATE SET
            n = EXCLUDED.n,
            pearson_r = EXCLUDED.pearson_r,
            linear_slope = EXCLUDED.linear_slope,
            r2_linear = EXCLUDED.r2_linear,
            is_best_for_cohort = EXCLUDED.is_best_for_cohort,
            exclusion_notes = EXCLUDED.exclusion_notes,
            updated_at = NOW()
    """

    summary = data["summary"]
    summary_params = (
        summary["key"],
        summary["comfort_threshold"],
        summary["quadratic_grouping"],
        summary["wood_curve"],
        *(Jsonb(summary[field]) for field in summary_fields),
    )
    metric_params = [
        (*row[:8], Jsonb(row[8])) for row in data["metrics"]
    ]
    record_params = [
        tuple(row[field] for field in record_columns)
        for row in data["records"]
    ]

    timings: dict[str, float] = {}
    with psycopg.connect(database_url) as connection:
        with connection.cursor() as cursor:
            table_started = time.perf_counter()
            cursor.executemany(cow_sql, data["cows"])
            timings["cows"] = time.perf_counter() - table_started
            table_started = time.perf_counter()
            cursor.executemany(record_sql, record_params)
            timings["milk_model_records"] = time.perf_counter() - table_started
            table_started = time.perf_counter()
            cursor.execute(summary_sql, summary_params)
            timings["audit_summary"] = time.perf_counter() - table_started
            table_started = time.perf_counter()
            cursor.executemany(metric_sql, metric_params)
            timings["thi_step4_metrics"] = time.perf_counter() - table_started
    return timings


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="只驗證，不連線或寫入資料庫")
    parser.add_argument("--audit-json", type=Path)
    parser.add_argument("--step4-json", type=Path, default=ROOT / "public_reports/thi_step4_latest.json")
    parser.add_argument("--old-new-csv", type=Path, default=ROOT / "output_milk/thi_old_new_comparison.csv")
    parser.add_argument("--all-core-csv", type=Path, default=ROOT / "output_milk/thi_all_vs_core_lag_comparison.csv")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "output_milk")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    started_at = time.perf_counter()
    try:
        data = load_inputs(args)
        validated_at = time.perf_counter()
        timings = {
            "cows": 0.0,
            "milk_model_records": 0.0,
            "audit_summary": 0.0,
            "thi_step4_metrics": 0.0,
        }
        if not args.dry_run:
            database_url = os.environ.get("DATABASE_URL")
            if not database_url:
                raise ValueError("正式寫入需要設定環境變數 DATABASE_URL。")
            timings = upsert_all(data, database_url)
        finished_at = time.perf_counter()
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"ETL 失敗：{exc}", file=sys.stderr)
        return 1

    print("ETL 驗證完成" + ("（dry-run，未連線／寫入）" if args.dry_run else ""))
    counts = {
        "cows": len(data["cows"]),
        "milk_model_records": len(data["records"]),
        "audit_summary": 1,
        "thi_step4_metrics": len(data["metrics"]),
    }
    for table, count in counts.items():
        phase = "驗證" if args.dry_run else "寫入"
        print(f"  {table}: {count:,} rows, {phase} {timings[table]:.2f}s")
    print(f"  驗證耗時: {validated_at - started_at:.2f}s")
    print(f"  總耗時: {finished_at - started_at:.2f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
