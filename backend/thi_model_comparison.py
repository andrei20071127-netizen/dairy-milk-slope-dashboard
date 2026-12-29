from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from backend.microclimate import (
    NIGHT_END_HOUR,
    NIGHT_START_HOUR,
    _student_t_two_sided_p,
    compute_exposure_metrics,
    load_barn_observations,
    load_station_observations,
)
from backend.yield_residuals import (
    EXPOSURE_COLUMNS,
    summarize_daily_heat,
)


LAGS = tuple(range(8))
THI_STRATA = ("<68", "68–77", ">=78", "THI unavailable")
BASE_INDICATORS = tuple(dict.fromkeys((
    *EXPOSURE_COLUMNS,
    "night_thi_mean",
    "night_thi_max",
)))
ALIAS_INDICATORS = (
    "int_thi_mean",
    "int_stress_pct",
    "int_mod_pct",
    "night_mod_pct",
    "night_thi_below68_max_consecutive_hours",
    "ext_thi_mean",
    "ext_stress_pct",
    "ext_mod_pct",
)
ANALYSIS_INDICATORS = (
    *BASE_INDICATORS,
    *(f"cwa_{column}" for column in BASE_INDICATORS),
    *ALIAS_INDICATORS,
)
RESIDUAL_BY_METHOD = {
    "wood_re_slope": "residual_wood_random_slope",
    "quad_reml": "residual_quad",
    "fallback_parity": "residual_wood",
}
PREDICTION_REQUIRED_COLUMNS = {
    "date",
    "cow_id",
    "daily_milk",
    "yield_residual",
    "residual_quad",
    "residual_wood",
    "residual_wood_random_slope",
    "fit_status",
    "fit_method",
    "fallback_reason",
    "is_outlier_modeling",
    "is_core_250d",
}
EXPLORATORY_NOTE = (
    "所有關聯、排序與差異均為探索性／描述性結果，不宣稱因果；"
    "同日多頭牛的回歸 p 值使用日期叢集穩健標準誤，Pearson p 值使用傳統 t 近似。"
)


def _as_boolean(values: pd.Series) -> pd.Series:
    if pd.api.types.is_bool_dtype(values):
        return values.fillna(False).astype(bool)
    return (
        values.astype("string")
        .str.strip()
        .str.casefold()
        .isin({"true", "1", "yes", "y"})
        .fillna(False)
        .astype(bool)
    )


def _safe_float(value: Any, digits: int = 8) -> float | None:
    if value is None or pd.isna(value):
        return None
    number = float(value)
    return round(number, digits) if np.isfinite(number) else None


def _nullable_float(value: Any) -> float | None:
    return _safe_float(value) if pd.notna(value) else None


def _night_mean_max(observations: pd.DataFrame) -> pd.DataFrame:
    if observations.empty:
        return pd.DataFrame(columns=[
            "date", "night_thi_mean", "night_thi_max",
        ])
    work = observations.copy()
    work["datetime"] = pd.to_datetime(work["datetime"], errors="coerce")
    work["thi"] = pd.to_numeric(work["thi"], errors="coerce")
    work = (
        work.dropna(subset=["datetime", "thi"])
        .drop_duplicates("datetime")
        .copy()
    )
    work["night_date"] = work["datetime"].dt.normalize()
    before_six = work["datetime"].dt.hour < NIGHT_END_HOUR
    work.loc[before_six, "night_date"] -= pd.Timedelta(days=1)
    is_night = (
        (work["datetime"].dt.hour >= NIGHT_START_HOUR) | before_six
    )
    night = work.loc[is_night]
    result = night.groupby("night_date", as_index=False).agg(
        date=("night_date", "first"),
        night_thi_mean=("thi", "mean"),
        night_thi_max=("thi", "max"),
        night_observations_derived=("thi", "count"),
    )
    insufficient = result["night_observations_derived"] < 4
    result.loc[insufficient, ["night_thi_mean", "night_thi_max"]] = np.nan
    return result[["date", "night_thi_mean", "night_thi_max"]]


def _daily_heat(observations: pd.DataFrame) -> pd.DataFrame:
    heat = summarize_daily_heat(
        observations,
        compute_exposure_metrics(observations),
    )
    night = _night_mean_max(observations)
    if "night_thi_mean" in heat:
        heat = heat.drop(columns=["night_thi_mean", "night_thi_max"])
    return heat.merge(night, on="date", how="outer").sort_values(
        "date"
    ).reset_index(drop=True)


def _daily_band_percent(observations: pd.DataFrame) -> pd.DataFrame:
    if observations.empty:
        return pd.DataFrame(columns=["date", "mod_pct"])
    work = observations.copy()
    work["datetime"] = pd.to_datetime(work["datetime"], errors="coerce")
    work["thi"] = pd.to_numeric(work["thi"], errors="coerce")
    work = work.dropna(subset=["datetime", "thi"]).copy()
    work["date"] = work["datetime"].dt.normalize()
    work["is_moderate"] = work["thi"].ge(78) & work["thi"].lt(89)
    return work.groupby("date", as_index=False).agg(
        mod_pct=("is_moderate", lambda values: values.mean() * 100.0)
    )


def _normalize_heat_frame(frame: pd.DataFrame, prefix: str = "") -> pd.DataFrame:
    heat = frame.copy()
    if "date" not in heat:
        heat["date"] = pd.Series(dtype="datetime64[ns]")
    heat["date"] = pd.to_datetime(heat["date"], errors="coerce").dt.normalize()
    heat = heat.dropna(subset=["date"]).drop_duplicates("date", keep="last")
    for column in BASE_INDICATORS:
        if column not in heat:
            heat[column] = np.nan
        heat[column] = pd.to_numeric(heat[column], errors="coerce")
    heat = heat[["date", *BASE_INDICATORS]].copy()
    if prefix:
        heat = heat.rename(columns={
            column: f"{prefix}{column}" for column in BASE_INDICATORS
        })
    return heat


def build_thi_indicator_frame(
    barn_observations: pd.DataFrame,
    station_observations: pd.DataFrame | None = None,
) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    """Create date-keyed barn and reference-station metrics using shared THI rules."""
    barn_daily = _daily_heat(barn_observations)
    barn_band = _daily_band_percent(barn_observations).rename(
        columns={"mod_pct": "int_mod_pct"}
    )
    barn = _normalize_heat_frame(barn_daily)
    barn = barn.merge(barn_band, on="date", how="outer")
    barn["int_thi_mean"] = barn["thi_mean"]
    barn["int_stress_pct"] = barn["thi72_pct"]
    barn["night_mod_pct"] = barn["night_thi78_pct"]
    barn["night_thi_below68_max_consecutive_hours"] = (
        barn["night_thi_below68_longest_hours"]
    )

    station_observations = (
        station_observations
        if station_observations is not None
        else pd.DataFrame()
    )
    station_daily = _normalize_heat_frame(
        _daily_heat(station_observations),
        prefix="cwa_",
    )
    station_band = _daily_band_percent(station_observations).rename(
        columns={"mod_pct": "ext_mod_pct"}
    )
    station_daily = station_daily.merge(station_band, on="date", how="outer")
    station_daily["ext_thi_mean"] = station_daily["cwa_thi_mean"]
    station_daily["ext_stress_pct"] = station_daily["cwa_thi72_pct"]

    indicators = barn.merge(station_daily, on="date", how="outer").sort_values(
        "date"
    ).reset_index(drop=True)
    for column in ANALYSIS_INDICATORS:
        if column not in indicators:
            indicators[column] = np.nan
        indicators[column] = pd.to_numeric(indicators[column], errors="coerce")

    inventory = _indicator_inventory()
    return indicators, inventory


