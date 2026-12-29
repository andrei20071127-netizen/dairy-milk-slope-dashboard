from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd


THI_COMFORT_MAX = 68.0
HIGH_HEAT_MEAN_THI = 78.0
EXPOSURE_COLUMNS = (
    "thi_mean",
    "thi_max",
    "thi72_hours",
    "thi72_longest_hours",
    "thi78_hours",
    "thi78_longest_hours",
    "thi72_pct",
    "thi78_pct",
    "thi72_excess_unit_hours",
    "thi78_excess_unit_hours",
    "night_thi72_hours",
    "night_thi72_longest_hours",
    "night_thi72_excess_unit_hours",
    "night_thi72_pct",
    "night_thi78_hours",
    "night_thi78_longest_hours",
    "night_thi78_excess_unit_hours",
    "night_thi78_pct",
    "night_thi_below68_longest_hours",
)
HEAT_LOAD_COLUMNS = frozenset(
    column for column in EXPOSURE_COLUMNS
    if column != "night_thi_below68_longest_hours"
)


def _normalize_cow_id(value: Any) -> str | None:
    if pd.isna(value):
        return None
    text = str(value).strip()
    if text.endswith(".0") and text[:-2].isdigit():
        text = text[:-2]
    return text or None


def _parse_workbook_date(value: Any) -> pd.Timestamp | pd.NaT:
    if pd.isna(value):
        return pd.NaT
    if isinstance(value, (int, float, np.integer, np.floating)):
        return (
            pd.Timestamp("1899-12-30")
            + pd.to_timedelta(float(value), unit="D")
        ).normalize()
    return pd.to_datetime(value, errors="coerce").normalize()


def _clean_dhi_records(dhi: pd.DataFrame) -> pd.DataFrame:
    required = {"場內編號", "胎次", "天數", "採樣日期", "最近分娩日期"}
    missing = required - set(dhi.columns)
    if missing:
        raise ValueError(f"DHI 活頁簿缺少必要欄位：{', '.join(sorted(missing))}")

    clean = pd.DataFrame({
        "cow_id": dhi["場內編號"].map(_normalize_cow_id),
        "parity": pd.to_numeric(dhi["胎次"], errors="coerce"),
        "reported_dim": pd.to_numeric(dhi["天數"], errors="coerce"),
        "sample_date": dhi["採樣日期"].map(_parse_workbook_date),
        "calving_date": dhi["最近分娩日期"].map(_parse_workbook_date),
    })
    clean["calculated_dim"] = (
        clean["sample_date"] - clean["calving_date"]
    ).dt.days
    clean["is_valid"] = (
        clean["cow_id"].notna()
        & clean["parity"].notna()
        & clean["reported_dim"].notna()
        & clean["sample_date"].notna()
        & clean["calving_date"].notna()
        & (clean["parity"] > 0)
        & (clean["reported_dim"] >= 0)
        & (clean["reported_dim"] == clean["calculated_dim"])
    )
    clean["parity"] = clean["parity"].astype("Int64")
    return clean


def align_dhi_to_milk(
    panel: pd.DataFrame, dhi: pd.DataFrame
) -> pd.DataFrame:
    """Align milk dates only within observed DHI windows for one lactation."""
    required = {"牛号", "date"}
    missing = required - set(panel.columns)
    if missing:
        raise ValueError(f"乳量資料缺少必要欄位：{', '.join(sorted(missing))}")

    milk = panel.copy()
    milk["date"] = pd.to_datetime(milk["date"], errors="coerce").dt.normalize()
    milk["cow_id"] = milk["牛号"].map(_normalize_cow_id)
    milk["parity"] = pd.Series(pd.NA, index=milk.index, dtype="Int64")
    milk["dim"] = np.nan
    milk["calving_date"] = pd.NaT
    milk["dim_alignment_status"] = "dhi_missing"

    clean = _clean_dhi_records(dhi)
    valid = clean[clean["is_valid"]].copy()
    valid = valid.drop_duplicates(
        ["cow_id", "parity", "sample_date", "calving_date"]
    )
    windows: dict[str, list[dict[str, Any]]] = {}
    for (cow_id, parity, calving_date), records in valid.groupby(
        ["cow_id", "parity", "calving_date"], sort=False
    ):
        windows.setdefault(str(cow_id), []).append({
            "parity": int(parity),
            "calving_date": pd.Timestamp(calving_date).normalize(),
            "start": records["sample_date"].min(),
            "end": records["sample_date"].max(),
        })

    invalid_cows = set(clean.loc[~clean["is_valid"], "cow_id"].dropna())
    for cow_id, indices in milk.groupby("cow_id", sort=False).groups.items():
        cow_windows = windows.get(cow_id, [])
        if not cow_windows and cow_id in invalid_cows:
            milk.loc[indices, "dim_alignment_status"] = "dhi_invalid"
            continue
        for index in indices:
            milk_date = milk.at[index, "date"]
            if pd.isna(milk_date):
                milk.at[index, "dim_alignment_status"] = "invalid_milk_date"
                continue
            matches = [
                window for window in cow_windows
                if window["start"] <= milk_date <= window["end"]
                and milk_date >= window["calving_date"]
            ]
            if len(matches) > 1:
                milk.at[index, "dim_alignment_status"] = "ambiguous_lactation"
                continue
            if not matches:
                if cow_windows:
                    milk.at[index, "dim_alignment_status"] = "outside_dhi_window"
                elif cow_id in invalid_cows:
                    milk.at[index, "dim_alignment_status"] = "dhi_invalid"
                continue
            lactation = matches[0]
            milk.at[index, "parity"] = lactation["parity"]
            milk.at[index, "dim"] = (milk_date - lactation["calving_date"]).days
            milk.at[index, "calving_date"] = lactation["calving_date"]
            milk.at[index, "dim_alignment_status"] = "aligned"

    return milk


