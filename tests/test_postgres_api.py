import asyncio
import unittest
from datetime import date
from unittest.mock import patch

from backend.database import DatabaseUnavailable
from backend.main import (
    database_unavailable_handler,
    get_audit_records,
    get_audit_summary,
    get_thi_step4,
)


class PostgresApiTests(unittest.TestCase):
  def test_audit_summary_reads_latest_compact_row(self):
    row = {
        "comfort_threshold": "THI < 68",
        "core_250d_coverage": {"core_cows": 20},
        "fit_status_distribution": {"OK": 100},
    }
    with patch("backend.main.query_one", return_value=row) as query:
      result = get_audit_summary()

    self.assertTrue(result["available"])
    self.assertEqual(result["core_250d_coverage"]["core_cows"], 20)
    self.assertIn("WHERE key = %s", query.call_args.args[0])

  def test_audit_records_applies_filters_and_pagination(self):
    count = {"total": 205}
    items = [{"cow_id": "11232", "is_core_250d": True}]
    with (
        patch("backend.main.query_one", return_value=count),
        patch("backend.main.query_all", return_value=items) as query,
    ):
      result = get_audit_records(
          cow_id="11232",
          segment_id="2",
          start_date=date(2026, 1, 1),
          end_date=date(2026, 2, 1),
          core_only=True,
          fit_status="WARN",
          page=2,
          limit=50,
      )

    self.assertEqual(result, {
        "items": items,
        "total": 205,
        "page": 2,
        "limit": 50,
    })
    sql, params = query.call_args.args
    self.assertIn("r.segment_id = %s", sql)
    self.assertIn("c.is_core_250d = TRUE", sql)
    self.assertEqual(params[-2:], (50, 50))

  def test_step4_returns_three_best_cohorts_and_exploratory_flag(self):
    rows = [
        {
            "cohort": cohort,
            "metric": "thi_mean",
            "lag_days": 1,
            "n": 123,
            "pearson_r": -0.2,
            "linear_slope": -0.1,
            "r2_linear": 0.04,
            "exclusion_notes": {
                "cohort": cohort,
                "excluded_cows": ["11232"],
            },
        }
        for cohort in ("cleaned_all", "core_herd", "legacy")
    ]
    with patch("backend.main.query_all", return_value=rows):
      result = get_thi_step4()

    self.assertTrue(result["exploratory_only"])
    self.assertEqual(set(result["best_correlations"]), {
        "legacy", "cleaned_all", "core_herd",
    })
    self.assertEqual(result["exclusion_impact"]["excluded_cows"], ["11232"])

  def test_database_failure_has_nonempty_json_503(self):
    response = asyncio.run(database_unavailable_handler(
        None,
        DatabaseUnavailable("database offline"),
    ))

    self.assertEqual(response.status_code, 503)
    self.assertIn(b"database offline", response.body)


if __name__ == "__main__":
  unittest.main()
