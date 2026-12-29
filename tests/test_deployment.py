import unittest
from pathlib import Path

from fastapi.staticfiles import StaticFiles
from starlette.routing import Mount

from backend.main import (
    CHART_DIR,
    FRONTEND_DIR,
    REPORT_DIR,
    app,
    health_check,
)


class DeploymentTests(unittest.TestCase):
  def test_health_check_is_independent_of_data_files(self):
    self.assertEqual(health_check(), {"status": "ok"})

  def test_frontend_and_reports_are_mounted_as_static_files(self):
    mounts = {
        route.path: route
        for route in app.routes
        if isinstance(route, Mount)
    }

    self.assertIn("/static", mounts)
    self.assertIsInstance(mounts["/static"].app, StaticFiles)
    self.assertEqual(
        Path(mounts["/static"].app.directory),
        FRONTEND_DIR,
    )
    self.assertIn("/reports", mounts)
    self.assertIsInstance(mounts["/reports"].app, StaticFiles)
    self.assertEqual(
        Path(mounts["/reports"].app.directory),
        REPORT_DIR,
    )
    if CHART_DIR.is_dir():
      self.assertIn("/charts", mounts)

  def test_frontend_mount_is_registered_only_once(self):
    static_mounts = [
        route
        for route in app.routes
        if isinstance(route, Mount) and route.path == "/static"
    ]
    self.assertEqual(len(static_mounts), 1)


if __name__ == "__main__":
  unittest.main()
