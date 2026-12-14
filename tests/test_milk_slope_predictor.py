import math
import unittest

import pandas as pd

from backend.milk_slope_predictor import _build_feature_frame, fit_and_forecast_slope


class MilkSlopeForecastTests(unittest.TestCase):
  def test_roll7_feature_uses_only_preceding_slopes(self):
    frame = pd.DataFrame({
        "date": pd.date_range("2026-01-01", periods=9, freq="D"),
        "herd_mean_milk": list(range(9)),
        "mean_slope_per_day": list(range(9)),
    })

    features = _build_feature_frame(frame)

    self.assertTrue(math.isnan(features.loc[0, "roll7_slope"]))
    self.assertEqual(features.loc[1, "roll7_slope"], 0.0)
    self.assertEqual(features.loc[7, "roll7_slope"], 3.0)
    self.assertEqual(features.loc[8, "roll7_slope"], 4.0)

  def test_forecasts_include_ordered_model_range(self):
    dates = pd.date_range("2026-01-01", periods=30, freq="D")
    milk = [30 + index * 0.08 + math.sin(index / 2) * 0.2 for index in range(30)]
    slopes = [0.0] + [
        round(milk[index] - milk[index - 1], 3)
        for index in range(1, len(milk))
    ]
    herd = pd.DataFrame({
        "date": dates,
        "herd_mean_milk": milk,
        "mean_slope_per_day": slopes,
        "herd_day_gap": [1] * len(dates),
    })

    result = fit_and_forecast_slope(
        herd_df=herd,
        horizon_days=3,
    )

    self.assertEqual(len(result["forecasts"]), 3)
    for forecast in result["forecasts"]:
      self.assertLessEqual(
          forecast["milk_interval_low"],
          forecast["pred_milk_per_cow"],
      )
      self.assertGreaterEqual(
          forecast["milk_interval_high"],
          forecast["pred_milk_per_cow"],
      )
    self.assertIn("非正式信賴區間", result["prediction_interval_method"])
    self.assertIsNotNone(result["zero_change_baseline_mae"])
    diagnostics = result["regression_diagnostics"]
    self.assertTrue(diagnostics["available"])
    self.assertIsNotNone(diagnostics["r_squared"])
    self.assertNotIn(
        "舍內外 THI 落差",
        [item["feature"] for item in diagnostics["coefficients"]],
    )
    self.assertEqual(len(result["feature_importance"]), 4)
    for coefficient in diagnostics["coefficients"]:
      if coefficient["estimable"]:
        self.assertEqual(len(coefficient["ci95"]), 2)
        self.assertGreaterEqual(coefficient["p_value"], 0)
        self.assertLessEqual(coefficient["p_value"], 1)


if __name__ == "__main__":
  unittest.main()
