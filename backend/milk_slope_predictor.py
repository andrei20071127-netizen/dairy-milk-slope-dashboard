from __future__ import annotations

from datetime import timedelta
from typing import Any

import numpy as np
import pandas as pd

from backend.microclimate import (
    _student_t_critical_975,
    _student_t_two_sided_p,
)


def _regression_diagnostics(
    design: np.ndarray,
    observed: np.ndarray,
    feature_names: list[str],
) -> dict[str, Any]:
  selected_columns = [0]
  excluded_features = []
  for column, feature in enumerate(feature_names, start=1):
    proposed = selected_columns + [column]
    if np.linalg.matrix_rank(design[:, proposed]) > len(selected_columns):
      selected_columns.append(column)
    else:
      excluded_features.append(feature)

  fitted_design = design[:, selected_columns]
  rank = len(selected_columns)
  residual_df = len(observed) - rank
  if residual_df <= 0:
    return {
        "available": False,
        "reason": "有效樣本不足，無法估計係數信賴區間。",
        "n": int(len(observed)),
        "coefficients": [],
    }

  estimates, _, _, _ = np.linalg.lstsq(fitted_design, observed, rcond=None)
  residuals = observed - fitted_design @ estimates
  residual_sum_squares = float(np.dot(residuals, residuals))
  centered = observed - observed.mean()
  total_sum_squares = float(np.dot(centered, centered))
  r_squared = (
      1.0 - residual_sum_squares / total_sum_squares
      if total_sum_squares > 0 else None
  )
  covariance = (
      residual_sum_squares / residual_df
      * np.linalg.pinv(fitted_design.T @ fitted_design)
  )
  critical = _student_t_critical_975(residual_df)
  selected_lookup = {
      original_column: model_column
      for model_column, original_column in enumerate(selected_columns)
  }
  coefficient_specs = [("截距", 0), *[
      (feature, column)
      for column, feature in enumerate(feature_names, start=1)
  ]]
  coefficients = []
  for feature, column in coefficient_specs:
    if column not in selected_lookup:
      coefficients.append({
          "feature": feature,
          "coefficient": None,
          "ci95": None,
          "p_value": None,
          "estimable": False,
      })
      continue
    model_column = selected_lookup[column]
    estimate = float(estimates[model_column])
    standard_error = float(np.sqrt(max(0.0, covariance[model_column, model_column])))
    statistic = (
        abs(estimate / standard_error)
        if standard_error > 0
        else (float("inf") if estimate else 0.0)
    )
    margin = critical * standard_error
    coefficients.append({
        "feature": feature,
        "coefficient": round(estimate, 5),
        "ci95": [
            round(estimate - margin, 5),
            round(estimate + margin, 5),
        ],
        "p_value": _student_t_two_sided_p(statistic, residual_df),
        "estimable": True,
    })

  return {
      "available": True,
      "n": int(len(observed)),
      "residual_df": int(residual_df),
      "r_squared": round(float(r_squared), 5) if r_squared is not None else None,
      "coefficients": coefficients,
      "excluded_features": excluded_features,
      "note": (
          "係數 95% CI 與 p 值採 OLS 常態／等變異近似；此時間序列資料可能有自相關。"
          + (
              f" 無法個別估計的常數或共線特徵：{'、'.join(excluded_features)}。"
              if excluded_features else ""
          )
      ),
  }


def _build_feature_frame(
    df: pd.DataFrame, thi_diff: float = 0.68
) -> pd.DataFrame:
  """將每日全群資料轉為滯後特徵表。"""
  work = df.sort_values("date").copy()
  work["date"] = pd.to_datetime(work["date"]).dt.normalize()
  work["slope"] = pd.to_numeric(work["mean_slope_per_day"], errors="coerce")
  work["milk"] = pd.to_numeric(work["herd_mean_milk"], errors="coerce")

  work["lag1_slope"] = work["slope"].shift(1)
  work["lag2_slope"] = work["slope"].shift(2)
  work["roll7_slope"] = work["slope"].rolling(7, min_periods=1).mean()
  work["is_hot_season"] = (
      work["date"].dt.month.isin([6, 7, 8, 9]).astype(float)
  )
  work["thi_diff"] = float(thi_diff)
  return work


