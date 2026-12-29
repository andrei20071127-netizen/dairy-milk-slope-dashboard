import unittest

import pandas as pd

from milk_production import annotate_milk_quality


class MilkProductionQualityTests(unittest.TestCase):
  def test_daily_delta_and_segment_boundaries_preserve_rows(self):
    panel = pd.DataFrame({
        "牛号": ["11203"] * 4,
        "date": pd.to_datetime([
            "2026-01-01",
            "2026-01-02",
            "2026-01-10",
            "2026-01-11",
        ]),
        "daily_milk": [20.0, 21.0, 25.0, 26.0],
        "source_file": ["source.csv"] * 4,
    })

    result = annotate_milk_quality(panel)

    self.assertEqual(len(result), len(panel))
    self.assertTrue(result["source_file"].eq("source.csv").all())
    self.assertTrue(pd.isna(result.loc[0, "daily_delta"]))
    self.assertEqual(result.loc[1, "daily_delta"], 1.0)
    self.assertTrue(pd.isna(result.loc[2, "daily_delta"]))
    self.assertEqual(result["segment_id"].tolist(), [1, 1, 2, 2])
    self.assertTrue(result.loc[2, "needs_new_lactation_check"])
    self.assertTrue(result.loc[2, "needs_record_audit"])
    self.assertIn("needs_new_lactation_check", result.loc[2, "outlier_reason"])

  def test_zero_mad_uses_absolute_fallback_without_dividing_by_zero(self):
    panel = pd.DataFrame({
        "牛号": ["11109"] * 5,
        "date": pd.date_range("2026-01-01", periods=5, freq="D"),
        "daily_milk": [20.0, 20.0, 20.0, 20.0, 24.0],
    })

    result = annotate_milk_quality(panel)
    current = result.iloc[-1]

    self.assertTrue(current["cow_mad_is_zero"])
    self.assertEqual(current["cow_level_rz"], 0.0)
    self.assertTrue(current["cow_level_outlier"])
    self.assertTrue(current["is_outlier_modeling"])
    self.assertFalse(result[["cow_level_rz", "delta_rz"]].isin(
        [float("inf"), float("-inf")]
    ).any().any())

  def test_physical_bounds_flag_but_do_not_drop_original_rows(self):
    panel = pd.DataFrame({
        "牛号": ["11112", "11112", "11112"],
        "date": pd.date_range("2026-02-01", periods=3, freq="D"),
        "daily_milk": [0.4, 35.0, 80.1],
    })

    result = annotate_milk_quality(panel)

    self.assertEqual(len(result), 3)
    self.assertEqual(
        result["physical_out_of_range"].tolist(),
        [True, False, True],
    )
    self.assertTrue(result["is_outlier_modeling"].iloc[0])
    self.assertIn("physical_out_of_range", result["outlier_reason"].iloc[0])


if __name__ == "__main__":
  unittest.main()
