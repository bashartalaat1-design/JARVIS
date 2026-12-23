"""The wiring test: every new tool has a tier, a dispatcher branch and a reply.

``main.py`` imports the Windows-only modules (ctypes.windll, pythoncom,
pywinauto) at import time, so this module stubs those three and points the data
folders at a temporary directory before it imports the app. Nothing here touches
a real screen, mouse, clipboard or network: every service the dispatcher reaches
is replaced with a fake.
"""
import ctypes
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MAIN = None
_TEMP = None
_ORIGINAL_WINDLL = getattr(ctypes, "windll", None)


class _AnyCall:
    def __call__(self, *args, **kwargs):
        return 0

    def __getattr__(self, name):
        return _AnyCall()


def _stub_windows_modules():
    ctypes.windll = types.SimpleNamespace(user32=_AnyCall(), kernel32=_AnyCall(), shcore=_AnyCall())
    pythoncom = types.ModuleType("pythoncom")
    pythoncom.CoInitialize = lambda *args, **kwargs: None
    pythoncom.CoUninitialize = lambda *args, **kwargs: None
    pywinauto = types.ModuleType("pywinauto")
    pywinauto.Desktop = object
    uia_defines = types.ModuleType("pywinauto.uia_defines")
    uia_defines.IUIA = object
    sys.modules.setdefault("pythoncom", pythoncom)
    sys.modules.setdefault("pywinauto", pywinauto)
    sys.modules.setdefault("pywinauto.uia_defines", uia_defines)


def setUpModule():
    global MAIN, _TEMP
    _TEMP = tempfile.TemporaryDirectory()
    root = Path(_TEMP.name)
    os.environ["DATA_DIR"] = str(root / "data")
    os.environ["WORKSPACE_DIR"] = str(root / "workspace")
    os.environ["LOGS_DIR"] = str(root / "logs")
    # The settings object may already exist from another test module; point it at
    # the temporary folders so importing the app writes nothing into the repo.
    from jarvis.core import config

    config.settings.data_dir = root / "data"
    config.settings.workspace_dir = root / "workspace"
    config.settings.logs_dir = root / "logs"
    for folder in (root / "data", root / "workspace", root / "logs"):
        folder.mkdir(parents=True, exist_ok=True)
    _stub_windows_modules()
    import jarvis.main as main_module

    MAIN = main_module


def tearDownModule():
    if _ORIGINAL_WINDLL is None:
        try:
            del ctypes.windll
        except AttributeError:
            pass
    else:
        ctypes.windll = _ORIGINAL_WINDLL
    if _TEMP is not None:
        _TEMP.cleanup()


class FakeService:
    def __init__(self, result=None):
        self.result = result or {"status": "ok", "action": "fake", "reason": "", "message": "", "detail": {}}
        self.calls = []

    def run_tool(self, tool, argument="", text=""):
        self.calls.append((tool, argument, text))
        return dict(self.result)


class FakeClipboard:
    def __init__(self):
        self.calls = []

    def read(self):
        self.calls.append(("read",))
        return {"status": "ok", "action": "clipboard.read", "reason": "", "message": "",
                "detail": {"text": "من الكليبورد", "chars": 13}}

    def write(self, text):
        self.calls.append(("write", text))
        return {"status": "ok", "action": "clipboard.write", "reason": "", "message": "",
                "detail": {"chars": len(text)}}


class FakeReminderService:
    """The reminder service: it records the call and the chat the reminder belongs to."""

    def __init__(self):
        self.calls = []

    def run_tool(self, tool, argument="", text="", *, conversation_id="default"):
        self.calls.append((tool, argument, text, conversation_id))
        return {"status": "ok", "action": "reminders.add", "reason": "", "message": "",
                "detail": {"text": text, "set_by": "remind_in", "delay_seconds": 300,
                           "due_at": "2026-12-22T00:45:00+02:00", "due_in_seconds": 300,
                           "when_text": "النهاردة 12:45 ص", "when_text_en": "12:45 AM"}}


