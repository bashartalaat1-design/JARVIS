import unittest

from fastapi import HTTPException

from jarvis.api import screen_control_api as api

EXPECTED_ROUTES = {
    "/api/screen/find",
    "/api/screen/click",
    "/api/screen/click/actions",
}


class StubActions:
    """Stands in for the real finder/clicker so no test reads a window."""

    def __init__(self, result=None):
        self.result = result or {
            "status": "ok",
            "action": "screen.click",
            "window_title": "Word",
            "reason": "",
            "message": "",
            "detail": {"matched_name": "حفظ", "match_quality": "exact", "source": "uia"},
        }
        self.calls = []

    def find(self, text):
        self.calls.append(("find", text))
        return dict(self.result)

    def click(self, text, button="left", clicks=1):
        self.calls.append(("click", text, button, clicks))
        return dict(self.result)


class RouteShapeTests(unittest.TestCase):
    def test_the_router_exposes_both_routes(self):
        paths = {route.path for route in api.router.routes}
        self.assertEqual(EXPECTED_ROUTES - paths, set())

    def test_main_mounts_the_router_and_builds_the_actions(self):
        from pathlib import Path

        source = (Path(__file__).resolve().parents[1] / "backend" / "jarvis" / "main.py").read_text(encoding="utf-8-sig")
        self.assertIn("from jarvis.api.screen_control_api import router as screen_control_router", source)
        self.assertIn("app.include_router(screen_control_router)", source)
        self.assertIn("screen_controls = ControlActions(pc_input, audit=audit)", source)
        self.assertIn("if tool in SCREEN_TOOL_ACTIONS:", source)


class RouteBehaviourTests(unittest.TestCase):
    def setUp(self):
        self.stub = StubActions()
        self.original = api.control_actions
        api.control_actions = self.stub
        self.addCleanup(setattr, api, "control_actions", self.original)

    def test_find_passes_the_name(self):
        result = api.screen_find(text="حفظ")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(self.stub.calls, [("find", "حفظ")])

    def test_click_passes_the_name_button_and_count(self):
        api.screen_click(api.ControlClickRequest(name="حفظ", button="right", clicks=2))
        self.assertEqual(self.stub.calls, [("click", "حفظ", "right", 2)])

    def test_a_refusal_is_a_403(self):
        self.stub.result = {
            "status": "refused",
            "action": "screen.click",
            "reason": "secure_desktop",
            "message": "The secure desktop is in front.",
            "detail": {},
        }
        with self.assertRaises(HTTPException) as caught:
            api.screen_click(api.ControlClickRequest(name="حفظ"))
        self.assertEqual(caught.exception.status_code, 403)

    def test_a_missing_ocr_engine_is_a_409(self):
        self.stub.result = {
            "status": "ocr_unavailable",
            "action": "screen.click",
            "reason": "tesseract_binary_missing",
            "message": "No control matched, and the OCR fallback is not available.",
            "detail": {},
        }
        with self.assertRaises(HTTPException) as caught:
            api.screen_click(api.ControlClickRequest(name="حفظ"))
        self.assertEqual(caught.exception.status_code, 409)

    def test_the_actions_route_reads_the_tiers_from_the_boundary(self):
        payload = api.screen_click_actions()
        tiers = {row["action"]: row["tier"] for row in payload["actions"]}
        self.assertEqual(tiers["screen.find"], "auto")
        self.assertEqual(tiers["screen.click"], "auto")
        self.assertFalse(payload["confirmation_required"])


if __name__ == "__main__":
    unittest.main()
