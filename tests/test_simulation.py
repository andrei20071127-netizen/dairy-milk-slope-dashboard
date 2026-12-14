import unittest

import pandas as pd

from backend.alert_rules import (
    ALERT_THRESHOLDS,
    FORECAST_RECORD_FIELDS,
    apply_alert_rules,
)
from backend.simulation import generate_simulation_forecast


class SimulationForecastTests(unittest.TestCase):
  def setUp(self):
    baseline = pd.Timestamp("2026-10-31")
    self.panel = pd.DataFrame({
        "牛号": ["101", "102", "103"],
        "date": [baseline, baseline, baseline],
        "daily_milk": [25.0, 19.5, 4.9],
    })

  def test_simulation_has_stable_schema_and_excludes_low_baseline_milk(self):
    result = generate_simulation_forecast(
        self.panel,
        "2026-10-31",
        days=2,
        scenario="all",
        seed=17,
    )
    self.assertTrue(result["is_simulated"])
    self.assertEqual(len(result["records"]), 16)
    self.assertEqual(set(result["scenario_labels"]), {
        "normal", "heat_stress", "milk_drop", "data_gap",
    })
    for record in result["records"]:
      self.assertEqual(tuple(record), FORECAST_RECORD_FIELDS)
      self.assertEqual(len(record["thi_hourly"]), 24)
      self.assertNotEqual(record["cow_id"], "103")
    repeated = generate_simulation_forecast(
        self.panel, "2026-10-31", days=2, scenario="all", seed=17
    )
    self.assertEqual(result["records"], repeated["records"])

  def test_each_scenario_exercises_its_expected_alert_path(self):
    result = generate_simulation_forecast(
        self.panel, "2026-10-31", days=1, scenario="all", seed=17
    )
    by_scenario = {
        scenario: [
            record for record in result["records"]
            if record["scenario"] == scenario
        ]
        for scenario in result["scenario_labels"]
    }
    self.assertTrue(all(
        row["warning_level"] == "正常／觀察"
        for row in by_scenario["normal"]
    ))
    self.assertTrue(all(
        row["warning_level"] == "高風險預警"
        for row in by_scenario["heat_stress"]
    ))
    self.assertTrue(all(
        row["warning_level"] == "高風險預警"
        for row in by_scenario["milk_drop"]
    ))
    self.assertTrue(all(
        row["valid_sensor_hours"] == 16
        and row["warning_level"] == "情境待核對／資料不足"
        for row in by_scenario["data_gap"]
    ))

  def test_alert_thresholds_require_sustained_heat_and_complete_data(self):
    thi = [65.0] * 24
    for hour in range(8, 14):
      thi[hour] = 72.0
    record = {
        "thi_hourly": thi,
        "predicted_slope_kg_per_day": 0.0,
        "milk_baseline_aligned": True,
        "data_quality_flags": [],
    }
    self.assertEqual(
        apply_alert_rules(record)["warning_level"],
        "中度提醒",
    )
    self.assertEqual(
        record["thi72_hours"],
        ALERT_THRESHOLDS["basic_heat_hours"],
    )

    incomplete = {
        **record,
        "thi_hourly": [None] * 8 + thi[8:],
        "data_quality_flags": [],
    }
    self.assertEqual(
        apply_alert_rules(incomplete)["warning_level"],
        "情境待核對／資料不足",
    )

  def test_misaligned_individual_milk_is_not_given_a_confirmed_alert(self):
    panel = pd.concat([
        self.panel.iloc[:2],
        pd.DataFrame({
            "牛号": ["104"],
            "date": [pd.Timestamp("2026-10-28")],
            "daily_milk": [24.0],
        }),
    ], ignore_index=True)
    result = generate_simulation_forecast(
        panel, "2026-10-31", days=1, scenario="heat_stress"
    )
    stale = next(row for row in result["records"] if row["cow_id"] == "104")
    self.assertEqual(stale["warning_level"], "情境待核對／資料不足")
    self.assertIn("乳量基準日與全群基準日未對齊", stale["data_quality_flags"])

  def test_projection_can_start_after_a_stale_baseline_without_filling_the_gap(self):
    result = generate_simulation_forecast(
        self.panel,
        "2026-10-31",
        days=2,
        scenario="normal",
        forecast_start_date="2026-12-08",
    )
    self.assertEqual(result["baseline_date"], "2026-10-31")
    self.assertEqual(result["projection_start_date"], "2026-12-08")
    self.assertEqual(
        sorted({record["forecast_date"] for record in result["records"]}),
        ["2026-12-08", "2026-12-09"],
    )

    with self.assertRaises(ValueError):
      generate_simulation_forecast(
          self.panel,
          "2026-10-31",
          forecast_start_date="2026-10-31",
      )


if __name__ == "__main__":
  unittest.main()
