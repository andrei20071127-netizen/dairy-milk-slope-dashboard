import unittest

import pandas as pd

from backend.microclimate import (
    add_milk_deviation_features,
    build_microclimate_comparison,
    compute_exposure_metrics,
    regression_summary,
    _student_t_critical_975,
    _student_t_two_sided_p,
)


def hourly_observations(values, start="2026-07-01 18:00"):
  times = pd.date_range(start, periods=len(values), freq="h")
  return pd.DataFrame({"datetime": times, "thi": values})


class ExposureMetricsTests(unittest.TestCase):
  def test_pdf_scenarios_a_to_d_for_thi_78_excess(self):
    scenarios = {
        "A": [80, 80, 75, 75, 80, 80, 75, 75, 80, 80, 75, 75],
        "B": [80] * 6 + [75] * 6,
        "C": [85] * 6 + [75] * 6,
        "D": [80] * 12,
    }
    expected_excess = {"A": 12, "B": 12, "C": 42, "D": 24}
    expected_72_excess = {"A": 66, "B": 66, "C": 96, "D": 96}
    expected_78_runs = {"A": 2, "B": 6, "C": 6, "D": 12}
    for label, values in scenarios.items():
      with self.subTest(scenario=label):
        metrics = compute_exposure_metrics(hourly_observations(values))
        row = metrics.iloc[0]
        night = row["night_thi78_excess_unit_hours"]
        self.assertEqual(night, expected_excess[label])
        self.assertEqual(
            row["night_thi78_hours"], sum(value >= 78 for value in values)
        )
        self.assertEqual(
            row["night_thi78_longest_hours"], expected_78_runs[label]
        )
        self.assertEqual(row["night_thi72_hours"], 12)
        self.assertEqual(
            row["night_thi72_excess_unit_hours"],
            expected_72_excess[label],
        )
        self.assertEqual(row["night_thi72_longest_hours"], 12)

  def test_night_is_cross_date_and_longest_run_requires_consecutive_hours(self):
    times = pd.date_range("2026-07-01 18:00", periods=12, freq="h")
    values = [75, 75, 67, 67, 67, 75, 67, 67, 75, 75, 75, 75]
    metrics = compute_exposure_metrics(
        pd.DataFrame({"datetime": times, "thi": values})
    )
    row = metrics.loc[metrics["date"] == pd.Timestamp("2026-07-01")].iloc[0]
    self.assertEqual(row["night_observations"], 12)
    self.assertEqual(row["night_thi_below68_longest_hours"], 3)

  def test_analysis_window_excludes_out_of_range_observations(self):
    observations = hourly_observations([90, 90], start="2025-10-31 22:00")
    metrics = compute_exposure_metrics(observations)
    self.assertTrue(metrics.empty)


class MilkFeatureTests(unittest.TestCase):
  def test_missing_dim_parity_is_explicit_and_prior_week_is_excluded(self):
    panel = pd.DataFrame({
        "牛号": ["11025"] * 5,
        "date": pd.date_range("2026-01-01", periods=5),
        "daily_milk": [20, 21, 22, 23, 24],
    })
    result = add_milk_deviation_features(panel)
    self.assertEqual(result.loc[4, "milk_7d_prior_mean"], 21.5)
    self.assertEqual(result.loc[4, "milk_deviation_7d"], 2.5)
    self.assertTrue(result["dim_adjusted_deviation"].isna().all())
    self.assertTrue(
        result["dim_parity_status"].str.contains("未提供").all()
    )

  def test_regression_statistics_use_student_t_confidence_interval(self):
    self.assertAlmostEqual(_student_t_critical_975(10), 2.228139, places=5)
    self.assertAlmostEqual(_student_t_two_sided_p(2.228139, 10), 0.05, places=4)

  def test_regression_summary_returns_intercept_with_coefficient_statistics(self):
    x = pd.Series(range(10), dtype=float)
    residuals = [0.1, -0.1, 0.1, -0.1, 0.0, 0.0, -0.1, 0.1, -0.1, 0.1]
    y = pd.Series([2 + 3 * value + noise for value, noise in zip(x, residuals)])
    result = regression_summary(x, y)
    self.assertAlmostEqual(result["slope"], 3.0, places=3)
    self.assertAlmostEqual(result["intercept"], 2.0, places=3)
    self.assertIsNotNone(result["slope_ci95"])
    self.assertIsNotNone(result["r_squared"])
    self.assertIsNotNone(result["p_value"])


class StationComparisonTests(unittest.TestCase):
  def test_hourly_deltas_and_night_hours_use_aligned_local_timestamps(self):
    times = pd.to_datetime(["2026-07-01 18:00", "2026-07-01 19:00"])
    barn = pd.DataFrame({
        "datetime": times,
        "Temp": [25.0, 27.0],
        "RH": [80.0, 78.0],
        "thi": [75.0, 77.0],
    })
    station = pd.DataFrame({
        "datetime": times,
        "Temp": [24.0, 25.0],
        "RH": [70.0, 73.0],
        "thi": [72.0, 74.0],
    })
    result = build_microclimate_comparison(barn, station)
    self.assertEqual(result["aligned_hours"], 2)
    self.assertEqual(result["historical_delta"]["temp_diff_c"], 1.5)
    self.assertEqual(result["historical_delta"]["rh_diff_pct_pts"], 7.5)
    self.assertEqual(result["historical_delta"]["night_18plus_thi_diff"], 3.0)
    self.assertEqual(len(result["diurnal"]), 2)


if __name__ == "__main__":
  unittest.main()