def summarize_daily_heat(
    barn_observations: pd.DataFrame, exposure_metrics: pd.DataFrame
) -> pd.DataFrame:
    if barn_observations.empty:
        hourly = pd.DataFrame(columns=["date", "thi_mean", "thi_max"])
    else:
        hourly = barn_observations.copy()
        hourly["datetime"] = pd.to_datetime(hourly["datetime"], errors="coerce")
        hourly["thi"] = pd.to_numeric(hourly["thi"], errors="coerce")
        hourly = hourly.dropna(subset=["datetime", "thi"])
        hourly["date"] = hourly["datetime"].dt.normalize()
        hourly = hourly.groupby("date", as_index=False).agg(
            thi_mean=("thi", "mean"),
            thi_max=("thi", "max"),
        )
    columns = ["date", *EXPOSURE_COLUMNS]
    metrics = exposure_metrics.copy()
    if metrics.empty:
        metrics = pd.DataFrame(columns=columns)
    selected_columns = [
        column for column in columns if column in metrics.columns
    ]
    return hourly.merge(
        metrics[selected_columns].drop_duplicates("date"),
        on="date",
        how="outer",
    ).sort_values("date").reset_index(drop=True)


def _design_matrix(
    frame: pd.DataFrame,
    dim_center: float,
    parity_levels: list[str],
) -> np.ndarray:
    dim_scaled = (frame["dim"].to_numpy(dtype=float) - dim_center) / 100.0
    columns = [np.ones(len(frame)), dim_scaled, np.square(dim_scaled)]
    parity = frame["parity"].astype(str)
    columns.extend(
        (parity == level).to_numpy(dtype=float)
        for level in parity_levels[1:]
    )
    return np.column_stack(columns)


def _profile_reml(
    design: np.ndarray,
    observed: np.ndarray,
    group_indices: list[np.ndarray],
    tau: float,
) -> tuple[float, np.ndarray, float] | None:
    xtwx = np.zeros((design.shape[1], design.shape[1]), dtype=float)
    xtwy = np.zeros(design.shape[1], dtype=float)
    ywy = 0.0
    logdet_covariance = 0.0
    for indices in group_indices:
        group_x = design[indices]
        group_y = observed[indices]
        x_sum = group_x.sum(axis=0)
        y_sum = float(group_y.sum())
        correction = tau / (1.0 + len(indices) * tau)
        xtwx += group_x.T @ group_x - correction * np.outer(x_sum, x_sum)
        xtwy += group_x.T @ group_y - correction * x_sum * y_sum
        ywy += float(group_y @ group_y) - correction * y_sum**2
        logdet_covariance += float(np.log1p(len(indices) * tau))

    sign, logdet_information = np.linalg.slogdet(xtwx)
    if sign <= 0:
        return None
    beta, _, rank, _ = np.linalg.lstsq(xtwx, xtwy, rcond=None)
    if rank < design.shape[1]:
        return None
    residual_sum_squares = float(ywy - beta @ xtwy)
    residual_df = len(observed) - design.shape[1]
    if residual_df <= 0 or residual_sum_squares <= 0:
        return None
    sigma_squared = residual_sum_squares / residual_df
    criterion = (
        logdet_covariance
        + float(logdet_information)
        + residual_df * np.log(sigma_squared)
    )
    return float(criterion), beta, sigma_squared