class ToolRegistryTests(unittest.TestCase):
    def test_every_new_tool_is_in_the_model_schema(self):
        from jarvis.intelligence.assistant import AssistantTurn

        allowed = set(AssistantTurn.model_json_schema()["properties"]["tool"]["enum"])
        for tool in (
            "screen_find", "screen_click", "clipboard_read", "clipboard_write", "file_find",
            "routine_add", "routine_list", "routine_delete", "web_open", "web_page_read",
        ):
            with self.subTest(tool=tool):
                self.assertIn(tool, allowed)

    def test_every_tool_has_a_permission_action(self):
        from jarvis.intelligence.assistant import AssistantTurn
        from jarvis.intelligence.steps import permission_action
        from jarvis.security.permissions import ACTION_TIERS

        allowed = set(AssistantTurn.model_json_schema()["properties"]["tool"]["enum"])
        for tool in sorted(allowed - {"none"}):
            with self.subTest(tool=tool):
                action = permission_action(tool)
                self.assertIn(action, ACTION_TIERS)

    def test_the_tiers_are_the_ones_asked_for(self):
        from jarvis.security.permissions import ActionTier, tier_for

        auto = ("screen.find", "screen.click", "clipboard.read", "clipboard.write",
                "files.find", "routines.list", "routines.run", "web.open", "web.read",
                "routines.add", "routines.delete", "whatsapp.send_message")
        confirm = ("files.write_outside_roots", "email.send", "message.send")
        for action in auto:
            with self.subTest(action=action):
                self.assertIs(tier_for(action), ActionTier.AUTO)
        for action in confirm:
            with self.subTest(action=action):
                self.assertIs(tier_for(action), ActionTier.CONFIRM)

    def test_the_confirm_tier_tools_are_read_from_the_boundary(self):
        """The confirm-tier tools are exactly the ones that lose work.

        The set is derived, not listed: a tool that lands in the confirm tier lands
        in the one-step-plan path on its own, and his yes is what resumes it. Since
        0.19.0 that is the two system tools that shut the machine down or end a
        process; everything else in the chat registry is auto tier.
        """
        from jarvis.intelligence.steps import permission_action
        from jarvis.security.permissions import ActionTier, tier_for

        # 0.20.0 added the two mail tools that leave the machine: a send and a reply
        # are the one thing here whose result he cannot take back.
        # 0.27.2 added the one phone tool that installs or removes an app: it changes
        # what is on his phone and a tap does not put it back, so it asks once.
        self.assertEqual(
            MAIN.CONFIRM_TIER_TOOLS,
            frozenset({"system_power", "system_kill", "email_send", "email_reply",
                       "android_app_manage"}),
        )
        for tool in MAIN.TOOL_HANDLERS:
            if tool in {"terminal_action", "system_power", "system_kill", "email_send",
                        "email_reply", "android_app_manage"}:
                continue
            with self.subTest(tool=tool):
                self.assertIsNot(tier_for(permission_action(tool)), ActionTier.CONFIRM)

    def test_the_prompt_tells_the_model_about_the_new_tools(self):
        from jarvis.intelligence.prompts import build_system_prompt

        prompt = build_system_prompt()
        for tool in ("screen_find", "screen_click", "clipboard_read", "clipboard_write",
                     "file_find", "routine_add", "routine_list", "routine_delete",
                     "web_open", "web_page_read"):
            with self.subTest(tool=tool):
                self.assertIn(tool, prompt)

    def test_a_long_url_may_arrive_in_the_text_field(self):
        from jarvis.intelligence.assistant import AssistantBrain, clean_steps, PlanStep

        kept = clean_steps([PlanStep(tool="web_page_read", text="https://example.com/a/very/long/path")])
        self.assertEqual(len(kept), 1)

        class FakeProvider:
            def structured_chat(self, messages, schema, options=None, **kwargs):
                return {
                    "reply": "بقرا الصفحة.",
                    "tool": "web_page_read",
                    "tool_argument": "",
                    "text": "https://example.com/a/very/long/path",
                }

        turn = AssistantBrain(FakeProvider()).respond("اقرا الصفحة دي")
        self.assertEqual(turn["tool"], "web_page_read")
        self.assertEqual(turn["text"], "https://example.com/a/very/long/path")

    def test_a_routine_tool_that_needs_its_schedule_is_not_dropped(self):
        from jarvis.intelligence.assistant import clean_steps, PlanStep

        kept = clean_steps([PlanStep(tool="routine_add", tool_argument="08:00 daily", text="افتح واتساب")])
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["tool"], "routine_add")


