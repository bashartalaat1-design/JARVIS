import unittest
from pathlib import Path

from fastapi import HTTPException
from pydantic import ValidationError

from jarvis.api import desktop_input_api as api
from jarvis.screen.input import MAX_TEXT_LENGTH

REPO_ROOT = Path(__file__).resolve().parents[1]

EXPECTED_ROUTES = {
    "/api/desktop/input/pointer",
    "/api/desktop/input/type",
    "/api/desktop/input/click",
    "/api/desktop/input/keys",
    "/api/desktop/input/scroll",
    "/api/desktop/input/drag",
    "/api/desktop/input/actions",
}


class StubController:
    """Stands in for the real controller so no test ever types on the machine."""

    def __init__(self, result=None):
        self.result = result or {
            "status": "ok",
            "action": "input.type",
            "window_title": "Notepad",
            "reason": "",
            "message": "",
            "detail": {"chars": 5},
        }
        self.calls = []

    def _reply(self):
        return dict(self.result)

    def type_text(self, text):
        self.calls.append(("type_text", text))
        return self._reply()

    def click(self, x, y, button="left", clicks=1):
        self.calls.append(("click", x, y, button, clicks))
        return self._reply()

    def press_keys(self, combo):
        self.calls.append(("press_keys", combo))
        return self._reply()

    def scroll(self, amount):
        self.calls.append(("scroll", amount))
        return self._reply()

    def drag(self, x1, y1, x2, y2, button="left", duration_ms=400):
        self.calls.append(("drag", x1, y1, x2, y2, button, duration_ms))
        return self._reply()

    def pointer(self):
        self.calls.append(("pointer",))
        return self._reply()


class RouteShapeTests(unittest.TestCase):
    def test_router_exposes_every_input_route(self):
        paths = {route.path for route in api.router.routes}
        self.assertEqual(EXPECTED_ROUTES - paths, set())

    def test_main_still_mounts_the_router(self):
        source = (REPO_ROOT / "backend" / "jarvis" / "main.py").read_text(encoding="utf-8-sig")
        self.assertIn("from jarvis.api.desktop_input_api import router as desktop_input_router", source)
        self.assertIn("app.include_router(desktop_input_router)", source)

    def test_main_dispatches_the_input_tools_from_chat(self):
        source = (REPO_ROOT / "backend" / "jarvis" / "main.py").read_text(encoding="utf-8-sig")
        self.assertIn("pc_input = InputController(audit=audit)", source)
        self.assertIn("elif tool in TOOL_ACTIONS:", source)
        self.assertIn("run_input_tool", source)


class RouteBehaviourTests(unittest.TestCase):
    def setUp(self):
        self.stub = StubController()
        self.original = api.pc_input
        api.pc_input = self.stub
        self.addCleanup(setattr, api, "pc_input", self.original)

    def test_type_route_runs_and_returns_the_result(self):
        result = api.input_type(api.TypeRequest(text="hello"))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(self.stub.calls, [("type_text", "hello")])

    def test_click_route_passes_the_point_and_the_button(self):
        api.input_click(api.ClickRequest(x=120, y=450, button="right", clicks=2))
        self.assertEqual(self.stub.calls, [("click", 120, 450, "right", 2)])

    def test_keys_route_passes_the_combo(self):
        api.input_keys(api.KeysRequest(combo="ctrl+s"))
        self.assertEqual(self.stub.calls, [("press_keys", "ctrl+s")])

    def test_scroll_route_passes_the_notches(self):
        api.input_scroll(api.ScrollRequest(amount=-3))
        self.assertEqual(self.stub.calls, [("scroll", -3)])

    def test_drag_route_passes_both_points(self):
        api.input_drag(api.DragRequest(x1=1, y1=2, x2=300, y2=400, duration_ms=300))
        self.assertEqual(self.stub.calls, [("drag", 1, 2, 300, 400, "left", 300)])

    def test_pointer_route_needs_no_body(self):
        api.input_pointer()
        self.assertEqual(self.stub.calls, [("pointer",)])

    def test_a_refusal_is_a_403(self):
        self.stub.result = {"status": "refused", "action": "input.type", "reason": "secure_desktop",
                            "message": "The secure desktop is in front.", "detail": {}}
        with self.assertRaises(HTTPException) as caught:
            api.input_type(api.TypeRequest(text="hello"))
        self.assertEqual(caught.exception.status_code, 403)

    def test_a_failure_is_a_409(self):
        self.stub.result = {"status": "failed", "action": "input.type", "reason": "unavailable",
                            "message": "SendInput refused.", "detail": {}}
        with self.assertRaises(HTTPException) as caught:
            api.input_type(api.TypeRequest(text="hello"))
        self.assertEqual(caught.exception.status_code, 409)

    def test_text_over_the_cap_is_rejected_before_anything_runs(self):
        with self.assertRaises(ValidationError):
            api.TypeRequest(text="x" * (MAX_TEXT_LENGTH + 1))
        self.assertEqual(self.stub.calls, [])

    def test_a_scroll_beyond_the_cap_is_rejected(self):
        with self.assertRaises(ValidationError):
            api.ScrollRequest(amount=41)


class RouteInfoTests(unittest.TestCase):
    def test_actions_route_reports_tiers_and_limits(self):
        payload = api.input_actions()
        actions = {row["action"]: row["tier"] for row in payload["actions"]}
        self.assertEqual(actions["input.type"], "auto")
        self.assertEqual(actions["input.click"], "auto")
        self.assertFalse(payload["confirmation_required"])
        self.assertEqual(payload["limits"]["max_text_length"], MAX_TEXT_LENGTH)


if __name__ == "__main__":
    unittest.main()
