import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.responses import JSONResponse

from backend.main import (
    get_forecast,
    get_individual_overview,
    get_overview_summary,
    get_session_analysis,
    get_yield_residuals,
    load_datasets,
)


class CloudStorageFallbackTests(unittest.TestCase):
  def setUp(self):
    self.tempdir = tempfile.TemporaryDirectory()
    self.milk_dir_patch = patch(
        "backend.main.MILK_DIR",
        Path(self.tempdir.name),
    )
    self.milk_dir_patch.start()
    self.addCleanup(self.milk_dir_patch.stop)
    self.addCleanup(self.tempdir.cleanup)

  def test_missing_herd_file_raises_structured_503(self):
    with self.assertRaises(HTTPException) as caught:
      load_datasets()

    self.assertEqual(caught.exception.status_code, 503)
    self.assertEqual(caught.exception.detail["reason"], "cloud_storage_not_mounted")
    self.assertEqual(
        caught.exception.detail["missing_files"],
        ["MILK_DIR/milk_daily_herd.csv"],
    )
    self.assertEqual(caught.exception.detail["required_env"], ["MILK_DIR"])

  def test_overview_summary_returns_degraded_json_and_keeps_microclimate(self):
    microclimate = {"available": True, "plain_summary": "weather data available"}
    with patch(
        "backend.main.current_microclimate_summary",
        return_value=microclimate,
    ):
      result = get_overview_summary()

    self.assertFalse(result["available"])
    self.assertEqual(result["reason"], "cloud_storage_not_mounted")
    self.assertEqual(result["microclimate"], microclimate)
    self.assertIn("milk_daily_herd.csv", result["missing_files"][0])

  def test_individual_overview_query_and_path_return_structured_503(self):
    with patch("backend.main.logger.exception"):
      response = get_individual_overview("11025")

    self.assertIsInstance(response, JSONResponse)
    self.assertEqual(response.status_code, 503)
    error = json.loads(response.body)["error"]
    self.assertEqual(error["reason"], "cloud_storage_not_mounted")
    self.assertIn("milk_daily_herd.csv", error["missing_files"][0])

  def test_session_analysis_and_forecast_preserve_structured_503(self):
    calls = (
        get_session_analysis,
        lambda: get_forecast(
            horizon_days=1,
            herd_size=40,
            base_price=34.0,
        ),
    )
    for call in calls:
      with self.subTest(call=call), self.assertRaises(HTTPException) as caught:
        call()
      self.assertEqual(caught.exception.status_code, 503)
      self.assertEqual(
          caught.exception.detail["reason"],
          "cloud_storage_not_mounted",
      )
      self.assertTrue(caught.exception.detail["missing_files"])

  def test_yield_residual_route_preserves_missing_private_file_details(self):
    detail = {
        "code": "private_data_unavailable",
        "reason": "cloud_storage_not_mounted",
        "message": "缺少 milk_panel_individual.csv",
        "missing_files": ["MILK_DIR/milk_panel_individual.csv"],
        "required_env": ["MILK_DIR"],
    }
    with (
        patch(
            "backend.main._cached_yield_residuals",
            side_effect=HTTPException(status_code=503, detail=detail),
        ),
        patch("backend.main.logger.exception"),
    ):
      result = get_yield_residuals()

    self.assertFalse(result["available"])
    self.assertEqual(result["reason_code"], "cloud_storage_not_mounted")
    self.assertEqual(result["missing_files"], detail["missing_files"])
    self.assertIn("analysis_period", result)


if __name__ == "__main__":
  unittest.main()