def _indicator_inventory() -> list[dict[str, Any]]:
    definitions = {
        "thi_mean": ("Daily mean THI from valid hourly observations", "THI"),
        "thi_max": ("Daily maximum hourly THI", "THI"),
        "night_thi_mean": ("Mean THI from 18:00 through 05:59, keyed to night start date; requires >=4 observations", "THI"),
        "night_thi_max": ("Maximum hourly THI from 18:00 through 05:59; requires >=4 observations", "THI"),
        "thi72_hours": ("Observed hours with THI >= 72", "hours"),
        "thi72_longest_hours": ("Longest contiguous observed run with THI >= 72", "hours"),
        "thi78_hours": ("Observed hours with THI >= 78", "hours"),
        "thi78_longest_hours": ("Longest contiguous observed run with THI >= 78", "hours"),
        "thi72_pct": ("Percentage of observed hours with THI >= 72", "%"),
        "thi78_pct": ("Percentage of observed hours with THI >= 78", "%"),
        "thi72_excess_unit_hours": ("Sum of max(THI - 72, 0) over observed hours", "THI-unit-hours"),
        "thi78_excess_unit_hours": ("Sum of max(THI - 78, 0) over observed hours", "THI-unit-hours"),
        "night_thi72_hours": ("Night hours with THI >= 72", "hours"),
        "night_thi72_longest_hours": ("Longest contiguous night run with THI >= 72", "hours"),
        "night_thi72_excess_unit_hours": ("Night sum of max(THI - 72, 0)", "THI-unit-hours"),
        "night_thi72_pct": ("Percentage of observed night hours with THI >= 72", "%"),
        "night_thi78_hours": ("Night hours with THI >= 78", "hours"),
        "night_thi78_longest_hours": ("Longest contiguous night run with THI >= 78", "hours"),
        "night_thi78_excess_unit_hours": ("Night sum of max(THI - 78, 0)", "THI-unit-hours"),
        "night_thi78_pct": ("Percentage of observed night hours with THI >= 78", "%"),
        "night_thi_below68_longest_hours": ("Longest contiguous night cooling run with THI < 68", "hours"),
    }
    inventory = []
    for metric in BASE_INDICATORS:
        description, unit = definitions[metric]
        inventory.append({
            "metric": metric,
            "source": "barn_internal",
            "definition": description,
            "unit": unit,
            "included_in_lag_analysis": True,
            "lag_convention": "calendar-day exposure at outcome date minus lag",
            "alias_of": "",
        })
        cwa_metric = f"cwa_{metric}"
        inventory.append({
            "metric": cwa_metric,
            "source": "CWA reference station",
            "definition": f"Reference-station version; {description}",
            "unit": unit,
            "included_in_lag_analysis": True,
            "lag_convention": "calendar-day exposure at outcome date minus lag",
            "alias_of": "",
        })
    aliases = (
        ("int_thi_mean", "thi_mean", "Daily internal THI mean alias used by thi_analysis.py"),
        ("int_stress_pct", "thi72_pct", "Daily internal percentage with THI >= 72"),
        ("int_mod_pct", "", "Daily internal percentage with 78 <= THI < 89"),
        ("night_mod_pct", "night_thi78_pct", "Existing night-thi78 percentage alias"),
        ("night_thi_below68_max_consecutive_hours", "night_thi_below68_longest_hours", "Existing alert-rule alias"),
        ("ext_thi_mean", "cwa_thi_mean", "Daily external/CWA THI mean alias used by thi_analysis.py"),
        ("ext_stress_pct", "cwa_thi72_pct", "Daily CWA percentage with THI >= 72"),
        ("ext_mod_pct", "", "Daily CWA percentage with 78 <= THI < 89"),
    )
    for metric, alias_of, definition in aliases:
        inventory.append({
            "metric": metric,
            "source": "legacy_alias_or_daily_derivation",
            "definition": definition,
            "unit": "%" if metric.endswith("_pct") else (
                "hours" if metric.endswith("_hours") else "THI"
            ),
            "included_in_lag_analysis": True,
            "lag_convention": "calendar-day exposure at outcome date minus lag",
            "alias_of": alias_of,
        })
    for metric, source in (
        ("thi_level_internal", "barn_internal"),
        ("thi_level_external", "CWA reference station"),
    ):
        inventory.append({
            "metric": metric,
            "source": "thi_analysis.py hourly classifications: " + source,
            "definition": "Categorical levels: <72, 72–<78, 78–<89, >=89; summarized through numeric exposure metrics and THI strata, not regressed as category codes.",
            "unit": "category",
            "included_in_lag_analysis": False,
            "lag_convention": "not applicable",
            "alias_of": "",
        })
    for metric, source in (
        ("is_stress_72_plus", "barn_internal"),
        ("is_moderate_78_89", "barn_internal"),
        ("is_stress_72_plus", "CWA reference station"),
        ("is_moderate_78_89", "CWA reference station"),
    ):
        inventory.append({
            "metric": metric,
            "source": "thi_analysis.py hourly flags: " + source,
            "definition": "Hourly THI >= 72 or 78 <= THI < 89 boolean; daily percentages are analyzed as int_stress_pct/int_mod_pct and ext_stress_pct/ext_mod_pct.",
            "unit": "boolean",
            "included_in_lag_analysis": False,
            "lag_convention": "hourly flags summarized to daily percentages",
            "alias_of": "",
        })
    for metric, source in (
        ("int_mom_diff_pct", "barn_internal"),
        ("ext_mom_diff_pct", "CWA reference station"),
    ):
        inventory.append({
            "metric": metric,
            "source": "thi_analysis.py monthly summary: " + source,
            "definition": "Month-over-month change in monthly THI>=72 share; monthly derived outcomes are not daily Lag 0–7 exposures.",
            "unit": "percentage points",
            "included_in_lag_analysis": False,
            "lag_convention": "not applicable",
            "alias_of": "",
        })
    inventory.append(
        {
            "metric": "valid_observations / night_observations",
            "source": "backend.microclimate.compute_exposure_metrics",
            "definition": "Hourly sensor coverage counts; retained for quality audit, not treated as THI exposure predictors.",
            "unit": "observations",
            "included_in_lag_analysis": False,
            "lag_convention": "not applicable",
            "alias_of": "",
        }
    )
    return inventory


