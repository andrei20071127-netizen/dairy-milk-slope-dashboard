from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from backend.yield_residuals import (
    THI_COMFORT_MAX,
    _design_matrix,
    _fit_random_intercept_lmm,
    align_dhi_to_milk,
)


MIN_QUADRATIC_SAMPLES = 30
MIN_QUADRATIC_COWS = 3
MIN_WOOD_SAMPLES = 10
MIN_WOOD_EARLY_SAMPLES = 2
MIN_WOOD_DISTINCT_DIMS = 4
WOOD_PEAK_DAY_RANGE = (30.0, 100.0)
MAD_ZERO_RED_THRESHOLD = 0.5
MAD_ZERO_WARN_THRESHOLD = 0.2
RESIDUAL_SLOPE_SIGNIFICANCE_Z = 1.96
CORE_RECORD_DAYS = 250
AMPM_CHECK_ENABLED = False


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


def _safe_float(value: Any, digits: int = 6) -> float | None:
    if value is None or pd.isna(value):
        return None
    number = float(value)
    return round(number, digits) if np.isfinite(number) else None


def _model_group_id(cow_id: Any, parity: Any, segment_id: Any) -> str:
    return json.dumps(
        [str(cow_id), str(int(parity)), str(segment_id)],
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _prepare_model_frame(
    panel: pd.DataFrame,
    dhi: pd.DataFrame,
    daily_heat: pd.DataFrame,
) -> pd.DataFrame:
    aligned = align_dhi_to_milk(panel, dhi)
    aligned["date"] = pd.to_datetime(
        aligned["date"], errors="coerce"
    ).dt.normalize()
    aligned["daily_milk"] = pd.to_numeric(
        aligned["daily_milk"], errors="coerce"
    )
    heat = daily_heat.copy()
    if not heat.empty:
        heat["date"] = pd.to_datetime(
            heat["date"], errors="coerce"
        ).dt.normalize()
        heat = heat.drop_duplicates("date", keep="last")
    if "thi_mean" in aligned:
        aligned = aligned.drop(columns="thi_mean")
    aligned = aligned.merge(
        heat[["date", "thi_mean"]]
        if "thi_mean" in heat else pd.DataFrame(columns=["date", "thi_mean"]),
        on="date",
        how="left",
    )
    aligned["thi_mean"] = pd.to_numeric(aligned["thi_mean"], errors="coerce")
    aligned["is_outlier_modeling"] = _as_boolean(
        aligned.get(
            "is_outlier_modeling",
            pd.Series(False, index=aligned.index),
        )
    )
    for column in ("cow_mad_is_zero", "delta_mad_is_zero"):
        aligned[column] = _as_boolean(
            aligned.get(column, pd.Series(False, index=aligned.index))
        )
    aligned["needs_record_audit"] = _as_boolean(
        aligned.get("needs_record_audit", aligned["is_outlier_modeling"])
    )

    if "segment_id" not in aligned:
        aligned["segment_id"] = "unsegmented"
    else:
        aligned["segment_id"] = (
            aligned["segment_id"].astype("string").fillna("unsegmented")
        )

    aligned["model_group_id"] = [
        _model_group_id(cow_id, parity, segment_id)
        if pd.notna(cow_id) and pd.notna(parity) else None
        for cow_id, parity, segment_id in zip(
            aligned["cow_id"], aligned["parity"], aligned["segment_id"]
        )
    ]
    return aligned


def _eligible_rows(frame: pd.DataFrame) -> pd.Series:
    milk = frame["daily_milk"].to_numpy(dtype=float)
    dim = pd.to_numeric(frame["dim"], errors="coerce").to_numpy(dtype=float)
    thi = frame["thi_mean"].to_numpy(dtype=float)
    return pd.Series(
        frame["cow_id"].notna().to_numpy()
        & frame["parity"].notna().to_numpy()
        & frame["model_group_id"].notna().to_numpy()
        & np.isfinite(milk)
        & np.isfinite(dim)
        & (dim >= 0)
        & np.isfinite(thi),
        index=frame.index,
    )


def _fit_quadratic_lmm(training: pd.DataFrame) -> dict[str, Any] | None:
    if (
        len(training) < MIN_QUADRATIC_SAMPLES
        or training["cow_id"].nunique() < MIN_QUADRATIC_COWS
    ):
        return None
    return _fit_random_intercept_lmm(
        training,
        group_column="model_group_id",
        include_parity_effects=False,
    )


def _predict_quadratic(
    model: dict[str, Any] | None, frame: pd.DataFrame
) -> pd.Series:
    prediction = pd.Series(np.nan, index=frame.index, dtype=float)
    valid = frame["dim"].notna() & frame["model_group_id"].notna()
    if model is None or not valid.any():
        return prediction
    design = _design_matrix(
        frame.loc[valid],
        model["dim_center"],
        model["parity_levels"],
    )
    fixed = design @ model["beta"]
    random = frame.loc[valid, "model_group_id"].map(model["random_effects"])
    values = fixed + random.fillna(0.0).to_numpy(dtype=float)
    finite = np.isfinite(values)
    prediction.loc[frame.index[valid][finite]] = values[finite]
    return prediction


def _fit_wood_curve(
    training: pd.DataFrame,
    *,
    require_early_ramp: bool,
    minimum_samples: int = MIN_WOOD_SAMPLES,
) -> dict[str, Any]:
    usable = training[
        np.isfinite(training["dim"])
        & np.isfinite(training["daily_milk"])
        & (training["dim"] >= 0)
        & (training["daily_milk"] > 0)
    ]
    if len(usable) < minimum_samples:
        return {"status": "insufficient_samples"}
    if (
        require_early_ramp
        and (usable["dim"] < 30).sum() < MIN_WOOD_EARLY_SAMPLES
    ):
        return {"status": "missing_early_ramp"}
    positive_dim = usable[usable["dim"] > 0]
    if positive_dim["dim"].nunique() < MIN_WOOD_DISTINCT_DIMS:
        return {"status": "insufficient_dim_range"}

    design = np.column_stack([
        np.ones(len(positive_dim)),
        np.log(positive_dim["dim"].to_numpy(dtype=float)),
        -positive_dim["dim"].to_numpy(dtype=float),
    ])
    observed = np.log(positive_dim["daily_milk"].to_numpy(dtype=float))
    if np.linalg.matrix_rank(design) < 3:
        return {"status": "nonconverged"}
    coefficients, _, rank, _ = np.linalg.lstsq(design, observed, rcond=None)
    if rank < 3 or not np.isfinite(coefficients).all():
        return {"status": "nonconverged"}

    log_a, b, c = coefficients
    with np.errstate(over="ignore", invalid="ignore"):
        a = float(np.exp(log_a))
    if not np.isfinite(a) or a <= 0 or b <= 0 or c <= 0:
        return {
            "status": "parameter_out_of_bounds",
            "a": a,
            "b": float(b),
            "c": float(c),
            "t_peak": float(b / c) if c != 0 else None,
        }
    t_peak = float(b / c)
    if not WOOD_PEAK_DAY_RANGE[0] <= t_peak <= WOOD_PEAK_DAY_RANGE[1]:
        return {
            "status": "parameter_out_of_bounds",
            "a": a,
            "b": float(b),
            "c": float(c),
            "t_peak": t_peak,
        }
    return {
        "status": "ok",
        "a": a,
        "b": float(b),
        "c": float(c),
        "t_peak": t_peak,
    }


def _wood_prediction(curve: dict[str, Any], dim: pd.Series) -> pd.Series:
    prediction = pd.Series(np.nan, index=dim.index, dtype=float)
    valid_dim = pd.to_numeric(dim, errors="coerce")
    if curve.get("type") == "polynomial":
        scaled = (valid_dim - curve["dim_center"]) / 100.0
        result = np.polyval(curve["coefficients"], scaled.to_numpy(dtype=float))
        finite = np.isfinite(result)
        prediction.loc[dim.index[finite]] = result[finite]
        return prediction
    if curve.get("status") != "ok":
        return prediction

    positive = valid_dim.gt(0) & valid_dim.notna()
    zero = valid_dim.eq(0)
    if zero.any():
        prediction.loc[zero] = 0.0
    if positive.any():
        values = valid_dim.loc[positive].to_numpy(dtype=float)
        log_values = (
            np.log(curve["a"])
            + curve["b"] * np.log(values)
            - curve["c"] * values
        )
        with np.errstate(over="ignore", under="ignore", invalid="ignore"):
            predicted = np.exp(log_values)
        finite = np.isfinite(predicted)
        prediction.loc[valid_dim.index[positive][finite]] = predicted[finite]
    return prediction


def _fit_herd_curve(training: pd.DataFrame) -> dict[str, Any] | None:
    if training.empty:
        return None
    herd_by_dim = (
        training.groupby("dim", as_index=False)["daily_milk"]
        .mean()
        .sort_values("dim")
    )
    wood = _fit_wood_curve(
        herd_by_dim,
        require_early_ramp=False,
        minimum_samples=MIN_WOOD_SAMPLES,
    )
    if wood["status"] == "ok":
        return {**wood, "type": "wood"}

    x = herd_by_dim["dim"].to_numpy(dtype=float)
    y = herd_by_dim["daily_milk"].to_numpy(dtype=float)
    if not len(x):
        return None
    center = float(np.mean(x))
    scaled = (x - center) / 100.0
    degree = min(2, len(np.unique(x)) - 1)
    coefficients = np.polyfit(scaled, y, degree)
    if not np.isfinite(coefficients).all():
        return None
    return {
        "type": "polynomial",
        "coefficients": coefficients,
        "dim_center": center,
        "status": "parity_mean_polynomial_fallback",
    }


def _fit_wood_scenario(
    training: pd.DataFrame,
    target: pd.DataFrame,
) -> tuple[pd.Series, dict[str, dict[str, Any]]]:
    predictions = pd.Series(np.nan, index=target.index, dtype=float)
    metadata: dict[str, dict[str, Any]] = {}
    if training.empty or target.empty:
        return predictions, metadata

    parity_curves = {
        str(parity): _fit_herd_curve(records)
        for parity, records in training.groupby("parity", sort=False)
    }
    overall_curve = _fit_herd_curve(training)
    for group_id, target_rows in target.groupby("model_group_id", sort=False):
        group_training = training[
            training["model_group_id"] == group_id
        ]
        fit = _fit_wood_curve(
            group_training,
            require_early_ramp=True,
        )
        if fit["status"] == "ok":
            curve = {**fit, "type": "wood"}
            predictions.loc[target_rows.index] = _wood_prediction(
                curve, target_rows["dim"]
            )
            metadata[str(group_id)] = {
                **fit,
                "fallback_used": False,
                "fallback_reason": "",
                "fallback_curve_type": "",
                "parameter_out_of_bounds": False,
            }
            continue

        parity = str(int(target_rows["parity"].iloc[0]))
        fallback_curve = parity_curves.get(parity) or overall_curve
        fallback_reason = fit["status"]
        if fallback_curve is None:
            metadata[str(group_id)] = {
                **fit,
                "fallback_used": True,
                "fallback_reason": fallback_reason,
                "fallback_curve_type": "unavailable",
                "parameter_out_of_bounds": (
                    fit["status"] == "parameter_out_of_bounds"
                ),
            }
            continue

        group_baseline = _wood_prediction(
            fallback_curve, group_training["dim"]
        )
        paired = pd.DataFrame({
            "actual": group_training["daily_milk"],
            "expected": group_baseline,
        }).dropna()
        intercept = (
            float((paired["actual"] - paired["expected"]).mean())
            if not paired.empty else 0.0
        )
        predictions.loc[target_rows.index] = (
            _wood_prediction(fallback_curve, target_rows["dim"]) + intercept
        )
        metadata[str(group_id)] = {
            **fit,
            "fallback_used": True,
            "fallback_reason": fallback_reason,
            "fallback_curve_type": fallback_curve["type"],
            "individual_comfort_intercept": intercept,
            "parameter_out_of_bounds": (
                fit["status"] == "parameter_out_of_bounds"
            ),
        }
    return predictions, metadata


def _fit_random_slope_effects(
    training: pd.DataFrame,
    base_prediction: pd.Series,
) -> tuple[dict[str, float], dict[str, float], float]:
    raw_effects: dict[str, float] = {}
    sampling_variances: dict[str, float] = {}
    centers: dict[str, float] = {}
    for group_id, rows in training.groupby("model_group_id", sort=False):
        predictions = base_prediction.reindex(rows.index)
        valid = predictions.notna() & np.isfinite(predictions)
        rows = rows.loc[valid]
        predictions = predictions.loc[valid]
        if len(rows) < 3 or rows["dim"].nunique() < 2:
            continue
        center = float(rows["dim"].mean())
        x = (rows["dim"].to_numpy(dtype=float) - center) / 100.0
        residual = (
            rows["daily_milk"].to_numpy(dtype=float)
            - predictions.to_numpy(dtype=float)
        )
        x_ss = float(x @ x)
        if x_ss <= 0:
            continue
        slope = float(x @ residual / x_ss)
        remaining = residual - slope * x
        residual_variance = float(remaining @ remaining / max(1, len(rows) - 2))
        raw_effects[str(group_id)] = slope
        sampling_variances[str(group_id)] = residual_variance / x_ss
        centers[str(group_id)] = center

    if len(raw_effects) < 2:
        return {}, centers, 0.0
    raw_values = np.asarray(list(raw_effects.values()), dtype=float)
    noise = float(np.mean(list(sampling_variances.values())))
    random_slope_variance = max(float(np.var(raw_values, ddof=1)) - noise, 0.0)
    effects = {
        group_id: slope * random_slope_variance
        / (random_slope_variance + sampling_variances[group_id])
        if random_slope_variance + sampling_variances[group_id] > 0 else 0.0
        for group_id, slope in raw_effects.items()
    }
    return effects, centers, random_slope_variance


def _apply_random_slope(
    base_prediction: pd.Series,
    frame: pd.DataFrame,
    effects: dict[str, float],
    centers: dict[str, float],
) -> pd.Series:
    prediction = base_prediction.copy()
    for group_id, effect in effects.items():
        mask = frame["model_group_id"].eq(group_id) & prediction.notna()
        if mask.any():
            prediction.loc[mask] += (
                effect
                * (frame.loc[mask, "dim"] - centers[group_id])
                / 100.0
            )
    return prediction.where(np.isfinite(prediction))


def _regression_metrics(
    actual: pd.Series, predicted: pd.Series
) -> dict[str, Any]:
    paired = pd.DataFrame({"actual": actual, "predicted": predicted}).dropna()
    paired = paired[
        np.isfinite(paired["actual"]) & np.isfinite(paired["predicted"])
    ]
    if paired.empty:
        return {"n": 0, "rmse": None, "r2": None}
    residual = (
        paired["actual"].to_numpy(dtype=float)
        - paired["predicted"].to_numpy(dtype=float)
    )
    rmse = float(np.sqrt(np.mean(np.square(residual))))
    total = float(np.sum(np.square(
        paired["actual"].to_numpy(dtype=float)
        - paired["actual"].mean()
    )))
    r2 = (
        1.0 - float(residual @ residual) / total
        if total > 0 else None
    )
    return {
        "n": int(len(paired)),
        "rmse": _safe_float(rmse, 4),
        "r2": _safe_float(r2, 6),
    }


def _residual_slope(dim: pd.Series, residual: pd.Series) -> float | None:
    paired = pd.DataFrame({"dim": dim, "residual": residual}).dropna()
    if len(paired) < 2 or paired["dim"].nunique() < 2:
        return None
    slope = np.polyfit(
        paired["dim"].to_numpy(dtype=float),
        paired["residual"].to_numpy(dtype=float),
        1,
    )[0]
    return _safe_float(slope, 6)


def _residual_slope_is_significant(
    dim: pd.Series, residual: pd.Series
) -> bool:
    paired = pd.DataFrame({"dim": dim, "residual": residual}).dropna()
    if len(paired) < 5 or paired["dim"].nunique() < 2:
        return False
    x = paired["dim"].to_numpy(dtype=float)
    y = paired["residual"].to_numpy(dtype=float)
    slope, intercept = np.polyfit(x, y, 1)
    centered_x = x - x.mean()
    residual_error = y - (intercept + slope * x)
    x_ss = float(centered_x @ centered_x)
    if x_ss <= 0:
        return False
    standard_error = float(np.sqrt(
        (residual_error @ residual_error)
        / max(1, len(paired) - 2)
        / x_ss
    ))
    if not np.isfinite(slope) or not np.isfinite(standard_error):
        return False
    if standard_error == 0:
        return bool(slope != 0)
    return abs(float(slope)) / standard_error >= RESIDUAL_SLOPE_SIGNIFICANCE_Z


def classify_fit_status(
    comfort_record_count: int,
    comfort_mean_residual: float | None,
    wood_parameter_out_of_bounds: bool,
    mad_zero_ratio: float,
    comfort_resid_slope_significant: bool,
    comfort_rmse_available: bool,
) -> str:
    if comfort_record_count == 0:
        return "NA_NO_COMFORT"
    if (
        (
            comfort_mean_residual is not None
            and abs(comfort_mean_residual) > 5.0
        )
        or wood_parameter_out_of_bounds
        or mad_zero_ratio >= MAD_ZERO_RED_THRESHOLD
    ):
        return "FAIL"
    if (
        comfort_resid_slope_significant
        or mad_zero_ratio >= MAD_ZERO_WARN_THRESHOLD
        or not comfort_rmse_available
    ):
        return "WARN"
    return "OK"


def _fallback_reason_label(reason: str, fallback_used: bool) -> str:
    if not fallback_used:
        return "none"
    if reason == "missing_early_ramp":
        return "missing_early_dim"
    if reason == "parameter_out_of_bounds":
        return "wood_bounds"
    return "insufficient_samples"


def _list_records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    records = []
    for row in frame.to_dict(orient="records"):
        record = {}
        for key, value in row.items():
            if key == "date":
                record[key] = (
                    pd.Timestamp(value).strftime("%Y-%m-%d")
                    if pd.notna(value) else None
                )
            elif pd.isna(value):
                record[key] = None
            elif isinstance(value, (np.bool_, bool)):
                record[key] = bool(value)
            elif isinstance(value, (np.integer, int)):
                record[key] = int(value)
            elif isinstance(value, (np.floating, float)):
                record[key] = _safe_float(value)
            else:
                record[key] = value
        records.append(record)
    return records


def analyze_milk_models(
    panel: pd.DataFrame,
    dhi: pd.DataFrame,
    daily_heat: pd.DataFrame,
) -> dict[str, Any]:
    """Fit clean comfort-period models and build per-segment health diagnostics."""
    frame = _prepare_model_frame(panel, dhi, daily_heat)
    observed = (
        frame["cow_id"].notna()
        & frame["date"].notna()
        & frame["daily_milk"].notna()
        & np.isfinite(frame["daily_milk"].to_numpy(dtype=float))
    )
    cow_observation_days = (
        frame.loc[observed]
        .groupby("cow_id")["date"]
        .nunique()
    )
    core_by_cow = cow_observation_days.ge(CORE_RECORD_DAYS)
    frame["is_core_250d"] = (
        frame["cow_id"].map(core_by_cow).fillna(False).astype(bool)
    )
    observation_cow_count = int(cow_observation_days.size)
    core_cow_count = int(core_by_cow.sum())
    observation_record_count = int(observed.sum())
    core_record_count = int((observed & frame["is_core_250d"]).sum())
    eligible = _eligible_rows(frame)
    comfort_mask = eligible & frame["thi_mean"].lt(THI_COMFORT_MAX)
    comfort = frame.loc[comfort_mask].copy()
    all_training = comfort.copy()
    clean_training = comfort.loc[~comfort["is_outlier_modeling"]].copy()

    all_quad_model = _fit_quadratic_lmm(all_training)
    clean_quad_model = _fit_quadratic_lmm(clean_training)
    pred_quad_all = _predict_quadratic(all_quad_model, frame)
    pred_quad = _predict_quadratic(clean_quad_model, frame)

    pred_wood_all, wood_meta_all = _fit_wood_scenario(all_training, frame)
    pred_wood, wood_meta = _fit_wood_scenario(clean_training, frame)
    random_slope_effects, random_slope_centers, random_slope_variance = (
        _fit_random_slope_effects(clean_training, pred_wood)
    )
    pred_wood_random_slope = _apply_random_slope(
        pred_wood,
        frame,
        random_slope_effects,
        random_slope_centers,
    )

    pred_quad_all_name = "pred_quad_all_data"
    pred_wood_all_name = "pred_wood_all_data"
    output_frame = frame.copy()
    output_frame["pred_quad"] = pred_quad
    output_frame["residual_quad"] = frame["daily_milk"] - pred_quad
    output_frame["expected_yield"] = pred_quad
    output_frame["yield_residual"] = output_frame["residual_quad"]
    output_frame[pred_quad_all_name] = pred_quad_all
    output_frame["residual_quad_all_data"] = (
        frame["daily_milk"] - pred_quad_all
    )
    output_frame["pred_wood"] = pred_wood
    output_frame["residual_wood"] = frame["daily_milk"] - pred_wood
    output_frame[pred_wood_all_name] = pred_wood_all
    output_frame["residual_wood_all_data"] = (
        frame["daily_milk"] - pred_wood_all
    )
    output_frame["pred_wood_random_slope"] = pred_wood_random_slope
    output_frame["residual_wood_random_slope"] = (
        frame["daily_milk"] - pred_wood_random_slope
    )

    actual_comfort = comfort["daily_milk"]
    clean_comfort = comfort.loc[~comfort["is_outlier_modeling"]]
    final_model_metrics = {
        "quadratic": _regression_metrics(actual_comfort, pred_quad.loc[comfort.index]),
        "wood": _regression_metrics(actual_comfort, pred_wood.loc[comfort.index]),
        "wood_random_slope": _regression_metrics(
            actual_comfort, pred_wood_random_slope.loc[comfort.index]
        ),
    }
    clean_evaluation_metrics = {
        "quadratic": _regression_metrics(
            clean_comfort["daily_milk"],
            pred_quad.loc[clean_comfort.index],
        ),
        "wood": _regression_metrics(
            clean_comfort["daily_milk"],
            pred_wood.loc[clean_comfort.index],
        ),
        "wood_random_slope": _regression_metrics(
            clean_comfort["daily_milk"],
            pred_wood_random_slope.loc[clean_comfort.index],
        ),
    }

    training_comparison: dict[str, Any] = {
        "comfort_rows_all": int(len(all_training)),
        "comfort_rows_excluding_outliers": int(len(clean_training)),
        "outlier_rows_excluded": int(
            all_training["is_outlier_modeling"].sum()
        ),
        "common_evaluation_rows_all_comfort": int(len(comfort)),
        "common_evaluation_rows_clean_comfort": int(len(clean_comfort)),
        "quadratic": {},
        "wood": {},
    }
    scenario_predictions = {
        "quadratic": {
            "trained_all_data": pred_quad_all,
            "trained_excluding_outliers": pred_quad,
        },
        "wood": {
            "trained_all_data": pred_wood_all,
            "trained_excluding_outliers": pred_wood,
        },
    }
    for family, scenarios in scenario_predictions.items():
        for scenario, predictions in scenarios.items():
            training_comparison[family][scenario] = {
                "evaluated_on_all_comfort": _regression_metrics(
                    actual_comfort, predictions.loc[comfort.index]
                ),
                "evaluated_on_clean_comfort": _regression_metrics(
                    clean_comfort["daily_milk"],
                    predictions.loc[clean_comfort.index],
                ),
            }

    all_groups = frame.loc[eligible].groupby("model_group_id", sort=False)
    health_rows = []
    for group_id, group in all_groups:
        comfort_group = comfort.loc[
            comfort["model_group_id"] == group_id
        ]
        quad_residual = (
            comfort_group["daily_milk"]
            - pred_quad.loc[comfort_group.index]
        )
        paired_difference = pd.DataFrame({
            "quad": pred_quad.loc[comfort_group.index],
            "wood": pred_wood.loc[comfort_group.index],
        }).dropna()
        model_diff_rmse = (
            float(np.sqrt(np.mean(np.square(
                paired_difference["quad"] - paired_difference["wood"]
            ))))
            if not paired_difference.empty else None
        )
        mad_zero = (
            group["cow_mad_is_zero"] | group["delta_mad_is_zero"]
        )
        mad_zero_ratio = float(mad_zero.mean()) if len(group) else 0.0
        meta = wood_meta.get(str(group_id), {
            **wood_meta_all.get(str(group_id), {}),
            "fallback_used": True,
            "fallback_reason": "no_clean_training_rows",
            "parameter_out_of_bounds": False,
        })
        mean_residual = (
            float(quad_residual.mean()) if quad_residual.notna().any() else None
        )
        comfort_metrics = _regression_metrics(
            comfort_group["daily_milk"],
            pred_quad.loc[comfort_group.index],
        )
        slope_significant = _residual_slope_is_significant(
            comfort_group["dim"], quad_residual
        )
        fallback_used = bool(meta.get("fallback_used", True))
        fallback_reason = _fallback_reason_label(
            str(meta.get("fallback_reason", "")),
            fallback_used,
        )
        fit_status = classify_fit_status(
            len(comfort_group),
            mean_residual,
            bool(meta.get("parameter_out_of_bounds", False)),
            mad_zero_ratio,
            slope_significant,
            comfort_metrics["rmse"] is not None,
        )
        row = group.iloc[0]
        fit_method = (
            "fallback_parity"
            if fallback_used
            else (
                "wood_re_slope"
                if str(group_id) in random_slope_effects
                else "quad_reml"
            )
        )
        health_rows.append({
            "cow_id": str(row["cow_id"]),
            "parity": int(row["parity"]),
            "segment_id": str(row["segment_id"]),
            "model_group_id": str(group_id),
            "is_core_250d": bool(row["is_core_250d"]),
            "record_count": int(len(group)),
            "comfort_record_count": int(len(comfort_group)),
            "comfort_rmse": comfort_metrics["rmse"],
            "comfort_r2": comfort_metrics["r2"],
            "comfort_mean_residual": _safe_float(mean_residual, 4),
            "comfort_resid_slope": _residual_slope(
                comfort_group["dim"], quad_residual
            ),
            "comfort_resid_slope_significant": slope_significant,
            "model_diff_rmse": _safe_float(model_diff_rmse, 4),
            "mad_zero_ratio": _safe_float(mad_zero_ratio, 4),
            "fit_status": fit_status,
            "fit_method": fit_method,
            "fallback_used": fallback_used,
            "fallback_reason": fallback_reason,
            "wood_status": str(meta.get("status", "unavailable")),
            "wood_a": _safe_float(meta.get("a")),
            "wood_b": _safe_float(meta.get("b")),
            "wood_c": _safe_float(meta.get("c")),
            "wood_t_peak": _safe_float(meta.get("t_peak"), 3),
            "wood_parameter_out_of_bounds": bool(
                meta.get("parameter_out_of_bounds", False)
            ),
            "fallback_curve_type": str(
                meta.get("fallback_curve_type", "")
            ),
        })

    health = pd.DataFrame(health_rows)
    health_records = _list_records(health)
    ranking_rmse = sorted(
        (row for row in health_records if row["comfort_rmse"] is not None),
        key=lambda row: (-row["comfort_rmse"], row["cow_id"], row["segment_id"]),
    )[:10]
    ranking_difference = sorted(
        (row for row in health_records if row["model_diff_rmse"] is not None),
        key=lambda row: (
            -row["model_diff_rmse"], row["cow_id"], row["segment_id"]
        ),
    )[:10]

    representatives = []
    for cow_id, rows in frame.loc[eligible].groupby("cow_id", sort=True):
        parities = sorted(int(value) for value in rows["parity"].dropna().unique())
        cow_health = health[health["cow_id"] == str(cow_id)]
        missing_early = int(
            cow_health["fallback_reason"].eq("missing_early_dim").sum()
        )
        crosses_parity = len(parities) > 1
        if not crosses_parity and not missing_early:
            continue
        representatives.append({
            "cow_id": str(cow_id),
            "parities": parities,
            "parity_count": len(parities),
            "segment_count": int(rows["model_group_id"].nunique()),
            "is_core_250d": bool(rows["is_core_250d"].any()),
            "crosses_parity": crosses_parity,
            "missing_early_ramp_segments": missing_early,
            "fallback_segments": int(cow_health["fallback_used"].sum()),
        })

    status_values = ("OK", "WARN", "FAIL", "NA_NO_COMFORT")
    method_values = ("wood_re_slope", "quad_reml", "fallback_parity")
    reason_values = (
        "none", "missing_early_dim", "wood_bounds", "insufficient_samples"
    )
    fit_status_distribution = {
        status: int((health["fit_status"] == status).sum())
        for status in status_values
    } if not health.empty else {status: 0 for status in status_values}
    fit_method_distribution = {
        method: int((health["fit_method"] == method).sum())
        for method in method_values
    } if not health.empty else {method: 0 for method in method_values}
    fallback_reason_distribution = {
        reason: int((health["fallback_reason"] == reason).sum())
        for reason in reason_values
    } if not health.empty else {reason: 0 for reason in reason_values}

    health_by_group = (
        health.set_index("model_group_id")
        if not health.empty else pd.DataFrame()
    )
    output_frame["fit_status"] = output_frame["model_group_id"].map(
        health_by_group["fit_status"] if not health_by_group.empty
        else pd.Series(dtype="string")
    ).fillna("NA_NO_COMFORT")
    output_frame["fit_method"] = output_frame["model_group_id"].map(
        health_by_group["fit_method"] if not health_by_group.empty
        else pd.Series(dtype="string")
    )
    output_frame["fallback_used"] = output_frame["model_group_id"].map(
        health_by_group["fallback_used"] if not health_by_group.empty
        else pd.Series(dtype=bool)
    ).fillna(False).astype(bool)
    output_frame["fallback_reason"] = output_frame["model_group_id"].map(
        health_by_group["fallback_reason"] if not health_by_group.empty
        else pd.Series(dtype="string")
    ).fillna("none")
    output_columns = [
        "date", "cow_id", "parity", "dim", "thi_mean", "segment_id",
        "is_core_250d", "fit_status", "fit_method", "fallback_used",
        "fallback_reason", "daily_milk", "is_outlier_modeling", "outlier_reason",
        "needs_record_audit", "physical_out_of_range", "gap_days",
        "daily_delta", "herd_delta_diff", "cow_mad_is_zero",
        "delta_mad_is_zero", "expected_yield", "yield_residual",
        "pred_quad", "residual_quad",
        pred_quad_all_name, "residual_quad_all_data", "pred_wood",
        "residual_wood", pred_wood_all_name, "residual_wood_all_data",
        "pred_wood_random_slope", "residual_wood_random_slope",
        "dim_alignment_status", "model_group_id",
    ]
    output_columns = [column for column in output_columns if column in output_frame]
    audit_todo = output_frame[
        output_frame["needs_record_audit"]
    ]

    return {
        "available": bool(
            clean_quad_model is not None or pred_wood.notna().any()
        ),
        "reason": (
            ""
            if clean_quad_model is not None
            else "純化舒適期資料不足或 Quadratic LMM 固定效果不可估。"
        ),
        "comfort_threshold": "THI < 68",
        "quadratic_grouping": "cow_id × parity × segment_id；不估全域胎次固定跳階",
        "wood_curve": "y = a * DIM**b * exp(-c * DIM)",
        "wood_parameter_constraints": {
            "a": "> 0",
            "b": "> 0",
            "c": "> 0",
            "t_peak_days": list(WOOD_PEAK_DAY_RANGE),
        },
        "mad_zero_red_threshold": MAD_ZERO_RED_THRESHOLD,
        "fit_status_thresholds": {
            "fail_mean_residual_abs_kg": 5.0,
            "warn_mad_zero_ratio": MAD_ZERO_WARN_THRESHOLD,
            "fail_mad_zero_ratio": MAD_ZERO_RED_THRESHOLD,
            "warn_residual_slope_z": RESIDUAL_SLOPE_SIGNIFICANCE_Z,
        },
        "ampm_check_enabled": AMPM_CHECK_ENABLED,
        "core_250d_coverage": {
            "definition": "每頭牛於分析期間至少 250 個有效乳量紀錄日",
            "core_cows": core_cow_count,
            "total_cows": observation_cow_count,
            "cow_share": _safe_float(
                core_cow_count / observation_cow_count
                if observation_cow_count else None,
                4,
            ),
            "core_records": core_record_count,
            "total_records": observation_record_count,
            "record_share": _safe_float(
                core_record_count / observation_record_count
                if observation_record_count else None,
                4,
            ),
        },
        "training_comparison": training_comparison,
        "model_comparison": {
            "evaluation_scope": "所有 THI<68 對齊個體日；另列純化舒適期評估",
            "all_comfort": final_model_metrics,
            "clean_comfort": clean_evaluation_metrics,
            "random_slope_variance_per_100_dim_squared": _safe_float(
                random_slope_variance
            ),
            "random_slope_groups": int(len(random_slope_effects)),
        },
        "fit_status_distribution": fit_status_distribution,
        "fit_method_distribution": fit_method_distribution,
        "fallback_reason_distribution": fallback_reason_distribution,
        "health_summary": health_records,
        "comfort_rmse_top10": ranking_rmse,
        "model_diff_rmse_top10": ranking_difference,
        "cross_parity_missing_early_cows": representatives,
        "records": _list_records(output_frame[output_columns]),
        "audit_todo": _list_records(audit_todo[output_columns]),
    }


def export_model_audits(
    result: dict[str, Any], output_dir: Path
) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    exports = {
        "comfort_rmse_top10": "comfort_rmse_top10.csv",
        "model_diff_rmse_top10": "model_diff_rmse_top10.csv",
        "cross_parity_missing_early_cows": "cross_parity_missing_early_cows.csv",
        "audit_todo": "milk_model_audit_todo.csv",
        "health_summary": "milk_model_health_summary.csv",
        "records": "milk_model_predictions.csv",
    }
    paths = {}
    for key, filename in exports.items():
        path = output_dir / filename
        pd.DataFrame(result.get(key, [])).to_csv(
            path, index=False, encoding="utf-8-sig"
        )
        paths[key] = path
    return paths


def print_model_audit(result: dict[str, Any]) -> None:
    comparison = result["model_comparison"]
    training = result["training_comparison"]

    def display(value: Any) -> str:
        return "NA" if value is None or pd.isna(value) else f"{value:.4f}"

    print("=== THI < 68 模型比較（純化資料訓練）===")
    for name, metrics in comparison["all_comfort"].items():
        print(
            f"{name}: RMSE={display(metrics['rmse'])}, "
            f"R²={display(metrics['r2'])}, "
            f"n={metrics['n']}"
        )
    print(
        "訓練列比較："
        f"全舒適期={training['comfort_rows_all']}，"
        f"排除異常={training['comfort_rows_excluding_outliers']}，"
        f"排除列數={training['outlier_rows_excluded']}"
    )
    for family in ("quadratic", "wood"):
        for scenario, metrics in training[family].items():
            all_score = metrics["evaluated_on_all_comfort"]
            clean_score = metrics["evaluated_on_clean_comfort"]
            print(
                f"{family} / {scenario}: "
                f"全舒適期 RMSE={display(all_score['rmse'])}, "
                f"R²={display(all_score['r2'])}; "
                f"乾淨舒適期 RMSE={display(clean_score['rmse'])}, "
                f"R²={display(clean_score['r2'])}"
            )
    print("=== 指定牛隻健檢 ===")
    health = pd.DataFrame(result["health_summary"])
    for cow_id in ("11203", "11207", "11217"):
        cows = health[health["cow_id"] == cow_id].sort_values(
            ["parity", "segment_id"]
        )
        print(f"{cow_id}:")
        if cows.empty:
            print("  無對齊資料")
            continue
        for row in cows.itertuples(index=False):
            print(
                f"  parity={row.parity}, segment_id={row.segment_id}, "
                f"fit_status={row.fit_status}, fit_method={row.fit_method}, "
                f"fallback_used={row.fallback_used}, "
                f"fallback_reason={row.fallback_reason}, "
                "comfort_mean_residual="
                f"{display(row.comfort_mean_residual)}"
            )
        if len(cows) > 1:
            print(
                "  各段殘差均值：",
                ", ".join(
                    f"{row.segment_id}={display(row.comfort_mean_residual)}"
                    for row in cows.itertuples(index=False)
                ),
            )
    print("=== fit_status 分布 ===")
    print(result["fit_status_distribution"])
    print("=== fit_method 分布 ===")
    print(result["fit_method_distribution"])
    print("=== fallback_reason 分布 ===")
    print(result["fallback_reason_distribution"])
    coverage = result["core_250d_coverage"]
    print(
        "=== 250 天核心牛群涵蓋 ===\n"
        f"牛數：{coverage['core_cows']}/{coverage['total_cows']} "
        f"({display(coverage['cow_share'] * 100 if coverage['cow_share'] is not None else None)}%)；"
        f"紀錄筆數：{coverage['core_records']}/{coverage['total_records']} "
        f"({display(coverage['record_share'] * 100 if coverage['record_share'] is not None else None)}%)"
    )


def run_model_audit() -> dict[str, Any]:
    from backend.main import (
        DATA_DIR,
        MILK_DIR,
        load_datasets,
        load_dhi_records,
        load_exposure_metrics,
    )
    from backend.microclimate import load_barn_observations
    from backend.yield_residuals import summarize_daily_heat

    dhi = load_dhi_records()
    if dhi is None:
        raise FileNotFoundError(
            "找不到 DHI 活頁簿；請設定 DHI_2025_PATH 與 DHI_2026_PATH，"
            "或放入預設搜尋位置。"
        )
    _, panel, _ = load_datasets()
    daily_heat = summarize_daily_heat(
        load_barn_observations(DATA_DIR),
        load_exposure_metrics(),
    )
    result = analyze_milk_models(panel, dhi, daily_heat)
    paths = export_model_audits(result, MILK_DIR)
    print_model_audit(result)
    print("稽核輸出：")
    for key, path in paths.items():
        print(f"  {key}: {path}")
    return result


if __name__ == "__main__":
    run_model_audit()
