import json
import unittest
from unittest.mock import patch

import pandas as pd
from fastapi import HTTPException
from fastapi.responses import JSONResponse

from backend.main import get_overview


class OverviewRouteTests(unittest.TestCase):
  def test_individual_overview_reports_missing_panel_as_json_503(self):
    with (
        patch(
            "backend.main.load_datasets",
            return_value=(pd.DataFrame(), pd.DataFrame(), {}),
        ),
        patch("backend.main.logger.exception") as log_exception,
    ):
      response = get_overview(
          start_date=None,
          end_date=None,
          season="全部季節",
          cow_id="10921",
          herd_size=40,
          base_price=34.0,
      )

    self.assertIsInstance(response, JSONResponse)
    self.assertEqual(response.status_code, 503)
    body = json.loads(response.body)
    self.assertEqual(body["error"]["code"], "private_data_unavailable")
    self.assertEqual(body["error"]["reason"], "private_data_incomplete")
    self.assertIn("milk_panel_individual.csv", body["error"]["message"])
    self.assertIn("milk_panel_individual.csv", body["error"]["missing_files"][0])
    log_exception.assert_called_once()

  def test_unexpected_overview_failure_is_logged_and_not_returned_as_500(self):
    with (
        patch(
            "backend.main._build_overview",
            side_effect=RuntimeError("private internal detail"),
        ),
        patch("backend.main.logger.exception") as log_exception,
    ):
      response = get_overview(
          start_date=None,
          end_date=None,
          season="全部季節",
          cow_id="10921",
          herd_size=40,
          base_price=34.0,
      )

    self.assertIsInstance(response, JSONResponse)
    self.assertEqual(response.status_code, 503)
    self.assertIn("error", json.loads(response.body))
    self.assertNotIn("private internal detail", response.body.decode())
    log_exception.assert_called_once()

  def test_invalid_date_remains_a_client_error(self):
    with (
        patch(
            "backend.main.load_datasets",
            return_value=(pd.DataFrame(), pd.DataFrame(), {}),
        ),
    ):
      with self.assertRaises(HTTPException) as caught:
        get_overview(
            start_date="not-a-date",
            end_date=None,
            season="全部季節",
            cow_id="10921",
            herd_size=40,
            base_price=34.0,
        )

    self.assertEqual(caught.exception.status_code, 400)


if __name__ == "__main__":
  unittest.main()