def _prepare_predictions(predictions: pd.DataFrame) -> pd.DataFrame:
    missing = PREDICTION_REQUIRED_COLUMNS - set(predictions.columns)
    if missing:
        raise ValueError(
            "Step 3 model prediction report is missing columns: "
            + ", ".join(sorted(missing))
        )
    frame = predictions.copy()
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce").dt.normalize()
    frame["cow_id"] = frame["cow_id"].astype("string").str.strip()
    frame["fit_status"] = (
        frame["fit_status"].astype("string").str.strip().str.upper()
    )
    frame["fit_method"] = (
        frame["fit_method"].astype("string").str.strip()
    )
    frame["is_outlier_modeling"] = _as_boolean(frame["is_outlier_modeling"])
    frame["is_core_250d"] = _as_boolean(frame["is_core_250d"])
    for column in (
        "daily_milk",
        "yield_residual",
        "residual_quad",
        "residual_wood",
        "residual_wood_random_slope",
    ):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame["legacy_residual"] = frame["yield_residual"]
    frame["new_residual"] = np.nan
    for method, residual_column in RESIDUAL_BY_METHOD.items():
        method_rows = frame["fit_method"] == method
        frame.loc[method_rows, "new_residual"] = frame.loc[
            method_rows, residual_column
        ]
    return frame


def _prepare_groups(frame: pd.DataFrame) -> tuple[dict[str, pd.DataFrame], dict[str, Any]]:
    clean_population = (
        ~frame["is_outlier_modeling"]
        & frame["fit_status"].ne("FAIL")
    )
    fit_eligible = frame["fit_status"].isin({"OK", "WARN"})
    clean_fit = clean_population & fit_eligible
    core_fit = clean_fit & frame["is_core_250d"]
    valid_milk = np.isfinite(
        frame["daily_milk"].to_numpy(dtype=float, na_value=np.nan)
    )
    cow_11232 = frame["cow_id"].eq("11232")
    groups = {
        "old_legacy": (frame, "legacy_residual"),
        "legacy_excluding_11232_and_outliers": (
            frame[
                (frame["cow_id"] != "11232")
                & ~frame["is_outlier_modeling"]
            ],
            "legacy_residual",
        ),
        "new_clean_all": (frame.loc[clean_fit], "new_residual"),
        "new_clean_core": (frame.loc[core_fit], "new_residual"),
        "new_ok_only_all": (
            frame.loc[clean_fit & frame["fit_status"].eq("OK")],
            "new_residual",
        ),
        "new_ok_only_core": (
            frame.loc[
                core_fit & frame["fit_status"].eq("OK")
            ],
            "new_residual",
        ),
    }
    details = {
        "input_rows": int(len(frame)),
        "input_cows": int(frame["cow_id"].nunique()),
        "core_cows": int(frame.loc[frame["is_core_250d"], "cow_id"].nunique()),
        "valid_milk_rows": int(valid_milk.sum()),
        "core_rows": int((frame["is_core_250d"] & valid_milk).sum()),
        "outlier_rows": int(frame["is_outlier_modeling"].sum()),
        "fail_rows": int(frame["fit_status"].eq("FAIL").sum()),
        "na_no_comfort_rows": int(
            frame["fit_status"].eq("NA_NO_COMFORT").sum()
        ),
        "clean_population_rows_excluding_outlier_and_fail": int(
            clean_population.sum()
        ),
        "clean_fit_rows_used_after_excluding_na_no_comfort": int(
            clean_fit.sum()
        ),
        "clean_fit_rows_excluded_for_na_no_comfort": int(
            (clean_population & ~fit_eligible).sum()
        ),
        "core_clean_fit_rows": int(core_fit.sum()),
        "fail_cows": sorted(
            frame.loc[frame["fit_status"].eq("FAIL"), "cow_id"]
            .dropna().astype(str).unique().tolist()
        ),
        "cow_11232_rows": int(cow_11232.sum()),
        "cow_11232_legacy_residual_rows": int(
            (cow_11232 & frame["legacy_residual"].notna()).sum()
        ),
        "cow_11232_outlier_rows": int(
            (cow_11232 & frame["is_outlier_modeling"]).sum()
        ),
        "cow_11232_fail_rows": int(
            (cow_11232 & frame["fit_status"].eq("FAIL")).sum()
        ),
        "legacy_rows_after_excluding_11232_and_outliers": int(
            (
                (frame["cow_id"] != "11232")
                & ~frame["is_outlier_modeling"]
                & frame["legacy_residual"].notna()
            ).sum()
        ),
    }
    return groups, details


def _pearson_p_value(correlation: float, n: int) -> float | None:
    if n < 3:
        return None
    if abs(correlation) >= 1.0:
        return 0.0
    statistic = abs(correlation) * np.sqrt(
        (n - 2) / (1.0 - correlation * correlation)
    )
    return _safe_float(_student_t_two_sided_p(float(statistic), n - 2))


def _cluster_covariance(
    design: np.ndarray,
    residuals: np.ndarray,
    clusters: np.ndarray,
) -> tuple[np.ndarray | None, int]:
    unique_clusters = pd.unique(clusters)
    cluster_count = len(unique_clusters)
    n, parameter_count = design.shape
    if cluster_count < 2 or n <= parameter_count:
        return None, max(0, cluster_count - 1)
    bread = np.linalg.pinv(design.T @ design)
    meat = np.zeros((parameter_count, parameter_count), dtype=float)
    for cluster in unique_clusters:
        mask = clusters == cluster
        score = design[mask].T @ residuals[mask]
        meat += np.outer(score, score)
    correction = (
        cluster_count / (cluster_count - 1)
        * (n - 1) / (n - parameter_count)
    )
    covariance = correction * bread @ meat @ bread
    if not np.isfinite(covariance).all():
        return None, cluster_count - 1
    return covariance, cluster_count - 1


def _robust_p_values(
    coefficients: np.ndarray,
    covariance: np.ndarray | None,
    degrees_freedom: int,
) -> list[float | None]:
    if covariance is None or degrees_freedom < 1:
        return [None] * len(coefficients)
    p_values = []
    for coefficient, variance in zip(coefficients, np.diag(covariance)):
        if variance < 0 or not np.isfinite(variance):
            p_values.append(None)
            continue
        standard_error = float(np.sqrt(variance))
        statistic = (
            float("inf") if standard_error == 0 and coefficient != 0
            else 0.0 if standard_error == 0
            else abs(float(coefficient)) / standard_error
        )
        p_values.append(_safe_float(
            _student_t_two_sided_p(statistic, degrees_freedom)
        ))
    return p_values


