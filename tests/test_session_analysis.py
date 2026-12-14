import unittest
from unittest.mock import patch

import pandas as pd

from backend.main import get_session_analysis


class SessionAnalysisTests(unittest.TestCase):
  def test_session_time_boundary_duplicate_aggregation_and_heat_alignment(self):
    day = pd.Timestamp("2026-07-01")
    panel = pd.DataFrame([
        {
            "牛号": "501",
            "date": day,
            "今天的产量 1": 10,
            "今天挤奶时间 1": "11:00:00",
            "今天的产量 2": 20,
            "今天挤奶时间 2": "12:00:00",
        },
        {
            "牛号": "501",
            "date": day,
            "今天的产量 1": 20,
            "今天挤奶时间 1": "11:30:00",
            "今天的产量 2": 40,
            "今天挤奶时间 2": "15:00:00",
        },
        {
            "牛号": "502",
            "date": day,
            "今天的产量 1": 30,
            "今天挤奶时间 1": "08:00:00",
            "今天的产量 2": 50,
            "今天挤奶时间 2": "18:00:00",
        },
    ])
    exposure = pd.DataFrame([
        {
            "date": pd.Timestamp("2026-06-30"),
            "thi72_excess_unit_hours": 10,
            "night_thi78_excess_unit_hours": 7,
        },
        {
            "date": day,
            "thi72_excess_unit_hours": 20,
            "night_thi78_excess_unit_hours": 9,
        },
    ])
    with (
        patch("backend.main.load_datasets", return_value=(pd.DataFrame(), panel, {})),
        patch("backend.main.load_exposure_metrics", return_value=exposure),
    ):
      result = get_session_analysis()

    self.assertTrue(result["available"])
    cow_501_am = next(
        row for row in result["records"]
        if row["Cow_ID"] == "501" and row["Session_AM_PM"] == "AM"
    )
    cow_501_pm = next(
        row for row in result["records"]
        if row["Cow_ID"] == "501" and row["Session_AM_PM"] == "PM"
    )
    self.assertEqual(cow_501_am["milk_kg"], 15)
    self.assertEqual(cow_501_am["raw_record_count"], 2)
    self.assertEqual(cow_501_pm["milk_kg"], 30)
    self.assertEqual(cow_501_pm["raw_record_count"], 2)

    am_point = next(
        row for row in result["associations"] if row["session"] == "AM"
    )["points"][0]
    pm_point = next(
        row for row in result["associations"] if row["session"] == "PM"
    )["points"][0]
    self.assertEqual(am_point, {"x": 7.0, "y": 22.5, "cow_count": 2})
    self.assertEqual(pm_point, {"x": 20.0, "y": 40.0, "cow_count": 2})


if __name__ == "__main__":
  unittest.main()
