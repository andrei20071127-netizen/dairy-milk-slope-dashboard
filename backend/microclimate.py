from __future__ import annotations

import math
import logging
from pathlib import Path
from threading import Lock
from typing import Any

import numpy as np
import pandas as pd

ANALYSIS_START = pd.Timestamp("2025-11-01")
ANALYSIS_END = pd.Timestamp("2026-10-31 23:59:59")
NIGHT_START_HOUR = 18
NIGHT_END_HOUR = 6
LOGGER = logging.getLogger(__name__)
_BARN_CACHE_LOCK = Lock()
_BARN_OBSERVATION_CACHE: dict[str, pd.DataFrame] = {}


def thi_from_temp_rh(temp_c: pd.Series, rh: pd.Series) -> pd.Series:
  temp_f = 1.8 * temp_c + 32.0
  return temp_f - (0.55 - 0.0055 * rh) * (temp_f - 58.0)


def _read_barn_observations(data_dir: Path) -> pd.DataFrame:
  files = sorted(
      path
      for path in data_dir.glob("*.xlsx")
      if not path.name.startswith("~$")
      and ("溫濕度" in path.name or "溫溼度" in path.name)
  )
  frames = []
  for path in files:
    frame = pd.read_excel(path, usecols=["Time", "Temp", "RH"])
    frame["datetime"] = pd.to_datetime(frame["Time"], errors="coerce")
    frame["Temp"] = pd.to_numeric(frame["Temp"], errors="coerce")
    frame["RH"] = pd.to_numeric(frame["RH"], errors="coerce")
    frame = frame.dropna(subset=["datetime", "Temp", "RH"])
    frame = frame[~((frame["Temp"] == 0) & (frame["RH"] == 0))]
    if not frame.empty:
      frames.append(frame[["datetime", "Temp", "RH"]])

  if not frames:
    return pd.DataFrame(columns=["datetime", "Temp", "RH", "thi"])

  observations = (
      pd.concat(frames, ignore_index=True)
      .drop_duplicates(subset=["datetime"])
      .sort_values("datetime")
  )
  observations = observations[
      observations["datetime"].between(ANALYSIS_START, ANALYSIS_END)
  ].copy()
  observations["thi"] = thi_from_temp_rh(
      observations["Temp"], observations["RH"]
  )
  return observations.reset_index(drop=True)


def load_barn_observations(data_dir: Path) -> pd.DataFrame:
  cache_key = str(data_dir.resolve())
  with _BARN_CACHE_LOCK:
    if cache_key not in _BARN_OBSERVATION_CACHE:
      _BARN_OBSERVATION_CACHE[cache_key] = _read_barn_observations(data_dir)
    return _BARN_OBSERVATION_CACHE[cache_key].copy()


def load_station_observations(data_dir: Path) -> pd.DataFrame:
  station_dir = data_dir / "weather_xinyi"
  frames = []
  for path in sorted(station_dir.glob("*.csv")):
    with path.open(encoding="utf-8-sig") as file:
      header_index = next(
          (
              index for index, line in enumerate(file)
              if line.startswith("# stno")
          ),
          None,
      )
    if header_index is None:
      raise ValueError(f"找不到 CWA 多欄位資料標頭：{path}")
    frame = pd.read_csv(
        path,
        skiprows=header_index + 1,
        header=None,
        names=["station_id", "local_hour", "Temp", "RH"],
        encoding="utf-8-sig",
    )
    digits = frame["local_hour"].astype(str).str.strip().str.replace(
        r"\.0$", "", regex=True
    )
    date_part = pd.to_datetime(
        digits.str[:8], format="%Y%m%d", errors="coerce"
    )
    hour_part = pd.to_numeric(digits.str[8:10], errors="coerce")
    frame["datetime"] = date_part + pd.to_timedelta(hour_part, unit="h")
    frame["Temp"] = pd.to_numeric(frame["Temp"], errors="coerce")
    frame["RH"] = pd.to_numeric(frame["RH"], errors="coerce")
    frame = frame.dropna(subset=["datetime", "Temp", "RH"])
    frame = frame[
        frame["Temp"].between(-50, 60) & frame["RH"].between(0, 100)
    ]
    frames.append(frame[["datetime", "Temp", "RH"]])
  if not frames:
    return pd.DataFrame(columns=["datetime", "Temp", "RH", "thi"])
  observations = (
      pd.concat(frames, ignore_index=True)
      .drop_duplicates("datetime")
      .sort_values("datetime")
  )
  observations = observations[
      observations["datetime"].between(ANALYSIS_START, ANALYSIS_END)
  ].copy()
  observations["thi"] = thi_from_temp_rh(
      observations["Temp"], observations["RH"]
  )
  return observations.reset_index(drop=True)


