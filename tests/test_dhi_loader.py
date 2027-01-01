import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from backend.main import (
    _cached_yield_residuals,
    analyze_current_yield_residuals,
    load_dhi_records,
)


class DhiLoaderTests(unittest.TestCase):
  def setUp(self):
    load_dhi_records.cache_clear()
    _cached_yield_residuals.cache_clear()
    self.temp_dir = tempfile.TemporaryDirectory()
    self.root = Path(self.temp_dir.name)

  def tearDown(self):
    load_dhi_records.cache_clear()
    _cached_yield_residuals.cache_clear()
    self.temp_dir.cleanup()

  def _write_workbook(self, path: Path, include_headers: bool = True):
    path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
      pd.DataFrame([["封面", None, None, None, None]]).to_excel(
          writer, sheet_name="封面", header=False, index=False
      )
      rows = [["DHI 報表說明", None, None, None, None]]
      if include_headers:
        rows.append([
            "场内编号", "胎次", "天数", "采样日期", "最近分娩日期",
        ])
        rows.append(["1001", 1, 30, "2025-01-01", "2024-12-02"])
      else:
        rows.append(["牛號", "胎次", None, None, None])
        rows.append(["1001", 1, None, None, None])
      pd.DataFrame(rows).to_excel(
          writer, sheet_name="DHI records", header=False, index=False
      )

  def test_finds_year_files_and_headers_on_nonfirst_sheet(self):
    mount = self.root / "mounted"
    self._write_workbook(mount / "milk_records_2025_export.xlsx")
    self._write_workbook(mount / "records_2026_final.xlsx")

    with (
        patch("backend.main.DHI_DIR", mount),
        patch("backend.main.DATA_DIR", self.root / "data"),
        patch("backend.main.MILK_DIR", self.root / "milk"),
        patch.dict(os.environ, {"DHI_2025_PATH": "", "DHI_2026_PATH": ""}),
    ):
      records = load_dhi_records()

    self.assertIsNotNone(records)
    self.assertEqual(len(records), 2)
    self.assertTrue({
        "場內編號", "胎次", "天數", "採樣日期", "最近分娩日期",
    }.issubset(records.columns))
    self.assertEqual(records["場內編號"].tolist(), ["1001", "1001"])

  def test_missing_workbook_fields_are_reported_as_unavailable(self):
    mount = self.root / "mounted"
    self._write_workbook(mount / "records_2025.xlsx", include_headers=False)
    self._write_workbook(mount / "records_2026.xlsx", include_headers=False)

    with (
        patch("backend.main.DHI_DIR", mount),
        patch("backend.main.DATA_DIR", self.root / "data"),
        patch("backend.main.MILK_DIR", self.root / "milk"),
        patch.dict(os.environ, {"DHI_2025_PATH": "", "DHI_2026_PATH": ""}),
    ):
      result = analyze_current_yield_residuals(panel=pd.DataFrame())

    self.assertFalse(result["available"])
    self.assertEqual(result["records"], [])
    self.assertEqual(result["training_cows"], [])
    self.assertIn("缺少", result["reason"])
    self.assertEqual(result["error"], result["reason"])

  def test_missing_source_has_actionable_mount_guidance(self):
    with patch("backend.main.load_dhi_records", return_value=None):
      result = analyze_current_yield_residuals(panel=pd.DataFrame())

    self.assertFalse(result["available"])
    self.assertIn("DHI_DIR", result["reason"])
    self.assertEqual(result["training_cows"], [])

  def test_missing_milk_panel_fields_are_reported_without_running_lmm(self):
    dhi = pd.DataFrame(columns=[
        "場內編號", "胎次", "天數", "採樣日期", "最近分娩日期",
    ])
    panel = pd.DataFrame(columns=["牛号", "date"])
    with patch("backend.main.load_dhi_records", return_value=dhi):
      result = analyze_current_yield_residuals(panel=panel)

    self.assertFalse(result["available"])
    self.assertIn("daily_milk", result["reason"])
    self.assertIn("milk_panel_individual.csv", result["reason"])
    self.assertEqual(result["records"], [])


if __name__ == "__main__":
  unittest.main()