def _regression_statistics(paired: pd.DataFrame) -> dict[str, Any]:
    numeric = paired[["x", "y", "date"]].copy()
    numeric["x"] = pd.to_numeric(numeric["x"], errors="coerce")
    numeric["y"] = pd.to_numeric(numeric["y"], errors="coerce")
    finite = np.isfinite(numeric["x"]) & np.isfinite(numeric["y"])
    numeric = numeric.loc[finite]
    n = len(numeric)
    result: dict[str, Any] = {
        "n": int(n),
        "date_clusters": int(numeric["date"].nunique()),
        "cow_count": int(paired.loc[numeric.index, "cow_id"].nunique()),
        "pearson_r": None,
        "pearson_p_value": None,
        "linear_intercept": None,
        "linear_slope": None,
        "linear_slope_p_value": None,
        "r2_linear": None,
        "quadratic_intercept": None,
        "quadratic_linear_coef": None,
        "quadratic_linear_p_value": None,
        "quadratic_squared_coef": None,
        "quadratic_squared_p_value": None,
        "r2_quadratic": None,
    }
    if n >= 2 and numeric["x"].nunique() > 1 and numeric["y"].nunique() > 1:
        correlation = float(np.corrcoef(numeric["x"], numeric["y"])[0, 1])
        if np.isfinite(correlation):
            result["pearson_r"] = _safe_float(correlation)
            result["pearson_p_value"] = _pearson_p_value(correlation, n)

    x = numeric["x"].to_numpy(dtype=float)
    y = numeric["y"].to_numpy(dtype=float)
    date_clusters = numeric["date"].to_numpy()
    total_sum_squares = float(np.sum((y - y.mean()) ** 2)) if n else 0.0
    if n >= 8 and np.unique(x).size >= 2 and total_sum_squares > 0:
        linear_design = np.column_stack([np.ones(n), x])
        linear_beta, _, rank, _ = np.linalg.lstsq(
            linear_design, y, rcond=None
        )
        if rank == 2:
            residuals = y - linear_design @ linear_beta
            covariance, df = _cluster_covariance(
                linear_design, residuals, date_clusters
            )
            p_values = _robust_p_values(linear_beta, covariance, df)
            result.update({
                "linear_intercept": _safe_float(linear_beta[0]),
                "linear_slope": _safe_float(linear_beta[1]),
                "linear_slope_p_value": p_values[1],
                "r2_linear": _safe_float(
                    1.0 - float(residuals @ residuals) / total_sum_squares
                ),
            })
    if n >= 10 and np.unique(x).size >= 3 and total_sum_squares > 0:
        x_center = float(x.mean())
        x_scale = float(x.std())
        if x_scale > 0:
            z = (x - x_center) / x_scale
            quadratic_design = np.column_stack([
                np.ones(n), z, np.square(z),
            ])
            beta_z, _, rank, _ = np.linalg.lstsq(
                quadratic_design, y, rcond=None
            )
            if rank == 3:
                residuals = y - quadratic_design @ beta_z
                covariance_z, df = _cluster_covariance(
                    quadratic_design, residuals, date_clusters
                )
                scale_squared = x_scale**2
                transform = np.array([
                    [1.0, -x_center / x_scale, x_center**2 / scale_squared],
                    [0.0, 1.0 / x_scale, -2.0 * x_center / scale_squared],
                    [0.0, 0.0, 1.0 / scale_squared],
                ])
                beta_raw = transform @ beta_z
                covariance_raw = (
                    transform @ covariance_z @ transform.T
                    if covariance_z is not None else None
                )
                p_values = _robust_p_values(beta_raw, covariance_raw, df)
                result.update({
                    "quadratic_intercept": _safe_float(beta_raw[0]),
                    "quadratic_linear_coef": _safe_float(beta_raw[1]),
                    "quadratic_linear_p_value": p_values[1],
                    "quadratic_squared_coef": _safe_float(beta_raw[2]),
                    "quadratic_squared_p_value": p_values[2],
                    "r2_quadratic": _safe_float(
                        1.0 - float(residuals @ residuals) / total_sum_squares
                    ),
                })
    return result


def _stratum_name(value: Any) -> str:
    if pd.isna(value) or not np.isfinite(float(value)):
        return "THI unavailable"
    thi = float(value)
    if thi < 68:
        return "<68"
    if thi < 78:
        return "68–77"
    return ">=78"


def _add_deltas(
    association_rows: list[dict[str, Any]],
) -> None:
    old_by_key = {
        (row["metric"], row["lag_days"]): row
        for row in association_rows
        if row["data_group"] == "old_legacy"
    }
    for row in association_rows:
        old = old_by_key.get((row["metric"], row["lag_days"]))
        if old is None or row["data_group"] == "old_legacy":
            row.update({
                "r_diff": None,
                "coef_diff": None,
                "r2_diff": None,
                "quadratic_linear_coef_diff": None,
                "quadratic_squared_coef_diff": None,
                "quadratic_r2_diff": None,
                "correlation_direction_consistent": None,
                "correlation_change": "not_applicable",
            })
            continue
        old_r = old["pearson_r"]
        new_r = row["pearson_r"]
        old_slope = old["linear_slope"]
        new_slope = row["linear_slope"]
        old_r2 = old["r2_linear"]
        new_r2 = row["r2_linear"]
        row["r_diff"] = (
            _safe_float(new_r - old_r)
            if new_r is not None and old_r is not None else None
        )
        row["coef_diff"] = (
            _safe_float(new_slope - old_slope)
            if new_slope is not None and old_slope is not None else None
        )
        row["r2_diff"] = (
            _safe_float(new_r2 - old_r2)
            if new_r2 is not None and old_r2 is not None else None
        )
        old_quad_linear = old["quadratic_linear_coef"]
        new_quad_linear = row["quadratic_linear_coef"]
        old_quad_squared = old["quadratic_squared_coef"]
        new_quad_squared = row["quadratic_squared_coef"]
        old_quad_r2 = old["r2_quadratic"]
        new_quad_r2 = row["r2_quadratic"]
        row["quadratic_linear_coef_diff"] = (
            _safe_float(new_quad_linear - old_quad_linear)
            if new_quad_linear is not None and old_quad_linear is not None else None
        )
        row["quadratic_squared_coef_diff"] = (
            _safe_float(new_quad_squared - old_quad_squared)
            if new_quad_squared is not None and old_quad_squared is not None else None
        )
        row["quadratic_r2_diff"] = (
            _safe_float(new_quad_r2 - old_quad_r2)
            if new_quad_r2 is not None and old_quad_r2 is not None else None
        )
        row["correlation_direction_consistent"] = (
            bool(np.sign(new_r) == np.sign(old_r))
            if new_r is not None and old_r is not None else None
        )
        if new_r is None or old_r is None:
            change = "undefined"
        elif abs(new_r) > abs(old_r):
            change = "stronger"
        elif abs(new_r) < abs(old_r):
            change = "weaker"
        else:
            change = "unchanged"
        row["correlation_change"] = change