def build_microclimate_comparison(
    barn: pd.DataFrame, station: pd.DataFrame
) -> dict[str, Any]:
  if barn.empty or station.empty:
    return {
        "available": False,
        "aligned_hours": 0,
        "historical_delta": None,
        "diurnal": [],
    }
  aligned = barn.merge(
      station,
      on="datetime",
      how="inner",
      suffixes=("_barn", "_station"),
  )
  if aligned.empty:
    return {
        "available": False,
        "aligned_hours": 0,
        "historical_delta": None,
        "diurnal": [],
    }
  aligned["delta_temp_c"] = aligned["Temp_barn"] - aligned["Temp_station"]
  aligned["delta_rh_pct_pts"] = aligned["RH_barn"] - aligned["RH_station"]
  aligned["delta_thi"] = aligned["thi_barn"] - aligned["thi_station"]
  aligned["hour"] = aligned["datetime"].dt.hour
  night = (aligned["hour"] >= NIGHT_START_HOUR) | (
      aligned["hour"] < NIGHT_END_HOUR
  )
  delta = {
      "aligned_hours": int(len(aligned)),
      "temp_diff_c": round(float(aligned["delta_temp_c"].mean()), 3),
      "rh_diff_pct_pts": round(float(aligned["delta_rh_pct_pts"].mean()), 3),
      "thi_diff": round(float(aligned["delta_thi"].mean()), 3),
      "night_18plus_thi_diff": round(
          float(aligned.loc[night, "delta_thi"].mean()), 3
      ),
  }
  diurnal = aligned.groupby("hour", as_index=False).agg(
      barn_temp_c=("Temp_barn", "mean"),
      station_temp_c=("Temp_station", "mean"),
      delta_temp_c=("delta_temp_c", "mean"),
      barn_rh_pct=("RH_barn", "mean"),
      station_rh_pct=("RH_station", "mean"),
      delta_rh_pct_pts=("delta_rh_pct_pts", "mean"),
      barn_thi=("thi_barn", "mean"),
      station_thi=("thi_station", "mean"),
      delta_thi=("delta_thi", "mean"),
  )
  return {
      "available": True,
      "aligned_hours": delta["aligned_hours"],
      "historical_delta": delta,
      "diurnal": diurnal.round(3).to_dict(orient="records"),
  }


def _longest_contiguous_hours(times: pd.Series, condition: pd.Series) -> int:
  selected = pd.DatetimeIndex(times[condition])
  if selected.empty:
    return 0
  longest = run = 1
  for previous, current in zip(selected[:-1], selected[1:]):
    if current - previous == pd.Timedelta(hours=1):
      run += 1
    else:
      run = 1
    longest = max(longest, run)
  return int(longest)


