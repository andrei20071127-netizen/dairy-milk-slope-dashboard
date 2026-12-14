import unittest
from unittest.mock import patch

import pandas as pd

from backend.main import get_operations


class OperationsTests(unittest.TestCase):
  def test_stale_basis_keeps_latest_drop_and_flags_cow_data_issue(self):
    panel = pd.DataFrame([{
        "牛号": "11025",
        "date": pd.Timestamp("2026-10-31"),
        "day_gap": 1,
        "milk_slope_per_day": -1.2,
        "daily_milk": 10.0,
        "昨天总奶量": 20.0,
        "今天的产量 1": 4.0,
        "今天的产量 2": 5.0,
        "7天的平均产量": 10.0,
        "source_file": "Milkproduction261031.csv",
    }])
    with (
        patch("backend.main.load_datasets", return_value=(pd.DataFrame(), panel, {})),
        patch(
            "backend.main.analyze_current_yield_residuals",
            return_value={"available": False, "records": []},
        ),
        patch(
            "backend.main.load_night_heat_observations",
            return_value=pd.DataFrame(),
        ),
    ):
      result = get_operations()

    cow = next(
        row for row in result["priority_cows"] if row["cow_id"] == "11025"
    )
    self.assertTrue(cow["daily_drop_alert"])
    self.assertTrue(cow["data_quality_flags"])
    self.assertIsNone(cow["yield_residual_kg"])
    self.assertIsNone(cow["heat_residual_correlation"])
    self.assertEqual(cow["date"], "2026-10-31")


if __name__ == "__main__":
  unittest.main()
