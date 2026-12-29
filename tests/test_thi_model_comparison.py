import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import pandas as pd

from backend.thi_model_comparison import (
    ANALYSIS_INDICATORS,
    LAGS,
    analyze_thi_model_comparison,
    build_thi_indicator_frame,
    export_thi_model_comparison,
)
from backend.yield_residuals import EXPOSURE_COLUMNS


def _sample_inputs():
  dates = pd.date_range("2026-01-01", periods=24)
  prediction_rows = []
  for cow_index, cow_id in enumerate(("301", "302", "303")):
    for day_index, day in enumerate(dates):
      thi = 60.0 + (day_index % 20)
      residual = 0.3 * thi + cow_index + np.sin(day_index + cow_index) * 0.1
      prediction_rows.append({
          "date": day,
          "cow_id": cow_id,
          "daily_milk": 20.0 + day_index * 0.1 + cow_index,
          "yield_residual": residual,
          "residual_quad": residual,
          "residual_wood": residual + 0.2,
          "residual_wood_random_slope": residual - 0.1,
          "fit_status": "OK",
          "fit_method": "quad_reml",
          "fallback_reason": "none",
          "is_outlier_modeling": False,
          "is_core_250d": True,
      })
  prediction_rows.extend([
      {
          **prediction_rows[0],
          "cow_id": "11232",
          "fit_status": "FAIL",
          "is_outlier_modeling": False,
          "yield_residual": 10000.0,
          "residual_quad": 10000.0,
      },
      {
          **prediction_rows[1],
          "cow_id": "999",
          "fit_status": "NA_NO_COMFORT",
          "is_outlier_modeling": False,
          "yield_residual": -10000.0,
          "residual_quad": -10000.0,
      },
      {
          **prediction_rows[2],
          "cow_id": "998",
          "fit_status": "OK",
          "is_outlier_modeling": True,
          "yield_residual": 5000.0,
          "residual_quad": 5000.0,
      },
  ])
  thi_values = [60.0 + (index % 20) for index in range(len(dates))]
  thi_values[5] = np.nan
  heat = pd.DataFrame({
      "date": dates,
      "thi_mean": thi_values,
      "thi_max": [value + 4 if np.isfinite(value) else np.nan for value in thi_values],
  })
  return pd.DataFrame(prediction_rows), heat


class ThiModelComparisonTests(unittest.TestCase):
  def test_indicator_builder_keeps_existing_fields_and_night_date_convention(self):
    barn = pd.DataFrame({
        "datetime": pd.to_datetime([
            "2026-01-01 18:00", "2026-01-01 19:00",
            "2026-01-02 00:00", "2026-01-02 01:00",
            "2026-01-02 02:00", "2026-01-02 03:00",
        ]),
        "thi": [65.0, 70.0, 66.0, 67.0, 68.0, 79.0],
    })
    station = barn.assign(thi=barn["thi"] + 2.0)

    indicators, inventory = build_thi_indicator_frame(barn, station)
    night = indicators[indicators["date"] == pd.Timestamp("2026-01-01")].iloc[0]

    self.assertTrue(set(EXPOSURE_COLUMNS).issubset(indicators.columns))
    self.assertEqual(night["night_thi_mean"], np.mean([65, 70, 66, 67, 68, 79]))
    self.assertEqual(night["night_thi_max"], 79.0)
    self.assertEqual(night["cwa_night_thi_max"], 81.0)
    self.assertTrue(any(
        row["metric"] == "int_mod_pct" and row["included_in_lag_analysis"]
        for row in inventory
    ))
    self.assertTrue(any(
        row["metric"] == "int_mom_diff_pct"
        and not row["included_in_lag_analysis"]
        for row in inventory
    ))

  def test_na_and_missing_values_do_not_enter_clean_regressions(self):
    predictions, heat = _sample_inputs()
    result = analyze_thi_model_comparison(predictions, heat)
    without_na = predictions[predictions["fit_status"] != "NA_NO_COMFORT"]
    comparison_without_na = analyze_thi_model_comparison(without_na, heat)

    def find_clean_row(analysis):
      return next(
          row for row in analysis["association_comparison"]
          if row["metric"] == "thi_mean"
          and row["lag_days"] == 0
          and row["data_group"] == "new_clean_all"
      )

    actual = find_clean_row(result)
    expected = find_clean_row(comparison_without_na)
    legacy = next(
        row for row in result["association_comparison"]
        if row["metric"] == "thi_mean"
        and row["lag_days"] == 0
        and row["data_group"] == "old_legacy"
    )
    self.assertEqual(actual["n"], expected["n"])
    self.assertAlmostEqual(actual["linear_slope"], expected["linear_slope"])
    self.assertEqual(legacy["n"], actual["n"] + 3)
    self.assertNotIn("NA_NO_COMFORT", [
        row["data_group"] for row in result["association_comparison"]
    ])
    self.assertEqual(result["group_counts"]["fail_rows"], 1)
    self.assertEqual(result["group_counts"]["outlier_rows"], 1)
    self.assertEqual(actual["n"], 3 * (len(heat) - 1))

  def test_lag_reports_cover_all_indicators_and_old_new_deltas(self):
    predictions, heat = _sample_inputs()

    result = analyze_thi_model_comparison(predictions, heat)
    rows = result["association_comparison"]
    old_new = next(
        row for row in rows
        if row["metric"] == "thi_mean"
        and row["lag_days"] == 0
        and row["data_group"] == "new_clean_all"
    )

    self.assertEqual(result["lags"], list(range(8)))
    self.assertEqual(set(result["indicator_columns"]), set(ANALYSIS_INDICATORS))
    self.assertEqual(len(result["indicator_columns"]), len(ANALYSIS_INDICATORS))
    self.assertTrue({
        "r_diff", "coef_diff", "r2_diff",
        "correlation_direction_consistent", "correlation_change",
    }.issubset(old_new))
    self.assertTrue({
        "quadratic_linear_coef", "quadratic_squared_coef",
        "quadratic_linear_p_value", "quadratic_squared_p_value",
        "r2_quadratic",
    }.issubset(old_new))
    self.assertTrue(any(
        row["metric"] == "night_thi78_hours"
        and row["lag_days"] == 7
        for row in rows
    ))
    self.assertEqual(
        len(result["all_vs_core_lag_comparison"]),
        len(ANALYSIS_INDICATORS) * len(LAGS),
    )

  def test_reports_are_strict_json_without_infinite_statistics(self):
    predictions, heat = _sample_inputs()
    result = analyze_thi_model_comparison(predictions, heat)

    json.dumps(result, ensure_ascii=False, allow_nan=False)
    for table_key in (
        "association_comparison",
        "all_vs_core_lag_comparison",
        "ok_vs_ok_warn_sensitivity",
        "residual_by_stratum",
    ):
      for row in result[table_key]:
        for value in row.values():
          if isinstance(value, (float, np.floating)):
            self.assertTrue(np.isfinite(value))
    self.assertIn(
        "不宣稱因果",
        result["interpretation_note"],
    )
    with TemporaryDirectory() as temporary_dir:
      output_dir = Path(temporary_dir)
      paths = export_thi_model_comparison(result, output_dir)
      self.assertTrue((output_dir / "thi_old_new_comparison.csv").is_file())
      self.assertTrue((output_dir / "thi_step4_summary.md").is_file())
      for key, path in paths.items():
        if key.endswith("_json"):
          json.loads(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
  unittest.main()