def _fit_random_intercept_lmm(
    training: pd.DataFrame,
    group_column: str = "cow_id",
    include_parity_effects: bool = True,
) -> dict[str, Any] | None:
    parity_levels = (
        sorted(training["parity"].astype(str).unique())
        if include_parity_effects else []
    )
    dim_center = float(training["dim"].mean())
    design = _design_matrix(training, dim_center, parity_levels)
    observed = training["daily_milk"].to_numpy(dtype=float)
    groups = [
        np.asarray(indices, dtype=int)
        for indices in training.groupby(group_column, sort=False).indices.values()
    ]
    if len(observed) <= design.shape[1] or np.linalg.matrix_rank(design) < design.shape[1]:
        return None

    tau_grid = np.concatenate(([0.0], np.logspace(-8, 8, 161)))
    scores = [
        _profile_reml(design, observed, groups, float(tau))
        for tau in tau_grid
    ]
    valid_scores = [
        (score[0], float(tau), score)
        for tau, score in zip(tau_grid, scores)
        if score is not None
    ]
    if not valid_scores:
        return None
    _, tau, best = min(valid_scores, key=lambda item: item[0])

    positive = tau_grid[1:]
    position = int(np.searchsorted(positive, tau))
    if tau > 0 and 0 < position < len(positive):
        left, right = np.log(positive[position - 1]), np.log(positive[position])
        ratio = (np.sqrt(5.0) - 1.0) / 2.0
        first = right - ratio * (right - left)
        second = left + ratio * (right - left)
        for _ in range(60):
            first_score = _profile_reml(
                design, observed, groups, float(np.exp(first))
            )
            second_score = _profile_reml(
                design, observed, groups, float(np.exp(second))
            )
            first_value = first_score[0] if first_score else float("inf")
            second_value = second_score[0] if second_score else float("inf")
            if first_value < second_value:
                right, second = second, first
                first = right - ratio * (right - left)
            else:
                left, first = first, second
                second = left + ratio * (right - left)
        refined_tau = float(np.exp((left + right) / 2.0))
        refined = _profile_reml(design, observed, groups, refined_tau)
        if refined is not None and refined[0] < best[0]:
            tau, best = refined_tau, refined

    _, beta, sigma_squared = best
    residuals = observed - design @ beta
    random_effects = {}
    for indices, cow_id in zip(
        groups, training.groupby(group_column, sort=False).groups
    ):
        shrinkage = tau / (1.0 + len(indices) * tau)
        random_effects[str(cow_id)] = float(shrinkage * residuals[indices].sum())
    return {
        "beta": beta,
        "tau": tau,
        "residual_variance": sigma_squared,
        "random_intercept_variance": tau * sigma_squared,
        "dim_center": dim_center,
        "parity_levels": parity_levels,
        "group_column": group_column,
        "random_effects": random_effects,
    }


