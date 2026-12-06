import unittest
from unittest.mock import patch

from backend.cwa_weather import (
    _load_or_fetch,
    _forecast_rows,
    _safe_error_message,
    _station_observation,
)


class CwaParsingTests(unittest.TestCase):
  def test_station_observation_selects_configured_station(self):
    payload = {
        "records": {
            "Station": [
                {
                    "StationId": "C0AC7",
                    "StationName": "測站",
                    "ObsTime": {"DateTime": "2026-07-01T10:00:00+08:00"},
                    "GeoInfo": {"CountyName": "臺北市", "TownName": "信義區"},
                    "WeatherElement": {
                        "AirTemperature": "31.2",
                        "RelativeHumidity": "70",
                    },
                }
            ]
        }
    }
    result = _station_observation(payload)
    self.assertEqual(result["station_id"], "C0AC7")
    self.assertEqual(result["temperature_c"], 31.2)
    self.assertEqual(result["town"], "信義區")

  def test_forecast_uses_matching_town_and_converts_three_hour_values(self):
    payload = {
        "records": {
            "Locations": [{
                "Location": [{
                    "LocationName": "信義區",
                    "WeatherElement": [
                        {
                            "ElementName": "溫度",
                            "Time": [{
                                "DataTime": "2026-07-01T06:00:00+08:00",
                                "ElementValue": [{"Temperature": "30"}],
                            }],
                        },
                        {
                            "ElementName": "相對濕度",
                            "Time": [{
                                "DataTime": "2026-07-01T06:00:00+08:00",
                                "ElementValue": [{"RelativeHumidity": "80"}],
                            }],
                        },
                    ],
                }]
            }]
        }
    }
    result = _forecast_rows(payload, "信義區")
    self.assertEqual(len(result), 1)
    self.assertEqual(result[0]["date"], "2026-07-01")
    self.assertEqual(result[0]["temperature_c"], 30.0)
    self.assertEqual(result[0]["relative_humidity_pct"], 80.0)
    self.assertGreater(result[0]["thi"], 72)
    self.assertEqual(_forecast_rows(payload, "非本站鄉鎮"), [])

  def test_auth_token_is_redacted_from_request_errors(self):
    with patch.dict("os.environ", {"CWA_API_KEY": "test-token"}):
      message = _safe_error_message(
          Exception(
              "401 for https://example.test/?Authorization=test-token&x=1"
          )
      )
    self.assertNotIn("test-token", message)
    self.assertIn("[REDACTED]", message)

  def test_empty_forecast_cache_does_not_block_refresh(self):
    with (
        patch("backend.cwa_weather._read_cache", return_value={
            "payload": [],
            "stale": False,
        }),
        patch("backend.cwa_weather._api_key", return_value="test-token"),
        patch("backend.cwa_weather._fetch_json", return_value={"records": {}}) as fetch,
        patch("backend.cwa_weather._write_cache"),
    ):
      result = _load_or_fetch(
          "forecast",
          "dataset",
          {},
          6,
          lambda _payload: [{"date": "2026-12-07"}],
      )
    fetch.assert_called_once()
    self.assertEqual(result["data"], [{"date": "2026-12-07"}])
    self.assertFalse(result["stale"])

  def test_county_week_forecast_uses_period_duration_weighting(self):
    payload = {
        "records": {
            "Locations": [{
                "Location": [{
                    "LocationName": "臺北市",
                    "WeatherElement": [
                        {
                            "ElementName": "平均溫度",
                            "Time": [
                                {
                                    "StartTime": "2026-12-06T06:00:00+08:00",
                                    "EndTime": "2026-12-06T12:00:00+08:00",
                                    "ElementValue": [{"Temperature": "30"}],
                                },
                                {
                                    "StartTime": "2026-12-06T12:00:00+08:00",
                                    "EndTime": "2026-12-07T00:00:00+08:00",
                                    "ElementValue": [{"Temperature": "20"}],
                                },
                                {
                                    "StartTime": "2026-12-07T00:00:00+08:00",
                                    "EndTime": "2026-12-07T06:00:00+08:00",
                                    "ElementValue": [{"Temperature": "10"}],
                                },
                            ],
                        },
                        {
                            "ElementName": "平均相對濕度",
                            "Time": [
                                {
                                    "StartTime": "2026-12-06T06:00:00+08:00",
                                    "EndTime": "2026-12-06T12:00:00+08:00",
                                    "ElementValue": [{"RelativeHumidity": "60"}],
                                },
                                {
                                    "StartTime": "2026-12-06T12:00:00+08:00",
                                    "EndTime": "2026-12-07T00:00:00+08:00",
                                    "ElementValue": [{"RelativeHumidity": "90"}],
                                },
                                {
                                    "StartTime": "2026-12-07T00:00:00+08:00",
                                    "EndTime": "2026-12-07T06:00:00+08:00",
                                    "ElementValue": [{"RelativeHumidity": "100"}],
                                },
                            ],
                        },
                    ],
                }]
            }]
        }
    }
    rows = _forecast_rows(payload, "臺北市")
    self.assertEqual(len(rows), 2)
    self.assertAlmostEqual(rows[0]["temperature_c"], 23.333, places=2)
    self.assertAlmostEqual(rows[0]["relative_humidity_pct"], 80.0, places=1)
    self.assertEqual(rows[0]["coverage_hours"], 18.0)
    self.assertEqual(rows[1]["date"], "2026-12-07")
    self.assertEqual(rows[1]["coverage_hours"], 6.0)


if __name__ == "__main__":
  unittest.main()