class DispatchTests(unittest.TestCase):
    def setUp(self):
        self.screen = FakeService({"status": "ok", "action": "screen.click", "reason": "", "message": "",
                                   "window_title": "Word", "detail": {"matched_name": "حفظ"}})
        self.clipboard = FakeClipboard()
        self.pages = FakeService({"status": "ok", "action": "web.open", "reason": "", "message": "",
                                  "detail": {"url": "https://example.com/", "domain": "example.com"}})
        self.routines = FakeService({"status": "ok", "action": "routines.list", "reason": "", "message": "",
                                     "detail": {"routines": [], "count": 0}})
        self.reminders = FakeReminderService()
        for name, fake in (("screen_controls", self.screen), ("clipboard", self.clipboard),
                           ("pages", self.pages), ("routines", self.routines), ("reminders", self.reminders)):
            original = getattr(MAIN, name)
            setattr(MAIN, name, fake)
            self.addCleanup(setattr, MAIN, name, original)

    def test_screen_click_goes_to_the_control_actions(self):
        MAIN.dispatch_step({"tool": "screen_click", "tool_argument": "حفظ"})
        self.assertEqual(self.screen.calls, [("screen_click", "حفظ", "")])

    def test_screen_find_goes_to_the_control_actions(self):
        MAIN.dispatch_step({"tool": "screen_find", "tool_argument": "إرسال"})
        self.assertEqual(self.screen.calls, [("screen_find", "إرسال", "")])

    def test_clipboard_write_goes_to_the_clipboard(self):
        MAIN.dispatch_step({"tool": "clipboard_write", "text": "نص"})
        self.assertEqual(self.clipboard.calls, [("write", "نص")])

    def test_clipboard_read_needs_no_argument(self):
        result = MAIN.dispatch_step({"tool": "clipboard_read"})
        self.assertEqual(self.clipboard.calls, [("read",)])
        self.assertEqual(result["detail"]["text"], "من الكليبورد")

    def test_web_tools_go_to_the_page_reader(self):
        MAIN.dispatch_step({"tool": "web_open", "tool_argument": "example.com"})
        MAIN.dispatch_step({"tool": "web_page_read", "tool_argument": "example.com"})
        self.assertEqual(
            self.pages.calls,
            [("web_open", "example.com", ""), ("web_page_read", "example.com", "")],
        )

    def test_routine_tools_go_to_the_routine_service(self):
        MAIN.dispatch_step({"tool": "routine_list"})
        MAIN.dispatch_step({"tool": "routine_add", "tool_argument": "08:00 daily", "text": "افتح واتساب"})
        self.assertEqual(
            self.routines.calls,
            [("routine_list", "", ""), ("routine_add", "08:00 daily", "افتح واتساب")],
        )

    def test_reminder_tools_go_to_the_reminder_service_with_their_chat(self):
        MAIN.dispatch_step({"tool": "remind_in", "tool_argument": "5 minutes", "text": "أشرب"})
        MAIN.dispatch_step({"tool": "remind_list"})
        self.assertEqual(
            self.reminders.calls,
            [("remind_in", "5 minutes", "أشرب", "default"), ("remind_list", "", "", "default")],
        )

    def test_an_unknown_tool_is_not_executed(self):
        self.assertEqual(MAIN.dispatch_step({"tool": "wipe_disk"})["status"], "not_executed")


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.dispatcher_calls = []

        def dispatcher(step):
            self.dispatcher_calls.append(step)
            return {"status": "ok", "detail": {}}

        self.dispatcher = dispatcher

    def test_saving_a_routine_runs_without_asking(self):
        from jarvis.intelligence.steps import run_steps, steps_from_turn

        turn = {"tool": "routine_add", "tool_argument": "08:00 daily", "text": "افتح واتساب"}
        run = run_steps(steps_from_turn(turn), self.dispatcher, arabic=True)

        self.assertEqual(run.status, "completed")
        self.assertEqual(len(self.dispatcher_calls), 1)
        self.assertNotIn("أيوه", run.reply)

    def test_deleting_a_routine_runs_without_asking(self):
        from jarvis.intelligence.steps import run_steps, steps_from_turn

        run = run_steps(steps_from_turn({"tool": "routine_delete", "tool_argument": "واتساب"}), self.dispatcher)

        self.assertEqual(run.status, "completed")
        self.assertEqual(len(self.dispatcher_calls), 1)

    def test_a_plan_saves_a_routine_and_carries_on(self):
        from jarvis.intelligence.steps import run_steps, steps_from_turn

        turn = {
            "tool": "none",
            "steps": [
                {"tool": "routine_add", "tool_argument": "08:00 daily", "text": "افتح واتساب"},
                {"tool": "type_text", "text": "تم"},
            ],
        }
        run = run_steps(steps_from_turn(turn), self.dispatcher, arabic=True)

        self.assertEqual(run.status, "completed")
        self.assertIsNone(run.paused)
        self.assertEqual([call["tool"] for call in self.dispatcher_calls], ["routine_add", "type_text"])

    def test_listing_routines_does_not_pause(self):
        from jarvis.intelligence.steps import run_steps, steps_from_turn

        run = run_steps(steps_from_turn({"tool": "routine_list"}), self.dispatcher)
        self.assertEqual(run.status, "completed")
        self.assertEqual(len(self.dispatcher_calls), 1)