def build_lmm_projection_map(
    panel: pd.DataFrame,
    dhi: pd.DataFrame,
    daily_heat: pd.DataFrame,
    baseline_date: Any,
    forecast_start_date: Any,
    days: int,
) -> dict[str, Any]:
    """Project short-term DIM-based baselines only for current, DHI-aligned cows."""
    baseline = pd.Timestamp(baseline_date).normalize()
    forecast_start = pd.Timestamp(forecast_start_date).normalize()
    forecast_dates = [
        forecast_start + pd.Timedelta(days=offset)
        for offset in range(max(0, int(days)))
    ]
    result: dict[str, Any] = {
        "available": False,
        "baseline_date": baseline.strftime("%Y-%m-%d"),
        "projection_start_date": forecast_start.strftime("%Y-%m-%d"),
        "available_cows": 0,
        "cows": {},
        "reason": "",
    }
    if not forecast_dates or forecast_start != baseline + pd.Timedelta(days=1):
        result["reason"] = (
            "基準日與推估起日之間有未觀測空窗；不外推 DIM 或個體生理基線。"
        )
        return result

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
    aligned = aligned.merge(heat, on="date", how="left")
    eligible = aligned.dropna(
        subset=["daily_milk", "dim", "parity", "thi_mean"]
    )
    training = eligible[
        (eligible["date"] <= baseline)
        & (eligible["thi_mean"] < THI_COMFORT_MAX)
    ].copy()
    training["parity"] = training["parity"].astype(str)
    model = (
        _fit_random_intercept_lmm(training)
        if len(training) >= 30 and training["cow_id"].nunique() >= 3
        else None
    )
    if model is None:
        result["reason"] = (
            "THI<68 的舒適期資料不足或固定效果不可估，無法產生生理基線。"
        )
        return result

    candidates = aligned[aligned["date"] <= baseline].copy()
    candidates = candidates.sort_values(["cow_id", "date"])
    cows: dict[str, dict[str, Any]] = {}
    for cow_id, records in candidates.groupby("cow_id", sort=False):
        latest = records.iloc[-1]
        age_days = int((baseline - latest["date"]).days)
        if (
            age_days not in (0, 1)
            or latest["dim_alignment_status"] != "aligned"
            or pd.isna(latest["dim"])
            or pd.isna(latest["parity"])
        ):
            continue
        parity = str(int(latest["parity"]))
        if parity not in model["parity_levels"]:
            continue
        baseline_dim = int(latest["dim"]) + age_days
        random_intercept = model["random_effects"].get(str(cow_id), 0.0)
        baseline_frame = pd.DataFrame({
            "dim": [baseline_dim],
            "parity": [parity],
        })
        baseline_expected = float(
            _design_matrix(
                baseline_frame,
                model["dim_center"],
                model["parity_levels"],
            )[0] @ model["beta"]
            + random_intercept
        )
        future_frame = pd.DataFrame({
            "dim": [
                baseline_dim + (forecast_date - baseline).days
                for forecast_date in forecast_dates
            ],
            "parity": [parity] * len(forecast_dates),
        })
        future_expected = (
            _design_matrix(
                future_frame,
                model["dim_center"],
                model["parity_levels"],
            )
            @ model["beta"]
            + random_intercept
        )
        cows[str(cow_id)] = {
            "baseline_expected_yield": round(baseline_expected, 3),
            "baseline_dim": baseline_dim,
            "parity": int(parity),
            "milk_baseline_date": latest["date"].strftime("%Y-%m-%d"),
            "expected_yields": {
                forecast_date.strftime("%Y-%m-%d"): round(float(expected), 3)
                for forecast_date, expected in zip(forecast_dates, future_expected)
            },
        }

    result["cows"] = cows
    result["available_cows"] = len(cows)
    result["available"] = bool(cows)
    result["reason"] = (
        "LMM 生理基線僅依可對齊且最近乳量距基準日不超過 1 天的牛隻計算；"
        "短期 DIM 延伸假設泌乳期持續，未包含乾乳或健康事件。"
        if cows else
        "基準日沒有可確認且近期的個體 DHI／DIM 對齊資料；不推測個體生理基線。"
    )
    return result


def _residual_statistics(values: pd.Series) -> dict[str, Any]:
    numeric = pd.to_numeric(values, errors="coerce").dropna()
    if numeric.empty:
        return {
            "n": 0,
            "mean": None,
            "median": None,
            "sd": None,
            "p10": None,
            "p90": None,
        }
    return {
        "n": int(len(numeric)),
        "mean": round(float(numeric.mean()), 3),
        "median": round(float(numeric.median()), 3),
        "sd": round(float(numeric.std(ddof=1)), 3) if len(numeric) > 1 else None,
        "p10": round(float(numeric.quantile(0.1)), 3),
        "p90": round(float(numeric.quantile(0.9)), 3),
    }


def _association_summaries(
    residuals: pd.DataFrame, heat: pd.DataFrame
) -> list[dict[str, Any]]:
    daily_residual = residuals.groupby("date", as_index=False)["yield_residual"].mean()
    results = []
    for metric in EXPOSURE_COLUMNS:
        if metric not in heat:
            continue
        for lag in range(8):
            shifted = heat[["date", metric]].dropna().copy()
            shifted["date"] = shifted["date"] + pd.Timedelta(days=lag)
            paired = daily_residual.merge(shifted, on="date", how="inner").dropna()
            n = len(paired)
            correlation = slope = None
            if n >= 8 and paired[metric].nunique() > 1:
                x = paired[metric].to_numpy(dtype=float)
                y = paired["yield_residual"].to_numpy(dtype=float)
                x_centered = x - x.mean()
                y_centered = y - y.mean()
                x_ss = float(x_centered @ x_centered)
                y_ss = float(y_centered @ y_centered)
                slope = float(x_centered @ y_centered / x_ss)
                if y_ss > 0:
                    correlation = float(x_centered @ y_centered / np.sqrt(x_ss * y_ss))
            results.append({
                "exposure": metric,
                "lag_days": lag,
                "n_days": int(n),
                "correlation": round(correlation, 4) if correlation is not None else None,
                "slope_kg_per_exposure_unit": round(slope, 5) if slope is not None else None,
            })
    return results