def compute_exposure_metrics(observations: pd.DataFrame) -> pd.DataFrame:
  """Summarize hourly observations; each valid row represents one observed hour."""
  if observations.empty:
    return pd.DataFrame(columns=[
        "date", "thi72_hours", "thi72_longest_hours",
        "thi72_excess_unit_hours", "thi72_pct",
        "thi78_hours", "thi78_longest_hours",
        "thi78_excess_unit_hours", "thi78_pct",
        "night_thi_below68_longest_hours", "night_observations",
    ])

  work = observations.copy()
  work["datetime"] = pd.to_datetime(work["datetime"], errors="coerce")
  work["thi"] = pd.to_numeric(work["thi"], errors="coerce")
  work = work.dropna(subset=["datetime", "thi"]).drop_duplicates("datetime")
  work = work[work["datetime"].between(ANALYSIS_START, ANALYSIS_END)]
  work = work.sort_values("datetime").reset_index(drop=True)
  work["date"] = work["datetime"].dt.normalize()
  work["night_date"] = work["date"]
  before_six = work["datetime"].dt.hour < NIGHT_END_HOUR
  work.loc[before_six, "night_date"] -= pd.Timedelta(days=1)
  work["is_night"] = (
      (work["datetime"].dt.hour >= NIGHT_START_HOUR) | before_six
  )

  daily_rows: list[dict[str, Any]] = []
  for day, rows in work.groupby("date", sort=True):
    row: dict[str, Any] = {
        "date": day,
        "valid_observations": int(rows["thi"].count()),
    }
    for threshold, prefix in ((72, "thi72"), (78, "thi78")):
      exceeds = rows["thi"] >= threshold
      row[f"{prefix}_hours"] = int(exceeds.sum())
      row[f"{prefix}_longest_hours"] = _longest_contiguous_hours(
          rows["datetime"], exceeds
      )
      row[f"{prefix}_excess_unit_hours"] = round(
          float((rows.loc[exceeds, "thi"] - threshold).sum()), 3
      )
      row[f"{prefix}_pct"] = round(
          float(exceeds.mean() * 100.0), 2
      )
    daily_rows.append(row)

  night_rows = []
  night = work[work["is_night"]]
  for night_date, rows in night.groupby("night_date", sort=True):
    cooling = rows["thi"] < 68
    night_row: dict[str, Any] = {
        "date": night_date,
        "night_thi_below68_longest_hours": _longest_contiguous_hours(
            rows["datetime"], cooling
        ),
        "night_observations": int(rows["thi"].count()),
    }
    for threshold in (72, 78):
      exceeds = rows["thi"] >= threshold
      prefix = f"night_thi{threshold}"
      night_row[f"{prefix}_hours"] = int(exceeds.sum())
      night_row[f"{prefix}_longest_hours"] = _longest_contiguous_hours(
          rows["datetime"], exceeds
      )
      night_row[f"{prefix}_excess_unit_hours"] = round(
          float((rows.loc[exceeds, "thi"] - threshold).sum()), 3
      )
      night_row[f"{prefix}_pct"] = round(float(exceeds.mean() * 100), 2)
      if len(rows) < 4:
        night_row[f"{prefix}_pct"] = np.nan
    night_rows.append(night_row)

  daily = pd.DataFrame(daily_rows)
  nights = pd.DataFrame(night_rows)
  if daily.empty:
    daily = pd.DataFrame(columns=["date"])
  if nights.empty:
    nights = pd.DataFrame(columns=["date"])
  return daily.merge(nights, on="date", how="outer").sort_values("date").reset_index(drop=True)