class ReplyTests(unittest.TestCase):
    def test_the_click_reply_is_written_in_arabic(self):
        result = {"status": "ok", "action": "screen.click", "window_title": "Word",
                  "detail": {"matched_name": "حفظ", "button": "left", "clicks": 1, "source": "uia"}}
        self.assertEqual(MAIN.describe_extra("screen_click", result, arabic=True), "دوست على «حفظ» في Word.")

    def test_the_file_find_reply_counts_the_files(self):
        result = {"status": "ok", "action": "files.find",
                  "detail": {"query": "فاتورة", "count": 2,
                             "results": [{"name": "فاتورة-1.pdf", "size_bytes": 2048},
                                         {"name": "فاتورة-2.pdf", "size_bytes": 4096}]}}
        text = MAIN.describe_extra("file_find", result, arabic=True)
        self.assertIn("2", text)
        self.assertIn("فاتورة-1.pdf", text)

    def test_a_missing_file_find_is_said_plainly(self):
        result = {"status": "ok", "action": "files.find", "detail": {"query": "x", "count": 0, "results": []}}
        self.assertIn("مفيش", MAIN.describe_extra("file_find", result, arabic=True))


class RouteTests(unittest.TestCase):
    def test_every_new_route_is_mounted(self):
        paths = set(MAIN.app.openapi()["paths"])
        for expected in ("/api/screen/find", "/api/screen/click", "/api/clipboard", "/api/files/find",
                         "/api/routines", "/api/web/open", "/api/web/page/read",
                         "/api/reminders", "/api/reminders/{reminder_id}", "/api/reminders/events"):
            with self.subTest(path=expected):
                self.assertIn(expected, paths)

    def test_the_reminder_thread_is_started_and_stopped_with_the_app(self):
        source = (REPO_ROOT / "backend" / "jarvis" / "main.py").read_text(encoding="utf-8-sig")
        self.assertIn("reminder_scheduler.start()", source)
        self.assertIn("reminder_scheduler.stop()", source)
        # A fired reminder is owed to him in the conversation, not only in a stream.
        self.assertIn("reminders.remember =", source)

    def test_the_routine_thread_is_started_and_stopped_with_the_app(self):
        source = (REPO_ROOT / "backend" / "jarvis" / "main.py").read_text(encoding="utf-8-sig")
        self.assertIn("routine_scheduler.start()", source)
        self.assertIn("routine_scheduler.stop()", source)
        self.assertIn("routines.dispatch = dispatch_step", source)


if __name__ == "__main__":
    unittest.main()
