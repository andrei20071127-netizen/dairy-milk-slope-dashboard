import unittest

import numpy as np
import pandas as pd

from backend.yield_residuals import (
    EXPOSURE_COLUMNS,
    align_dhi_to_milk,
    analyze_yield_residuals,
    build_lmm_projection_map,
    summarize_daily_heat,
)
from backend.simulation import generate_simulation_forecast


class DhiAlignmentTests(unittest.TestCase):
  def test_aligns_excel_dates_within_observed_lactation_window_only(self):
    calving = pd.Timestamp("2025-12-01")
    sample_dates = [pd.Timestamp("2026-01-02"), pd.Timestamp("2026-01-04")]
    dhi = pd.DataFrame({
        "場內編號": [101, 101],
        "胎次": [2, 2],
        "天數": [(day - calving).days for day in sample_dates],
        "採樣日期": [
            (day - pd.Timestamp("1899-12-30")).days for day in sample_dates
        ],
        "最近分娩日期": [
            (calving - pd.Timestamp("1899-12-30")).days
        ] * 2,
    })
    panel = pd.DataFrame({
        "牛号": [101] * 5,
        "date": pd.date_range("2026-01-01", periods=5),
        "daily_milk": [20.0] * 5,
    })

    aligned = align_dhi_to_milk(panel, dhi)

    self.assertEqual(aligned["dim_alignment_status"].tolist(), [
        "outside_dhi_window", "aligned", "aligned", "aligned",
        "outside_dhi_window",
    ])
    self.assertTrue(pd.isna(aligned.loc[0, "dim"]))
    self.assertEqual(aligned.loc[1:3, "dim"].tolist(), [32, 33, 34])
    self.assertEqual(aligned.loc[1:3, "parity"].tolist(), [2, 2, 2])

  def test_conflicting_lactation_windows_are_left_unaligned(self):
    rows = []
    lactations = [
        (1, pd.Timestamp("2025-12-01"), [
            pd.Timestamp("2026-01-01"), pd.Timestamp("2026-01-05"),
        ]),
        (2, pd.Timestamp("2026-01-02"), [
            pd.Timestamp("2026-01-03"), pd.Timestamp("2026-01-07"),
        ]),
    ]
    for parity, calving, dates in lactations:
      for day in dates:
        rows.append({
            "場內編號": "202",
            "胎次": parity,
            "天數": (day - calving).days,
            "採樣日期": day,
            "最近分娩日期": calving,
        })
    dhi = pd.DataFrame(rows)
    panel = pd.DataFrame({
        "牛号": ["202"],
        "date": [pd.Timestamp("2026-01-04")],
        "daily_milk": [25.0],
    })

    aligned = align_dhi_to_milk(panel, dhi)

    self.assertEqual(aligned.loc[0, "dim_alignment_status"], "ambiguous_lactation")
    self.assertTrue(pd.isna(aligned.loc[0, "dim"]))
    self.assertTrue(pd.isna(aligned.loc[0, "parity"]))

  def test_inconsistent_reported_dim_is_not_guessed(self):
    dhi = pd.DataFrame({
        "場內編號": ["303"],
        "胎次": [2],
        "天數": [39],
        "採樣日期": [pd.Timestamp("2026-01-10")],
        "最近分娩日期": [pd.Timestamp("2025-12-01")],
    })
    panel = pd.DataFrame({
        "牛号": ["303"],
        "date": [pd.Timestamp("2026-01-10")],
        "daily_milk": [24.0],
    })

    aligned = align_dhi_to_milk(panel, dhi)

    self.assertEqual(aligned.loc[0, "dim_alignment_status"], "dhi_invalid")
    self.assertTrue(pd.isna(aligned.loc[0, "dim"]))
    self.assertTrue(pd.isna(aligned.loc[0, "parity"]))


