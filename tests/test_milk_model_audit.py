import json
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from backend.milk_model_audit import (
    CORE_RECORD_DAYS,
    _fit_quadratic_lmm,
    analyze_milk_models,
    classify_fit_status,
)
from backend.main import get_milk_model_audit


def _rising_model_inputs():
  dates = pd.date_range("2026-01-01", periods=50, freq="D")
  milk_rows = []
  dhi_rows = []
  for cow_id, offset in (("11232", 0.0), ("102", 0.4), ("103", -0.3), ("104", 0.8)):
    calving = dates[0] - pd.Timedelta(days=1)
    for index, day in enumerate(dates):
      dim = index + 1
      milk_rows.append({
          "牛号": cow_id,
          "date": day,
          "daily_milk": 10 * np.exp(0.01 * dim) + offset,
          "segment_id": 1,
          "is_outlier_modeling": False,
          "cow_mad_is_zero": False,
          "delta_mad_is_zero": False,
      })
    for sample_date in (dates[0], dates[-1]):
      dhi_rows.append({
          "場內編號": cow_id,
          "胎次": 1,
          "天數": (sample_date - calving).days,
          "採樣日期": sample_date,
          "最近分娩日期": calving,
      })
  heat = pd.DataFrame({"date": dates, "thi_mean": 65.0})
  return pd.DataFrame(milk_rows), pd.DataFrame(dhi_rows), heat