def _strongest_association(
    associations: list[dict[str, Any]],
    predicate: Any,
    ranking: Any,
) -> dict[str, Any] | None:
    candidates = [
        row for row in associations
        if row["correlation"] is not None
        and row["n_days"] >= 30
        and predicate(row)
    ]
    if not candidates:
        return None
    return dict(max(candidates, key=ranking))


def _individual_heat_sensitivities(
    residuals: pd.DataFrame,
    heat: pd.DataFrame,
    association: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    if association is None:
        return []
    metric = association["exposure"]
    lag = int(association["lag_days"])
    if metric not in heat:
        return []
    shifted_heat = heat[["date", metric]].dropna().copy()
    shifted_heat["date"] = shifted_heat["date"] + pd.Timedelta(days=lag)
    results = []
    for cow_id, cow_residuals in residuals.groupby("cow_id", sort=False):
        paired = cow_residuals[["date", "yield_residual"]].merge(
            shifted_heat, on="date", how="inner"
        ).dropna()
        if len(paired) < 15 or paired[metric].nunique() < 2:
            continue
        x = paired[metric].to_numpy(dtype=float)
        y = paired["yield_residual"].to_numpy(dtype=float)
        x_centered = x - x.mean()
        y_centered = y - y.mean()
        x_ss = float(x_centered @ x_centered)
        y_ss = float(y_centered @ y_centered)
        if x_ss <= 0:
            continue
        correlation = (
            float(x_centered @ y_centered / np.sqrt(x_ss * y_ss))
            if y_ss > 0 else None
        )
        results.append({
            "cow_id": str(cow_id),
            "exposure": metric,
            "lag_days": lag,
            "n_days": int(len(paired)),
            "correlation": (
                round(correlation, 4) if correlation is not None else None
            ),
            "slope_kg_per_exposure_unit": round(
                float(x_centered @ y_centered / x_ss), 5
            ),
        })
    return results


def analyze_yield_residuals(
    panel: pd.DataFrame,
    dhi: pd.DataFrame,
    daily_heat: pd.DataFrame,
) -> dict[str, Any]:
    aligned = align_dhi_to_milk(panel, dhi)
    aligned["daily_milk"] = pd.to_numeric(aligned["daily_milk"], errors="coerce")
    aligned["date"] = pd.to_datetime(aligned["date"], errors="coerce").dt.normalize()
    heat = daily_heat.copy()
    if not heat.empty:
        heat["date"] = pd.to_datetime(heat["date"], errors="coerce").dt.normalize()
    aligned = aligned.merge(heat, on="date", how="left")
    aligned["expected_yield"] = np.nan
    aligned["yield_residual"] = np.nan
    aligned["lmm_status"] = aligned["dim_alignment_status"]

    eligible = aligned.dropna(
        subset=["daily_milk", "dim", "parity", "thi_mean"]
    ).copy()
    training = eligible[eligible["thi_mean"] < THI_COMFORT_MAX].copy()
    training["parity"] = training["parity"].astype(str)
    model = (
        _fit_random_intercept_lmm(training)
        if len(training) >= 30 and training["cow_id"].nunique() >= 3
        else None
    )
    if model is None:
        reason = "THI<68 的有效個體日不足或固定效果不可估，LMM 未提供預測。"
        return {
            "available": False,
            "reason": reason,
            "training_samples": int(len(training)),
            "training_cows": int(training["cow_id"].nunique()),
            "comfort_threshold": "THI < 68",
            "records": [],
            "alignment_counts": {
                str(key): int(value)
                for key, value in aligned["dim_alignment_status"].value_counts().items()
            },
        }

    predict_mask = aligned["dim"].notna() & aligned["parity"].notna()
    candidates = aligned.loc[predict_mask].copy()
    candidates["parity"] = candidates["parity"].astype(str)
    known_parity = candidates["parity"].isin(model["parity_levels"])
    candidates = candidates.loc[known_parity].copy()
    design = _design_matrix(
        candidates, model["dim_center"], model["parity_levels"]
    )
    fixed_prediction = design @ model["beta"]
    random_prediction = candidates["cow_id"].map(model["random_effects"])
    candidates["expected_yield"] = fixed_prediction + random_prediction.fillna(0.0)
    candidates["yield_residual"] = (
        candidates["daily_milk"] - candidates["expected_yield"]
    )
    candidates["lmm_status"] = np.where(
        random_prediction.notna(),
        "個體隨機截距",
        "母群固定效果（無已估個體截距）",
    )
    aligned.loc[candidates.index, "expected_yield"] = candidates["expected_yield"]
    aligned.loc[candidates.index, "yield_residual"] = candidates["yield_residual"]
    aligned.loc[candidates.index, "lmm_status"] = candidates["lmm_status"]
    aligned.loc[
        predict_mask & ~aligned["parity"].astype(str).isin(model["parity_levels"]),
        "lmm_status",
    ] = "胎次未出現在舒適期訓練資料"

    valid_residuals = aligned.dropna(subset=["yield_residual"]).copy()
    high_heat = valid_residuals[valid_residuals["thi_mean"] > HIGH_HEAT_MEAN_THI]
    heat_summary = {
        "daily_mean_thi_gt_78": _residual_statistics(high_heat["yield_residual"]),
    }
    output_columns = [
        "date", "cow_id", "daily_milk", "parity", "dim", "thi_mean",
        "expected_yield", "yield_residual", "dim_alignment_status", "lmm_status",
    ]
    records = []
    for row in aligned[output_columns].itertuples(index=False, name=None):
        date_value, cow_id, milk, parity, dim, thi, expected, residual, alignment, status = row
        records.append({
            "date": date_value.strftime("%Y-%m-%d") if pd.notna(date_value) else None,
            "cow_id": cow_id,
            "daily_milk": round(float(milk), 3) if pd.notna(milk) else None,
            "parity": int(parity) if pd.notna(parity) else None,
            "dim": int(dim) if pd.notna(dim) else None,
            "thi_mean": round(float(thi), 3) if pd.notna(thi) else None,
            "expected_yield": round(float(expected), 3) if pd.notna(expected) else None,
            "yield_residual": round(float(residual), 3) if pd.notna(residual) else None,
            "dim_alignment_status": str(alignment),
            "lmm_status": str(status),
        })

    coefficient_names = [
        "截距", "DIM（中心化後每 100 天）", "DIM²（中心化後）",
        *[f"胎次 {level}" for level in model["parity_levels"][1:]],
    ]
    associations = _association_summaries(valid_residuals, heat)
    strongest_association = _strongest_association(
        associations,
        lambda row: True,
        lambda row: abs(row["correlation"]),
    )
    strongest_negative_heat = _strongest_association(
        associations,
        lambda row: (
            row["exposure"] in HEAT_LOAD_COLUMNS
            and row["correlation"] < 0
        ),
        lambda row: -row["correlation"],
    )
    return {
        "available": True,
        "model": "comfort-period random-intercept LMM (REML)",
        "comfort_threshold": "THI < 68",
        "fixed_effects": [
            {"term": name, "estimate": round(float(value), 5)}
            for name, value in zip(coefficient_names, model["beta"])
        ],
        "random_intercept_variance": round(
            float(model["random_intercept_variance"]), 5
        ),
        "residual_variance": round(float(model["residual_variance"]), 5),
        "dim_center": round(float(model["dim_center"]), 2),
        "training_samples": int(len(training)),
        "training_cows": int(training["cow_id"].nunique()),
        "prediction_samples": int(len(valid_residuals)),
        "overall_residuals": _residual_statistics(
            valid_residuals["yield_residual"]
        ),
        "high_heat_residuals": heat_summary,
        "associations": associations,
        "strongest_association": strongest_association,
        "strongest_negative_heat_association": strongest_negative_heat,
        "individual_heat_sensitivities": _individual_heat_sensitivities(
            valid_residuals, heat, strongest_negative_heat
        ),
        "interpretation_note": (
            "乳量殘差＝實際乳量−期望乳量；殘差綜合反映熱負荷、應激及未納入因素，"
            "THI 關聯以日期平均個體殘差計算，屬描述性結果，非單一因果效果。"
            "高熱分組依每日平均 THI > 78；各相關只作排序線索，不視為預測或因果效應。"
        ),
        "dim_alignment_note": (
            "DIM 僅在 DHI 同一胎次／分娩日期的已觀測採樣日期窗內，依採樣日與最近分娩日推算；"
            "窗外或跨胎次不外推，保留空值。"
        ),
        "alignment_counts": {
            str(key): int(value)
            for key, value in aligned["dim_alignment_status"].value_counts().items()
        },
        "records": records,
    }
