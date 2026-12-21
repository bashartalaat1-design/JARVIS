import unittest
from pathlib import Path

from jarvis.api.desktop_actions_api import router

REPO_ROOT = Path(__file__).resolve().parents[1]

EXPECTED_ROUTES = {
    "/api/files/actions/operations",
    "/api/files/actions/history",
    "/api/files/actions/run",
    "/api/files/actions/preview",
    "/api/files/actions/execute",
    "/api/files/actions/cancel",
    "/api/files/actions/undo/{entry_id}",
    "/api/browser/status",
    "/api/browser/open",
    "/api/browser/search",
    "/api/browser/read",
    "/api/browser/command",
}


class DesktopActionsApiTests(unittest.TestCase):
    def test_router_exposes_every_route(self):
        paths = {route.path for route in router.routes}
        self.assertEqual(EXPECTED_ROUTES - paths, set())

    def test_main_still_mounts_the_router(self):
        """A second zip that overwrites main.py must not silently drop these endpoints."""
        source = (REPO_ROOT / "backend" / "jarvis" / "main.py").read_text(encoding="utf-8-sig")
        self.assertIn(
            "from jarvis.api.desktop_actions_api import router as desktop_actions_router",
            source,
        )
        self.assertIn("app.include_router(desktop_actions_router)", source)


if __name__ == "__main__":
    unittest.main()