def add_milk_deviation_features(panel: pd.DataFrame) -> pd.DataFrame:
  """Add prior-week and cold-season deviations without inventing DIM/Parity."""
  if panel.empty:
    return panel.copy()
  work = panel.copy()
  work["date"] = pd.to_datetime(work["date"], errors="coerce").dt.normalize()
  work["daily_milk"] = pd.to_numeric(work["daily_milk"], errors="coerce")
  work = work[
      work["date"].between(ANALYSIS_START.normalize(), ANALYSIS_END.normalize())
  ].copy()
  work["milk_7d_prior_mean"] = np.nan
  for _, indices in work.groupby("牛号").groups.items():
    cow = work.loc[indices].sort_values("date")
    daily = cow.drop_duplicates("date").set_index("date")["daily_milk"]
    calendar = pd.date_range(daily.index.min(), daily.index.max(), freq="D")
    prior = (
        daily.reindex(calendar)
        .rolling(7, min_periods=3)
        .mean()
        .shift(1)
    )
    work.loc[cow.index, "milk_7d_prior_mean"] = (
        cow["date"].map(prior).to_numpy()
    )
  work["milk_deviation_7d"] = (
      work["daily_milk"] - work["milk_7d_prior_mean"]
  ).round(3)

  work["is_cold_season"] = work["date"].dt.month.isin([12, 1, 2, 3])
  cold_means = work[work["is_cold_season"]].groupby("牛号")["daily_milk"].mean()
  work["cold_season_baseline"] = work["牛号"].map(cold_means)
  work["milk_deviation_cold_season"] = (
      work["daily_milk"] - work["cold_season_baseline"]
  ).round(3)
  work["dim_adjusted_deviation"] = np.nan
  work["dim_parity_status"] = "未校正：資料尚未提供 DIM/Parity"

  dim_column = next(
      (column for column in ("DIM", "dim", "泌乳天數") if column in work.columns),
      None,
  )
  parity_column = next(
      (column for column in ("Parity", "parity", "胎次") if column in work.columns),
      None,
  )
  if dim_column or parity_column:
    work["dim_parity_status"] = (
        "未校正：DIM 與 Parity 需同時提供"
    )
  if dim_column and parity_column:
    work[dim_column] = pd.to_numeric(work[dim_column], errors="coerce")
    work[parity_column] = work[parity_column].astype("string")
    valid = work.dropna(subset=["daily_milk", dim_column, parity_column])
    work["dim_parity_status"] = (
        "未校正：DIM/Parity 缺值或有效樣本不足"
    )
    if len(valid) >= 20 and valid[dim_column].nunique() >= 3:
      try:
        import statsmodels.formula.api as smf

        model_data = valid.assign(
            _milk=valid["daily_milk"],
            _dim=valid[dim_column],
            _parity=valid[parity_column],
            _cow=valid["牛号"],
        )
        model = smf.mixedlm(
            "_milk ~ _dim + I(_dim ** 2) + C(_parity)",
            data=model_data,
            groups=model_data["_cow"],
        ).fit(reml=False, method="lbfgs", disp=False)
        if model.converged:
          work.loc[valid.index, "dim_adjusted_deviation"] = model.resid.round(3)
          work.loc[valid.index, "dim_parity_status"] = (
              "已使用 DIM/Parity 線性混合模型殘差"
          )
        else:
          LOGGER.error("DIM/Parity mixed model did not converge")
          work["dim_parity_status"] = (
              "未校正：DIM/Parity 混合模型未收斂"
          )
      except ImportError:
        LOGGER.exception("statsmodels is required for DIM/Parity mixed model")
        work["dim_parity_status"] = (
            "未校正：缺少 statsmodels，無法擬合 DIM/Parity 混合模型"
        )
      except (ValueError, np.linalg.LinAlgError):
        LOGGER.exception("DIM/Parity mixed model fitting failed")
        work["dim_parity_status"] = (
            "未校正：DIM/Parity 混合模型擬合失敗"
        )
  return work


def regression_summary(x: pd.Series, y: pd.Series) -> dict[str, Any]:
  paired = pd.DataFrame({"x": x, "y": y}).dropna()
  n = len(paired)
  if n < 8 or paired["x"].nunique() < 2:
    return {
        "n": n, "correlation": None, "slope": None, "intercept": None,
        "slope_ci95": None,
        "r_squared": None, "p_value": None,
    }
  x_values = paired["x"].to_numpy(dtype=float)
  y_values = paired["y"].to_numpy(dtype=float)
  x_centered = x_values - x_values.mean()
  y_centered = y_values - y_values.mean()
  sum_x_squared = float(np.dot(x_centered, x_centered))
  if float(np.dot(y_centered, y_centered)) == 0.0:
    return {
        "n": n, "correlation": None, "slope": 0.0,
        "intercept": round(float(y_values.mean()), 5),
        "slope_ci95": [0.0, 0.0],
        "r_squared": None, "p_value": 1.0,
    }
  slope = float(np.dot(x_centered, y_centered) / sum_x_squared)
  intercept = float(y_values.mean() - slope * x_values.mean())
  residuals = y_values - (intercept + slope * x_values)
  standard_error = math.sqrt(
      float(np.dot(residuals, residuals)) / (n - 2) / sum_x_squared
  )
  correlation = float(np.corrcoef(x_values, y_values)[0, 1])
  degrees_freedom = n - 2
  t_statistic = (
      abs(slope / standard_error)
      if standard_error > 0 else (math.inf if slope else 0.0)
  )
  p_value = _student_t_two_sided_p(t_statistic, degrees_freedom)
  critical = _student_t_critical_975(degrees_freedom)
  margin = critical * standard_error
  return {
      "n": n,
      "correlation": round(correlation, 4),
      "slope": round(slope, 5),
      "intercept": round(intercept, 5),
      "slope_ci95": [
          round(slope - margin, 5),
          round(slope + margin, 5),
      ],
      "r_squared": round(correlation ** 2, 4),
      "p_value": p_value,
  }