def fit_and_forecast_slope(
    herd_df: pd.DataFrame,
    summary_data: dict[str, Any],
    horizon_days: int = 3,
    temp_shift_c: float = 0.0,
    herd_size: int = 40,
    effective_price_per_kg: float = 34.0,
    forecast_slope_adjustments: list[float] | None = None,
) -> dict[str, Any]:
  """訓練線性迴歸預測每日乳量斜率，回傳歷史評估指標、特徵權重與未來 N 天預測。"""
  horizon_days = max(1, min(int(horizon_days), 7))
  micro = summary_data.get("microclimate_comparison") or {}
  delta = micro.get("delta") or {}
  base_thi_diff = float(delta.get("thi_diff", 0.68))

  valid = herd_df[herd_df.get("herd_day_gap", 1) == 1].dropna(
      subset=["date", "mean_slope_per_day", "herd_mean_milk"]
  )
  feat_df = _build_feature_frame(valid, thi_diff=base_thi_diff)
  train_data = feat_df.dropna(
      subset=["slope", "lag1_slope", "lag2_slope", "roll7_slope"]
  ).reset_index(drop=True)

  feature_cols = [
      "lag1_slope",
      "lag2_slope",
      "roll7_slope",
      "is_hot_season",
      "thi_diff",
  ]
  feature_names_zh = [
      "前 1 日乳量斜率 (Lag 1)",
      "前 2 日乳量斜率 (Lag 2)",
      "近 7 日平均斜率",
      "熱季指標 (6–9月)",
      "舍內外 THI 落差",
  ]

  # 預設保底權重（資料筆數過少時使用）
  weights = np.array([-0.25, -0.10, 0.15, -0.20, -0.05], dtype=float)
  intercept = 0.0
  model_diagnostics: dict[str, Any] = {
      "available": False,
      "reason": "有效訓練樣本不足，無法估計模型係數統計。",
      "coefficients": [],
  }
  mae = None
  direction_acc = None
  interval_scale = None
  interval_method = ""

  if len(train_data) >= 12:
    X = np.column_stack(
        [np.ones(len(train_data)), train_data[feature_cols].to_numpy(dtype=float)]
    )
    y = train_data["slope"].to_numpy(dtype=float)

    split_idx = max(8, int(len(train_data) * 0.8))
    X_tr, y_tr = X[:split_idx], y[:split_idx]
    theta, _, _, _ = np.linalg.lstsq(X_tr, y_tr, rcond=None)
    intercept = float(theta[0])
    weights = theta[1:]

    if split_idx < len(train_data):
      X_te, y_te = X[split_idx:], y[split_idx:]
      pred_te = X_te @ theta
      errors = y_te - pred_te
      mae = round(float(np.mean(np.abs(errors))), 4)
      interval_scale = float(np.sqrt(np.mean(np.square(errors))))
      interval_method = "時間序列測試集殘差 RMSE"
      direction_acc = round(
          float(np.mean(np.sign(pred_te) == np.sign(y_te))) * 100.0, 1
      )

  # 以全量可用訓練列再微調一次最終參數
  if len(train_data) >= 5:
    X_full = np.column_stack(
        [np.ones(len(train_data)), train_data[feature_cols].to_numpy(dtype=float)]
    )
    y_full = train_data["slope"].to_numpy(dtype=float)
    theta_full, _, _, _ = np.linalg.lstsq(X_full, y_full, rcond=None)
    intercept = float(theta_full[0])
    weights = theta_full[1:]
    model_diagnostics = _regression_diagnostics(
        X_full, y_full, feature_names_zh
    )
    if interval_scale is None:
      residuals = y_full - X_full @ theta_full
      interval_scale = float(np.sqrt(np.mean(np.square(residuals))))
      interval_method = "訓練殘差 RMSE（測試樣本不足）"
  if interval_scale is None:
    observed_slopes = train_data["slope"].to_numpy(dtype=float)
    interval_scale = (
        float(np.std(observed_slopes, ddof=1))
        if len(observed_slopes) > 1
        else 0.5
    )
    interval_method = "歷史斜率標準差（資料不足時的近似值）"

  # 遞迴預測未來 horizon_days 天
  last_row = feat_df.iloc[-1]
  last_date = pd.to_datetime(last_row["date"]).normalize()
  current_milk = float(last_row["milk"])
  hist_slopes = list(
      pd.to_numeric(feat_df["slope"], errors="coerce").dropna().tail(7)
  )
  lag1 = float(hist_slopes[-1]) if len(hist_slopes) >= 1 else 0.0
  lag2 = float(hist_slopes[-2]) if len(hist_slopes) >= 2 else lag1

  forecasts: list[dict[str, Any]] = []
  for step in range(1, horizon_days + 1):
    target_date = last_date + timedelta(days=step)
    is_hot = 1.0 if target_date.month in (6, 7, 8, 9) else 0.0
    roll7 = float(np.mean(hist_slopes[-7:])) if hist_slopes else 0.0
    adj_thi_diff = base_thi_diff + temp_shift_c * 0.15

    x_vec = np.array([lag1, lag2, roll7, is_hot, adj_thi_diff], dtype=float)
    weather_adjustment = (
        float(forecast_slope_adjustments[step - 1])
        if forecast_slope_adjustments and step <= len(forecast_slope_adjustments)
        else 0.0
    )
    pred_slope = float(intercept + np.dot(weights, x_vec) + weather_adjustment)
    pred_slope = round(float(np.clip(pred_slope, -5.0, 5.0)), 3)

    current_milk = round(max(0.0, current_milk + pred_slope), 2)
    interval_radius = 1.96 * interval_scale * np.sqrt(step)
    herd_delta_kg = round(pred_slope * int(herd_size), 1)
    value_delta_ntd = round(herd_delta_kg * float(effective_price_per_kg), 0)

    if pred_slope <= -0.6:
      risk_level = "高風險"
    elif pred_slope <= -0.2:
      risk_level = "中度留意"
    else:
      risk_level = "平穩／回升"

    forecasts.append({
        "date": target_date.strftime("%Y-%m-%d"),
        "pred_slope": pred_slope,
        "weather_slope_adjustment": round(weather_adjustment, 3),
        "pred_milk_per_cow": current_milk,
        "milk_interval_low": round(max(0.0, current_milk - interval_radius), 2),
        "milk_interval_high": round(current_milk + interval_radius, 2),
        "herd_delta_kg": herd_delta_kg,
        "value_delta_ntd": int(value_delta_ntd),
        "risk_level": risk_level,
    })

    hist_slopes.append(pred_slope)
    lag2 = lag1
    lag1 = pred_slope

  feature_importance = [
      {"feature": name, "weight": round(float(w), 4)}
      for name, w in zip(feature_names_zh, weights)
  ]

  return {
      "model_name": "Lag 迴歸時間序列預測器（線性最小平方法）",
      "training_samples": int(len(train_data)),
      "test_mae": mae,
      "direction_accuracy_pct": direction_acc,
      "prediction_interval_method": (
          f"±1.96 × {interval_method} × √推估日數；假設誤差獨立，屬近似範圍，"
          "非正式信賴區間。"
      ),
      "prediction_interval_scale": round(float(interval_scale), 4),
      "feature_importance": feature_importance,
      "regression_diagnostics": model_diagnostics,
      "forecasts": forecasts,
  }