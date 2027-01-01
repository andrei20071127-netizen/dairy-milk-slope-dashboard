import unittest
from unittest.mock import patch

from backend.main import (
    ANALYSIS_END,
    ANALYSIS_START,
    _cached_yield_residuals,
    get_yield_residuals,
)


class YieldResidualRouteTests(unittest.TestCase):
  def setUp(self):
    _cached_yield_residuals.cache_clear()

  def tearDown(self):
    _cached_yield_residuals.cache_clear()

  def test_analysis_result_is_cached_between_requests(self):
    result = {"available": True, "records": [{"cow_id": "123"}]}
    with patch(
        "backend.main.analyze_current_yield_residuals",
        return_value=result,
    ) as analyze:
      first = get_yield_residuals()
      second = get_yield_residuals()

    self.assertEqual(first, second)
    self.assertIs(first["records"], result["records"])
    analyze.assert_called_once_with()

  def test_failure_returns_logged_degraded_payload_with_period(self):
    with (
        patch(
            "backend.main.analyze_current_yield_residuals",
            side_effect=RuntimeError("private details"),
        ),
        patch("backend.main.logger.exception") as log_exception,
    ):
      result = get_yield_residuals()

    self.assertFalse(result["available"])
    self.assertEqual(result["training_cows"], [])
    self.assertEqual(result["records"], [])
    self.assertTrue(result["error"])
    self.assertEqual(result["analysis_period"], {
        "start": ANALYSIS_START.strftime("%Y-%m-%d"),
        "end": ANALYSIS_END.strftime("%Y-%m-%d"),
    })
    log_exception.assert_called_once()

  def test_unavailable_analysis_is_retried_instead_of_cached(self):
    result = {"available": False, "reason": "missing DHI", "records": []}
    with patch(
        "backend.main.analyze_current_yield_residuals",
        return_value=result,
    ) as analyze:
      get_yield_residuals()
      get_yield_residuals()

    self.assertEqual(analyze.call_count, 2)


if __name__ == "__main__":
  unittest.main()