class MilkModelAuditTests(unittest.TestCase):
  def test_quadratic_random_intercepts_are_isolated_by_segment_and_parity(self):
    rows = []
    groups = (
        ("101", "1", "segment-1", 12.0),
        ("101", "2", "segment-2", -12.0),
        ("102", "1", "segment-1", 0.0),
        ("103", "1", "segment-1", 0.0),
    )
    for cow_id, parity, segment, offset in groups:
      for dim in range(1, 21):
        rows.append({
            "cow_id": cow_id,
            "parity": parity,
            "segment_id": segment,
            "model_group_id": f"{cow_id}:{parity}:{segment}",
            "dim": float(dim),
            "daily_milk": (
                25 + offset + 0.04 * dim - 0.0004 * dim**2
                + np.sin(dim) * 0.03
            ),
        })

    model = _fit_quadratic_lmm(pd.DataFrame(rows))

    self.assertIsNotNone(model)
    self.assertEqual(model["parity_levels"], [])
    first = model["random_effects"]['101:1:segment-1']
    second = model["random_effects"]['101:2:segment-2']
    self.assertGreater(first, 5.0)
    self.assertLess(second, -5.0)

  def test_invalid_wood_parameters_fall_back_and_flag_the_segment(self):
    panel, dhi, heat = _rising_model_inputs()
    heat.loc[heat.index[-1], "thi_mean"] = 68.0

    result = analyze_milk_models(panel, dhi, heat)

    self.assertTrue(result["available"], result["reason"])
    self.assertTrue(result["health_summary"])
    self.assertTrue(all(row["fallback_used"] for row in result["health_summary"]))
    self.assertTrue(all(
        row["wood_status"] == "parameter_out_of_bounds"
        for row in result["health_summary"]
    ))
    self.assertTrue(all(
        row["fit_status"] == "FAIL"
        for row in result["health_summary"]
    ))
    target = next(
        row for row in result["health_summary"] if row["cow_id"] == "11232"
    )
    self.assertEqual(target["fit_method"], "fallback_parity")
    self.assertEqual(target["fallback_reason"], "wood_bounds")
    self.assertEqual(
        result["training_comparison"]["comfort_rows_all"],
        4 * 49,
    )
    self.assertEqual(
        result["training_comparison"]["outlier_rows_excluded"],
        0,
    )
    self.assertTrue(any(
        row["pred_wood"] is not None for row in result["records"]
    ))

  def test_mean_residual_over_five_is_red(self):
    status = classify_fit_status(
        comfort_record_count=10,
        comfort_mean_residual=5.01,
        wood_parameter_out_of_bounds=False,
        mad_zero_ratio=0.0,
        comfort_resid_slope_significant=False,
        comfort_rmse_available=True,
    )

    self.assertEqual(status, "FAIL")

  def test_no_comfort_status_and_core_coverage_are_serializable(self):
    dates = pd.date_range("2026-01-01", periods=CORE_RECORD_DAYS)
    panel_rows = []
    dhi_rows = []
    for cow_id in ("11232", "102", "103", "104"):
      calving = dates[0] - pd.Timedelta(days=1)
      for index, day in enumerate(dates):
        panel_rows.append({
            "牛号": cow_id,
            "date": day,
            "daily_milk": 20.0 + np.exp(index / 300),
            "segment_id": 1,
            "is_outlier_modeling": False,
            "cow_mad_is_zero": False,
            "delta_mad_is_zero": False,
        })
      for sample_date in (dates[0], dates[-1]):
        dhi_rows.append({
            "場內編號": cow_id,
            "胎次": 1,
            "天數": (sample_date - calving).days,
            "採樣日期": sample_date,
            "最近分娩日期": calving,
        })
    heat = pd.DataFrame({
        "date": dates,
        "thi_mean": [70.0] * len(dates),
    })

    panel = pd.DataFrame(panel_rows)
    dhi = pd.DataFrame(dhi_rows)
    with (
        patch("backend.main.load_dhi_records", return_value=dhi),
        patch("backend.main.load_datasets", return_value=(None, panel, None)),
        patch("backend.main.load_barn_observations", return_value=pd.DataFrame()),
        patch("backend.main.load_exposure_metrics", return_value=pd.DataFrame()),
        patch("backend.main.summarize_daily_heat", return_value=heat),
    ):
      result = get_milk_model_audit()

    self.assertTrue(all(
        row["fit_status"] == "NA_NO_COMFORT"
        for row in result["health_summary"]
    ))
    self.assertTrue(all(
        row["is_core_250d"] for row in result["health_summary"]
    ))
    self.assertEqual(result["core_250d_coverage"]["core_cows"], 4)
    self.assertEqual(result["core_250d_coverage"]["record_share"], 1.0)
    self.assertIn("fit_status_distribution", result)
    self.assertIn("fallback_reason_distribution", result)
    json.dumps(result, allow_nan=False)

  def test_api_without_dhi_keeps_a_stable_strict_json_shape(self):
    with patch("backend.main.load_dhi_records", return_value=None):
      result = get_milk_model_audit()

    self.assertFalse(result["available"])
    self.assertIn("fit_status_distribution", result)
    self.assertIn("fit_method_distribution", result)
    self.assertIn("core_250d_coverage", result)
    json.dumps(result, allow_nan=False)

  def test_model_outputs_have_no_infinite_values(self):
    panel, dhi, heat = _rising_model_inputs()
    panel.loc[panel.index[0], "is_outlier_modeling"] = True

    result = analyze_milk_models(panel, dhi, heat)
    numeric_columns = (
        "pred_quad", "residual_quad", "pred_wood", "residual_wood",
        "pred_wood_random_slope", "residual_wood_random_slope",
    )
    records = pd.DataFrame(result["records"])

    for column in numeric_columns:
      values = pd.to_numeric(records[column], errors="coerce").to_numpy(
          dtype=float
      )
      self.assertFalse(np.isinf(values).any(), column)
    np.testing.assert_allclose(
        records["expected_yield"],
        records["pred_quad"],
        equal_nan=True,
    )
    np.testing.assert_allclose(
        records["yield_residual"],
        records["residual_quad"],
        equal_nan=True,
    )
    self.assertEqual(
        result["training_comparison"]["outlier_rows_excluded"],
        1,
    )


if __name__ == "__main__":
  unittest.main()