def _beta_continued_fraction(a: float, b: float, x: float) -> float:
  max_iterations = 200
  epsilon = 3e-14
  minimum = 1e-300
  qab = a + b
  qap = a + 1.0
  qam = a - 1.0
  c = 1.0
  d = 1.0 - qab * x / qap
  if abs(d) < minimum:
    d = minimum
  d = 1.0 / d
  result = d
  for iteration in range(1, max_iterations + 1):
    m2 = 2 * iteration
    aa = iteration * (b - iteration) * x / (
        (qam + m2) * (a + m2)
    )
    d = 1.0 + aa * d
    if abs(d) < minimum:
      d = minimum
    c = 1.0 + aa / c
    if abs(c) < minimum:
      c = minimum
    d = 1.0 / d
    result *= d * c
    aa = -(a + iteration) * (qab + iteration) * x / (
        (a + m2) * (qap + m2)
    )
    d = 1.0 + aa * d
    if abs(d) < minimum:
      d = minimum
    c = 1.0 + aa / c
    if abs(c) < minimum:
      c = minimum
    d = 1.0 / d
    delta = d * c
    result *= delta
    if abs(delta - 1.0) < epsilon:
      break
  return result


def _regularized_incomplete_beta(x: float, a: float, b: float) -> float:
  if x <= 0.0:
    return 0.0
  if x >= 1.0:
    return 1.0
  factor = math.exp(
      math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
      + a * math.log(x) + b * math.log1p(-x)
  )
  if x < (a + 1.0) / (a + b + 2.0):
    return factor * _beta_continued_fraction(a, b, x) / a
  return 1.0 - (
      factor * _beta_continued_fraction(b, a, 1.0 - x) / b
  )


def _student_t_two_sided_p(value: float, degrees_freedom: int) -> float:
  if math.isinf(value):
    return 0.0
  x = degrees_freedom / (degrees_freedom + value * value)
  return _regularized_incomplete_beta(
      x, degrees_freedom / 2.0, 0.5
  )


def _student_t_critical_975(degrees_freedom: int) -> float:
  low, high = 0.0, 1.0
  while _student_t_two_sided_p(high, degrees_freedom) > 0.05:
    high *= 2.0
  for _ in range(80):
    middle = (low + high) / 2.0
    if _student_t_two_sided_p(middle, degrees_freedom) > 0.05:
      low = middle
    else:
      high = middle
  return (low + high) / 2.0


def build_lag_response(
    exposure: pd.DataFrame, outcomes: pd.DataFrame
) -> dict[str, Any]:
  heat_columns = [
      "thi72_hours", "thi72_excess_unit_hours", "thi78_hours",
      "thi78_excess_unit_hours", "night_thi_below68_longest_hours",
  ]
  response_columns = [
      ("milk_deviation_7d", "前 7 日乳量偏差"),
      ("milk_deviation_cold_season", "冷季基準乳量偏差"),
      ("dim_adjusted_deviation", "DIM/Parity 校正乳量偏差"),
  ]
  data = exposure.merge(outcomes, on="date", how="inner").sort_values("date")
  results = []
  for heat in heat_columns:
    for response, response_label in response_columns:
      if response not in data:
        continue
      for lag in range(8):
        x = data[heat].shift(lag)
        summary = regression_summary(x, data[response])
        results.append({
            "exposure": heat,
            "outcome": response,
            "outcome_label": response_label,
            "lag": lag,
            **summary,
        })
  return {
      "lags": list(range(8)),
      "exposures": heat_columns,
      "outcomes": [name for name, _ in response_columns],
      "results": results,
      "ci_method": "OLS slope 95% t-interval; Pearson correlation p-value",
  }