def analyze_thi_model_comparison(
    predictions: pd.DataFrame,
    barn_heat: pd.DataFrame,
    cwa_heat: pd.DataFrame | None = None,
    indicator_inventory: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compare Step 3 residuals against lagged barn and reference-station THI."""
    frame = _prepare_predictions(predictions)
    if "cwa_thi_mean" in barn_heat.columns:
        heat = barn_heat.copy()
        heat["date"] = pd.to_datetime(
            heat["date"], errors="coerce"
        ).dt.normalize()
        heat = heat.dropna(subset=["date"]).drop_duplicates(
            "date", keep="last"
        )
    else:
        heat = _normalize_heat_frame(barn_heat)
        if cwa_heat is None:
            for column in BASE_INDICATORS:
                heat[f"cwa_{column}"] = np.nan
        else:
            cwa = _normalize_heat_frame(cwa_heat, prefix="cwa_")
            heat = heat.merge(cwa, on="date", how="outer")
    if "int_mod_pct" in barn_heat and "cwa_thi_mean" not in barn_heat:
        barn_band = barn_heat[["date", "int_mod_pct"]].copy()
        barn_band["date"] = pd.to_datetime(
            barn_band["date"], errors="coerce"
        ).dt.normalize()
        barn_band["int_mod_pct"] = pd.to_numeric(
            barn_band["int_mod_pct"], errors="coerce"
        )
        heat = heat.merge(
            barn_band.drop_duplicates("date", keep="last"),
            on="date",
            how="left",
        )
    if (
        cwa_heat is not None
        and "ext_mod_pct" in cwa_heat
        and "cwa_thi_mean" not in barn_heat
    ):
        cwa_band = cwa_heat[["date", "ext_mod_pct"]].copy()
        cwa_band["date"] = pd.to_datetime(
            cwa_band["date"], errors="coerce"
        ).dt.normalize()
        cwa_band["ext_mod_pct"] = pd.to_numeric(
            cwa_band["ext_mod_pct"], errors="coerce"
        )
        cwa = cwa.merge(
            cwa_band.drop_duplicates("date", keep="last"),
            on="date",
            how="left",
        )
    heat = heat.sort_values("date").reset_index(drop=True)
    if "int_thi_mean" not in heat:
        heat["int_thi_mean"] = heat["thi_mean"]
    if "int_stress_pct" not in heat:
        heat["int_stress_pct"] = heat["thi72_pct"]
    if "night_mod_pct" not in heat:
        heat["night_mod_pct"] = heat["night_thi78_pct"]
    if "night_thi_below68_max_consecutive_hours" not in heat:
        heat["night_thi_below68_max_consecutive_hours"] = (
            heat["night_thi_below68_longest_hours"]
        )
    if "ext_thi_mean" not in heat:
        heat["ext_thi_mean"] = heat["cwa_thi_mean"]
    if "ext_stress_pct" not in heat:
        heat["ext_stress_pct"] = heat["cwa_thi72_pct"]
    for metric in ANALYSIS_INDICATORS:
        if metric not in heat:
            heat[metric] = np.nan
        heat[metric] = pd.to_numeric(heat[metric], errors="coerce")

    groups, group_counts = _prepare_groups(frame)
    association_rows: list[dict[str, Any]] = []
    stratum_rows: list[dict[str, Any]] = []
    lagged_features: dict[tuple[str, int], pd.DataFrame] = {}
    for metric in ANALYSIS_INDICATORS:
        source_mean = (
            "cwa_thi_mean"
            if metric.startswith(("cwa_", "ext_"))
            else "thi_mean"
        )
        for lag in LAGS:
            columns = list(dict.fromkeys(["date", metric, source_mean]))
            selected = heat[columns].copy()
            if metric == source_mean:
                selected["strata_thi"] = selected[metric]
                selected = selected.rename(columns={metric: "x"})
            else:
                selected = selected.rename(columns={
                    metric: "x",
                    source_mean: "strata_thi",
                })
            selected["date"] = selected["date"] + pd.Timedelta(days=lag)
            lagged_features[(metric, lag)] = selected

    for data_group, (group_frame, residual_column) in groups.items():
        residual_data = group_frame[[
            "date", "cow_id", "fit_status", residual_column,
        ]].rename(columns={residual_column: "y"})
        for metric in ANALYSIS_INDICATORS:
            for lag in LAGS:
                features = lagged_features[(metric, lag)]
                paired = residual_data.merge(
                    features, on="date", how="inner", validate="many_to_one"
                )
                values = pd.to_numeric(paired["x"], errors="coerce")
                outcomes = pd.to_numeric(paired["y"], errors="coerce")
                valid = (
                    np.isfinite(values.to_numpy(dtype=float))
                    & np.isfinite(outcomes.to_numpy(dtype=float))
                )
                paired = paired.loc[valid].copy()
                stats = _regression_statistics(paired)
                association_rows.append({
                    "metric": metric,
                    "lag_days": lag,
                    "lag_label": f"Lag {lag}",
                    "data_group": data_group,
                    **stats,
                    "linear_p_value_method": "date-cluster robust t test",
                    "pearson_p_value_method": "two-sided Student t approximation",
                })
                paired["thi_stratum"] = paired["strata_thi"].map(
                    _stratum_name
                )
                for stratum in THI_STRATA:
                    stratum_values = paired.loc[
                        paired["thi_stratum"].eq(stratum), "y"
                    ].dropna()
                    q1 = (
                        _safe_float(stratum_values.quantile(0.25))
                        if len(stratum_values) else None
                    )
                    q3 = (
                        _safe_float(stratum_values.quantile(0.75))
                        if len(stratum_values) else None
                    )
                    stratum_rows.append({
                        "metric": metric,
                        "lag_days": lag,
                        "lag_label": f"Lag {lag}",
                        "data_group": data_group,
                        "stratification_metric": (
                            "cwa_thi_mean" if metric.startswith(("cwa_", "ext_"))
                            else "thi_mean"
                        ),
                        "thi_stratum": stratum,
                        "n": int(len(stratum_values)),
                        "mean_residual": (
                            _safe_float(stratum_values.mean())
                            if len(stratum_values) else None
                        ),
                        "q1_residual": q1,
                        "median_residual": (
                            _safe_float(stratum_values.median())
                            if len(stratum_values) else None
                        ),
                        "q3_residual": q3,
                        "iqr_residual": (
                            _safe_float(q3 - q1)
                            if q1 is not None and q3 is not None else None
                        ),
                    })
    _add_deltas(association_rows)

    association_frame = pd.DataFrame(association_rows)
    core_lag = _make_core_lag_comparison(association_frame)
    sensitivity = _make_sensitivity_comparison(association_frame)
    exclusion_impact = _make_exclusion_impact(association_frame)
    best = _best_associations(association_frame)
    return {
        "available": bool(frame["date"].notna().any()),
        "analysis_period": {
            "start": (
                frame["date"].min().strftime("%Y-%m-%d")
                if frame["date"].notna().any() else None
            ),
            "end": (
                frame["date"].max().strftime("%Y-%m-%d")
                if frame["date"].notna().any() else None
            ),
        },
        "lags": list(LAGS),
        "thi_strata": list(THI_STRATA),
        "group_counts": group_counts,
        "indicator_inventory": (
            indicator_inventory if indicator_inventory is not None
            else _indicator_inventory()
        ),
        "indicator_columns": list(ANALYSIS_INDICATORS),
        "statistic_definitions": {
            "r_diff": "Pearson r in each group minus old_legacy Pearson r",
            "coef_diff": "linear_slope in each group minus old_legacy linear_slope",
            "r2_diff": "linear R² in each group minus old_legacy linear R²",
            "quadratic_deltas": (
                "quadratic linear/squared coefficients and quadratic R² "
                "are also compared to old_legacy"
            ),
        },
        "association_comparison": association_rows,
        "all_vs_core_lag_comparison": core_lag,
        "ok_vs_ok_warn_sensitivity": sensitivity,
        "residual_by_stratum": stratum_rows,
        "exclusion_impact": exclusion_impact,
        "best_associations": best,
        "interpretation_note": EXPLORATORY_NOTE,
    }


def _make_core_lag_comparison(frame: pd.DataFrame) -> list[dict[str, Any]]:
    all_rows = frame[frame["data_group"] == "new_clean_all"].set_index(
        ["metric", "lag_days"]
    )
    core_rows = frame[frame["data_group"] == "new_clean_core"].set_index(
        ["metric", "lag_days"]
    )
    results = []
    for metric, lag in all_rows.index.intersection(core_rows.index):
        all_row = all_rows.loc[(metric, lag)]
        core_row = core_rows.loc[(metric, lag)]
        results.append({
            "metric": metric,
            "lag_days": int(lag),
            "lag_label": f"Lag {lag}",
            "n_all": int(all_row["n"]),
            "n_core": int(core_row["n"]),
            "pearson_r_all": _nullable_float(all_row["pearson_r"]),
            "pearson_r_core": _nullable_float(core_row["pearson_r"]),
            "r_diff_core_minus_all": (
                _safe_float(core_row["pearson_r"] - all_row["pearson_r"])
                if pd.notna(core_row["pearson_r"])
                and pd.notna(all_row["pearson_r"]) else None
            ),
            "linear_slope_all": _nullable_float(all_row["linear_slope"]),
            "linear_slope_core": _nullable_float(core_row["linear_slope"]),
            "coef_diff_core_minus_all": (
                _safe_float(core_row["linear_slope"] - all_row["linear_slope"])
                if pd.notna(core_row["linear_slope"])
                and pd.notna(all_row["linear_slope"]) else None
            ),
            "r2_linear_all": _nullable_float(all_row["r2_linear"]),
            "r2_linear_core": _nullable_float(core_row["r2_linear"]),
            "r2_diff_core_minus_all": (
                _safe_float(core_row["r2_linear"] - all_row["r2_linear"])
                if pd.notna(core_row["r2_linear"])
                and pd.notna(all_row["r2_linear"]) else None
            ),
            "quadratic_linear_coef_all": _nullable_float(
                all_row["quadratic_linear_coef"]
            ),
            "quadratic_linear_coef_core": _nullable_float(
                core_row["quadratic_linear_coef"]
            ),
            "quadratic_linear_coef_diff_core_minus_all": (
                _safe_float(
                    core_row["quadratic_linear_coef"]
                    - all_row["quadratic_linear_coef"]
                )
                if pd.notna(core_row["quadratic_linear_coef"])
                and pd.notna(all_row["quadratic_linear_coef"]) else None
            ),
            "quadratic_squared_coef_all": _nullable_float(
                all_row["quadratic_squared_coef"]
            ),
            "quadratic_squared_coef_core": _nullable_float(
                core_row["quadratic_squared_coef"]
            ),
            "quadratic_squared_coef_diff_core_minus_all": (
                _safe_float(
                    core_row["quadratic_squared_coef"]
                    - all_row["quadratic_squared_coef"]
                )
                if pd.notna(core_row["quadratic_squared_coef"])
                and pd.notna(all_row["quadratic_squared_coef"]) else None
            ),
            "r2_quadratic_all": _nullable_float(all_row["r2_quadratic"]),
            "r2_quadratic_core": _nullable_float(core_row["r2_quadratic"]),
            "r2_quadratic_diff_core_minus_all": (
                _safe_float(
                    core_row["r2_quadratic"] - all_row["r2_quadratic"]
                )
                if pd.notna(core_row["r2_quadratic"])
                and pd.notna(all_row["r2_quadratic"]) else None
            ),
        })
    return results


def _make_sensitivity_comparison(frame: pd.DataFrame) -> list[dict[str, Any]]:
    comparisons = (
        ("all", "new_clean_all", "new_ok_only_all"),
        ("core", "new_clean_core", "new_ok_only_core"),
    )
    indexed = {
        group: frame[frame["data_group"] == group].set_index(
            ["metric", "lag_days"]
        )
        for pair in comparisons for group in pair[1:]
    }
    results = []
    for cohort, broad_group, strict_group in comparisons:
        broad = indexed[broad_group]
        strict = indexed[strict_group]
        for metric, lag in broad.index.intersection(strict.index):
            broad_row = broad.loc[(metric, lag)]
            strict_row = strict.loc[(metric, lag)]
            results.append({
                "metric": metric,
                "lag_days": int(lag),
                "lag_label": f"Lag {lag}",
                "cohort": cohort,
                "ok_warn_n": int(broad_row["n"]),
                "ok_only_n": int(strict_row["n"]),
                "pearson_r_ok_warn": _nullable_float(broad_row["pearson_r"]),
                "pearson_r_ok_only": _nullable_float(strict_row["pearson_r"]),
                "r_diff_ok_only_minus_ok_warn": (
                    _safe_float(
                        strict_row["pearson_r"] - broad_row["pearson_r"]
                    )
                    if pd.notna(strict_row["pearson_r"])
                    and pd.notna(broad_row["pearson_r"]) else None
                ),
                "linear_slope_ok_warn": _nullable_float(broad_row["linear_slope"]),
                "linear_slope_ok_only": _nullable_float(strict_row["linear_slope"]),
                "coef_diff_ok_only_minus_ok_warn": (
                    _safe_float(
                        strict_row["linear_slope"] - broad_row["linear_slope"]
                    )
                    if pd.notna(strict_row["linear_slope"])
                    and pd.notna(broad_row["linear_slope"]) else None
                ),
                "r2_linear_ok_warn": _nullable_float(broad_row["r2_linear"]),
                "r2_linear_ok_only": _nullable_float(strict_row["r2_linear"]),
                "r2_diff_ok_only_minus_ok_warn": (
                    _safe_float(
                        strict_row["r2_linear"] - broad_row["r2_linear"]
                    )
                    if pd.notna(strict_row["r2_linear"])
                    and pd.notna(broad_row["r2_linear"]) else None
                ),
                "quadratic_linear_coef_ok_warn": _nullable_float(
                    broad_row["quadratic_linear_coef"]
                ),
                "quadratic_linear_coef_ok_only": _nullable_float(
                    strict_row["quadratic_linear_coef"]
                ),
                "quadratic_linear_coef_diff_ok_only_minus_ok_warn": (
                    _safe_float(
                        strict_row["quadratic_linear_coef"]
                        - broad_row["quadratic_linear_coef"]
                    )
                    if pd.notna(strict_row["quadratic_linear_coef"])
                    and pd.notna(broad_row["quadratic_linear_coef"]) else None
                ),
                "quadratic_squared_coef_ok_warn": _nullable_float(
                    broad_row["quadratic_squared_coef"]
                ),
                "quadratic_squared_coef_ok_only": _nullable_float(
                    strict_row["quadratic_squared_coef"]
                ),
                "quadratic_squared_coef_diff_ok_only_minus_ok_warn": (
                    _safe_float(
                        strict_row["quadratic_squared_coef"]
                        - broad_row["quadratic_squared_coef"]
                    )
                    if pd.notna(strict_row["quadratic_squared_coef"])
                    and pd.notna(broad_row["quadratic_squared_coef"]) else None
                ),
                "r2_quadratic_ok_warn": _nullable_float(
                    broad_row["r2_quadratic"]
                ),
                "r2_quadratic_ok_only": _nullable_float(
                    strict_row["r2_quadratic"]
                ),
                "r2_quadratic_diff_ok_only_minus_ok_warn": (
                    _safe_float(
                        strict_row["r2_quadratic"]
                        - broad_row["r2_quadratic"]
                    )
                    if pd.notna(strict_row["r2_quadratic"])
                    and pd.notna(broad_row["r2_quadratic"]) else None
                ),
                "direction_consistent": (
                    bool(np.sign(strict_row["pearson_r"])
                         == np.sign(broad_row["pearson_r"]))
                    if pd.notna(strict_row["pearson_r"])
                    and pd.notna(broad_row["pearson_r"]) else None
                ),
                "magnitude_change": (
                    "stronger"
                    if pd.notna(strict_row["pearson_r"])
                    and pd.notna(broad_row["pearson_r"])
                    and abs(strict_row["pearson_r"]) > abs(broad_row["pearson_r"])
                    else "weaker"
                    if pd.notna(strict_row["pearson_r"])
                    and pd.notna(broad_row["pearson_r"])
                    and abs(strict_row["pearson_r"]) < abs(broad_row["pearson_r"])
                    else "unchanged"
                    if pd.notna(strict_row["pearson_r"])
                    and pd.notna(broad_row["pearson_r"])
                    else "undefined"
                ),
            })
    return results


def _make_exclusion_impact(frame: pd.DataFrame) -> list[dict[str, Any]]:
    old = frame[frame["data_group"] == "old_legacy"].set_index(
        ["metric", "lag_days"]
    )
    removed = frame[
        frame["data_group"] == "legacy_excluding_11232_and_outliers"
    ].set_index(["metric", "lag_days"])
    results = []
    for metric, lag in old.index.intersection(removed.index):
        before = old.loc[(metric, lag)]
        after = removed.loc[(metric, lag)]
        results.append({
            "metric": metric,
            "lag_days": int(lag),
            "lag_label": f"Lag {lag}",
            "n_before": int(before["n"]),
            "n_after": int(after["n"]),
            "pearson_r_before": _nullable_float(before["pearson_r"]),
            "pearson_r_after": _nullable_float(after["pearson_r"]),
            "r_diff_after_minus_before": (
                _safe_float(after["pearson_r"] - before["pearson_r"])
                if pd.notna(after["pearson_r"])
                and pd.notna(before["pearson_r"]) else None
            ),
            "linear_slope_before": _nullable_float(before["linear_slope"]),
            "linear_slope_after": _nullable_float(after["linear_slope"]),
            "coef_diff_after_minus_before": (
                _safe_float(
                    after["linear_slope"] - before["linear_slope"]
                )
                if pd.notna(after["linear_slope"])
                and pd.notna(before["linear_slope"]) else None
            ),
        })
    return results


def _best_associations(frame: pd.DataFrame) -> list[dict[str, Any]]:
    groups = (
        "old_legacy",
        "new_clean_all",
        "new_clean_core",
    )
    best = []
    for data_group in groups:
        candidates = frame[
            (frame["data_group"] == data_group)
            & (frame["n"] >= 30)
            & frame["pearson_r"].notna()
        ].copy()
        if candidates.empty:
            best.append({
                "data_group": data_group,
                "metric": None,
                "lag_days": None,
                "pearson_r": None,
                "n": 0,
            })
            continue
        row = candidates.sort_values(
            ["pearson_r", "metric", "lag_days"],
            key=lambda values: values.abs() if values.name == "pearson_r" else values,
            ascending=[False, True, True],
        ).iloc[0]
        best.append({
            "data_group": data_group,
            "metric": row["metric"],
            "lag_days": int(row["lag_days"]),
            "pearson_r": _safe_float(row["pearson_r"]),
            "linear_slope": _nullable_float(row["linear_slope"]),
            "r2_linear": _nullable_float(row["r2_linear"]),
            "n": int(row["n"]),
        })
    return best


def _json_safe_records(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    safe_rows = []
    for row in rows:
        safe_row = {}
        for key, value in row.items():
            if value is None or pd.isna(value):
                safe_row[key] = None
            elif isinstance(value, np.generic):
                safe_row[key] = value.item()
            else:
                safe_row[key] = value
        safe_rows.append(safe_row)
    return safe_rows


def _summary_markdown(result: dict[str, Any]) -> str:
    best_rows = result["best_associations"]
    best_table = "\n".join(
        "| {data_group} | {metric} | Lag {lag} | {r} | {n} |".format(
            data_group=row["data_group"],
            metric=row["metric"] or "—",
            lag=row["lag_days"] if row["lag_days"] is not None else "—",
            r=row["pearson_r"] if row["pearson_r"] is not None else "—",
            n=row["n"],
        )
        for row in best_rows
    )
    impact = result["exclusion_impact"]
    max_r = max(
        (row for row in impact if row["r_diff_after_minus_before"] is not None),
        key=lambda row: abs(row["r_diff_after_minus_before"]),
        default=None,
    )
    max_slope = max(
        (row for row in impact if row["coef_diff_after_minus_before"] is not None),
        key=lambda row: abs(row["coef_diff_after_minus_before"]),
        default=None,
    )
    return (
        "# Step 4 THI × 乳量殘差探索性對照\n\n"
        f"> {EXPLORATORY_NOTE}\n\n"
        "## 母體與排除\n\n"
        f"- Step 3 輸入列：{result['group_counts']['input_rows']}；"
        f"核心牛 {result['group_counts']['core_cows']} 頭、"
        f"核心列 {result['group_counts']['core_rows']}。\n"
        f"- Step 1 outlier 列：{result['group_counts']['outlier_rows']}；"
        f"fit_status=FAIL 列：{result['group_counts']['fail_rows']}；"
        f"NA_NO_COMFORT 列：{result['group_counts']['na_no_comfort_rows']}。\n"
        f"- 新模型主要分析只納入 OK/WARN；"
        f"排除 NA_NO_COMFORT {result['group_counts']['clean_fit_rows_excluded_for_na_no_comfort']} 列，"
        "避免沒有舒適期基準的 segment 影響回歸。\n\n"
        f"- 牛號 11232：{result['group_counts']['cow_11232_rows']} 列，"
        f"legacy 殘差有效 {result['group_counts']['cow_11232_legacy_residual_rows']} 列；"
        f"outlier {result['group_counts']['cow_11232_outlier_rows']} 列，"
        f"FAIL {result['group_counts']['cow_11232_fail_rows']} 列。\n\n"
        "## 絕對 Pearson r 最大的指標／Lag\n\n"
        "| 資料組別 | 指標 | Lag | r | n |\n"
        "|---|---|---:|---:|---:|\n"
        f"{best_table}\n\n"
        "## 排除 11232 與 Step 1 異常值的最大變化\n\n"
        f"- 最大 |Δr|：{max_r['metric']} Lag {max_r['lag_days']}，"
        f"Δr={max_r['r_diff_after_minus_before']}。\n"
        f"- 最大 |Δlinear slope|：{max_slope['metric']} Lag {max_slope['lag_days']}，"
        f"Δ係數={max_slope['coef_diff_after_minus_before']}。\n"
        if max_r is not None and max_slope is not None else
        "## 排除 11232 與 Step 1 異常值的最大變化\n\n"
        "- 有效配對不足，無法估計最大變化。\n"
    )


def _write_table(rows: list[dict[str, Any]], stem: str, output_dir: Path) -> None:
    frame = pd.DataFrame(rows)
    frame.to_csv(
        output_dir / f"{stem}.csv",
        index=False,
        encoding="utf-8-sig",
        na_rep="",
    )
    records = _json_safe_records(rows)
    (output_dir / f"{stem}.json").write_text(
        json.dumps(records, ensure_ascii=False, indent=2, allow_nan=False),
        encoding="utf-8",
    )


def export_thi_model_comparison(
    result: dict[str, Any], output_dir: Path
) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    tables = {
        "thi_old_new_comparison": "association_comparison",
        "thi_all_vs_core_lag_comparison": "all_vs_core_lag_comparison",
        "thi_ok_vs_ok_warn_sensitivity": "ok_vs_ok_warn_sensitivity",
        "thi_residual_by_stratum": "residual_by_stratum",
        "thi_indicator_inventory": "indicator_inventory",
        "thi_exclusion_impact": "exclusion_impact",
    }
    paths: dict[str, Path] = {}
    for stem, key in tables.items():
        _write_table(result[key], stem, output_dir)
        paths[f"{key}_csv"] = output_dir / f"{stem}.csv"
        paths[f"{key}_json"] = output_dir / f"{stem}.json"
    summary_path = output_dir / "thi_step4_summary.md"
    summary_path.write_text(_summary_markdown(result), encoding="utf-8")
    paths["summary_markdown"] = summary_path
    return paths


def print_thi_model_comparison(result: dict[str, Any]) -> None:
    print("=== Step 4 既有 THI 指標盤點 ===")
    print(", ".join(result["indicator_columns"]))
    not_lagged = [
        row["metric"] for row in result["indicator_inventory"]
        if not row["included_in_lag_analysis"]
    ]
    print(
        "非 Lag 迴歸欄位（分類／月資料／品質計數）："
        + ", ".join(not_lagged)
    )
    print("Lag 0–7 定義：以結果日減去 lag 的日曆日精確配對，不補值。")
    print("=== Old / New 全體 / New 核心最佳關聯（|Pearson r| 最大，n>=30）===")
    for row in result["best_associations"]:
        print(
            f"{row['data_group']}: "
            f"{row['metric'] or 'NA'} Lag {row['lag_days']}, "
            f"r={row['pearson_r']}, n={row['n']}"
        )
    impact = result["exclusion_impact"]
    max_r = max(
        (row for row in impact if row["r_diff_after_minus_before"] is not None),
        key=lambda row: abs(row["r_diff_after_minus_before"]),
        default=None,
    )
    max_coef = max(
        (row for row in impact if row["coef_diff_after_minus_before"] is not None),
        key=lambda row: abs(row["coef_diff_after_minus_before"]),
        default=None,
    )
    print("=== 排除 11232 與 Step 1 異常值前後最大變化 ===")
    if max_r:
        print(
            f"最大 |Δr|：{max_r['metric']} Lag {max_r['lag_days']}，"
            f"r_before={max_r['pearson_r_before']}，"
            f"r_after={max_r['pearson_r_after']}，"
            f"Δr={max_r['r_diff_after_minus_before']}"
        )
    else:
        print("無足夠有效配對計算 Δr")
    if max_coef:
        print(
            f"最大 |Δlinear slope|：{max_coef['metric']} Lag {max_coef['lag_days']}，"
            f"before={max_coef['linear_slope_before']}，"
            f"after={max_coef['linear_slope_after']}，"
            f"Δ={max_coef['coef_diff_after_minus_before']}"
        )
    else:
        print("無足夠有效配對計算線性係數差")
    print("=== 資料筆數與排除 ===")
    for key, value in result["group_counts"].items():
        print(f"{key}: {value}")
    print("=== 差異欄位定義 ===")
    for key, value in result["statistic_definitions"].items():
        print(f"{key}: {value}")
    print(EXPLORATORY_NOTE)


def run_thi_model_comparison() -> dict[str, Any]:
    from backend.main import DATA_DIR, MILK_DIR

    prediction_path = MILK_DIR / "milk_model_predictions.csv"
    if not prediction_path.is_file():
        raise FileNotFoundError(
            f"找不到 Step 3 模型報表：{prediction_path}；"
            "請先執行 python -m backend.milk_model_audit。"
        )
    predictions = pd.read_csv(
        prediction_path,
        encoding="utf-8-sig",
        dtype={"cow_id": "string"},
    )
    barn = load_barn_observations(DATA_DIR)
    station = load_station_observations(DATA_DIR)
    indicator_frame, inventory = build_thi_indicator_frame(barn, station)
    result = analyze_thi_model_comparison(
        predictions,
        indicator_frame,
        indicator_inventory=inventory,
    )
    paths = export_thi_model_comparison(result, MILK_DIR)
    print_thi_model_comparison(result)
    print("Step 4 報表輸出：")
    for key, path in paths.items():
        print(f"  {key}: {path}")
    return result


if __name__ == "__main__":
    run_thi_model_comparison()