class YieldResidualTests(unittest.TestCase):
  def test_comfort_period_lmm_predicts_and_summarizes_heat_period_residuals(self):
    dates = pd.date_range("2026-01-01", periods=60)
    milk_rows = []
    dhi_rows = []
    cow_offsets = {"301": -0.5, "302": 0.1, "303": 0.6, "304": 1.0}
    for cow_id, offset in cow_offsets.items():
      calving = dates[0] - pd.Timedelta(days=100)
      parity = 1 if cow_id in ("301", "302") else 2
      for index, day in enumerate(dates):
        dim = (day - calving).days
        milk = (
            19 + offset + parity * 1.4 + dim * 0.025
            - dim**2 * 0.000035 + np.sin(index * 0.7 + int(cow_id))
            * 0.08
        )
        milk_rows.append({
            "牛号": cow_id,
            "date": day,
            "daily_milk": milk,
        })
      for sample_date in (dates[0], dates[-1]):
        dhi_rows.append({
            "場內編號": cow_id,
            "胎次": parity,
            "天數": (sample_date - calving).days,
            "採樣日期": sample_date,
            "最近分娩日期": calving,
        })

    exposure_rows = []
    for index, day in enumerate(dates):
      thi = 65.0 if index < 50 else 80.0
      row = {
          column: float(index % 5)
          for column in EXPOSURE_COLUMNS
      }
      row.update({
          "date": day,
          "thi_mean": thi,
          "thi_max": thi + 1,
          "thi72_hours": 0 if thi < 68 else 12,
          "thi72_longest_hours": 0 if thi < 68 else 8,
          "thi78_hours": 0 if thi < 68 else 8,
          "thi78_longest_hours": 0 if thi < 68 else 5,
          "thi72_pct": 0 if thi < 68 else 50,
          "thi78_pct": 0 if thi < 68 else 33,
          "thi72_excess_unit_hours": 0 if thi < 68 else 96,
          "thi78_excess_unit_hours": 0 if thi < 68 else 16,
          "night_thi72_hours": 0 if thi < 68 else 5,
          "night_thi72_longest_hours": 0 if thi < 68 else 3,
          "night_thi72_excess_unit_hours": 0 if thi < 68 else 40,
          "night_thi72_pct": 0 if thi < 68 else 25,
          "night_thi78_hours": 0 if thi < 68 else 4,
          "night_thi78_longest_hours": 0 if thi < 68 else 2,
          "night_thi78_excess_unit_hours": 0 if thi < 68 else 8,
          "night_thi78_pct": 0 if thi < 68 else 20,
          "night_thi_below68_longest_hours": 8 if thi < 68 else 0,
      })
      exposure_rows.append(row)
    heat = pd.DataFrame(exposure_rows)

    result = analyze_yield_residuals(
        pd.DataFrame(milk_rows),
        pd.DataFrame(dhi_rows),
        heat,
    )

    self.assertTrue(result["available"], result.get("reason"))
    self.assertEqual(result["training_samples"], 4 * 50)
    self.assertEqual(result["training_cows"], 4)
    self.assertEqual(result["high_heat_residuals"]["daily_mean_thi_gt_78"]["n"], 4 * 10)
    self.assertEqual(len(result["associations"]), len(EXPOSURE_COLUMNS) * 8)
    self.assertIsNotNone(result["strongest_association"])
    self.assertEqual(len(result["individual_heat_sensitivities"]), 4)
    example = next(row for row in result["records"] if row["expected_yield"] is not None)
    self.assertLessEqual(
        abs(
            example["yield_residual"]
            - (example["daily_milk"] - example["expected_yield"])
        ),
        0.0011,
    )
    self.assertIn("非單一因果", result["interpretation_note"])

  def test_projection_separates_dim_curve_from_scenario_change(self):
    dates = pd.date_range("2026-01-01", periods=40)
    milk_rows = []
    dhi_rows = []
    for cow_id, offset in (("501", -0.5), ("502", 0.2), ("503", 0.8)):
      calving = dates[0] - pd.Timedelta(days=120)
      for index, day in enumerate(dates):
        dim = (day - calving).days
        milk_rows.append({
            "牛号": cow_id,
            "date": day,
            "daily_milk": (
                22 + offset + dim * 0.02 - dim**2 * 0.00002
                + np.sin(index * 0.5) * 0.05
            ),
        })
      for sample_date in (dates[0], dates[-1]):
        dhi_rows.append({
            "場內編號": cow_id,
            "胎次": 1,
            "天數": (sample_date - calving).days,
            "採樣日期": sample_date,
            "最近分娩日期": calving,
        })
    panel = pd.DataFrame(milk_rows)
    heat = pd.DataFrame({
        "date": dates,
        "thi_mean": [65.0] * len(dates),
    })
    baseline = dates[-1]
    projection = build_lmm_projection_map(
        panel,
        pd.DataFrame(dhi_rows),
        heat,
        baseline,
        baseline + pd.Timedelta(days=1),
        2,
    )

    self.assertTrue(projection["available"], projection["reason"])
    self.assertEqual(projection["available_cows"], 3)
    self.assertIn("2026-02-10", projection["cows"]["501"]["expected_yields"])

    gap_projection = build_lmm_projection_map(
        panel,
        pd.DataFrame(dhi_rows),
        heat,
        baseline,
        baseline + pd.Timedelta(days=2),
        2,
    )
    self.assertFalse(gap_projection["available"])
    self.assertIn("未觀測空窗", gap_projection["reason"])

    forecast = generate_simulation_forecast(
        panel,
        baseline,
        days=2,
        scenario="normal",
        forecast_start_date=baseline + pd.Timedelta(days=1),
        physiological_projection=projection,
    )
    row = next(item for item in forecast["records"] if item["cow_id"] == "501")
    self.assertTrue(row["physiological_baseline_available"])
    self.assertIsNotNone(row["expected_natural_change_kg"])
    self.assertAlmostEqual(
        row["predicted_slope_kg_per_day"],
        round(
            row["expected_natural_change_kg"]
            + row["scenario_extra_change_kg"],
            3,
        ),
    )

  def test_daily_heat_summary_uses_internal_hourly_thi(self):
    hourly = pd.DataFrame({
        "datetime": pd.to_datetime([
            "2026-07-01 10:00", "2026-07-01 11:00",
        ]),
        "thi": [70.0, 80.0],
    })
    metrics = pd.DataFrame({
        "date": [pd.Timestamp("2026-07-01")],
        "thi72_hours": [1],
    })

    result = summarize_daily_heat(hourly, metrics)

    self.assertEqual(result.loc[0, "thi_mean"], 75.0)
    self.assertEqual(result.loc[0, "thi_max"], 80.0)
    self.assertEqual(result.loc[0, "thi72_hours"], 1)


if __name__ == "__main__":
  unittest.main()
