"""Every advertised tool has a handler, and none of them answers "not wired".

``assistant.ToolName`` is the list the model may choose from. ``main.TOOL_HANDLERS``
is the list that answers it. This module walks the first and fails when the second
is missing a row, then runs every advertised tool through the real dispatcher with
the services replaced by fakes and fails if any of them comes back ``not_executed``.

That is the regression this file exists for: seven tools were in the schema and in
the prompt while the chat route had no branch for them, so the model picked one and
the user was told the tool "is in the panel below and not wired to chat yet".

``main.py`` imports the Windows-only modules (ctypes.windll, pythoncom,
pywinauto) at import time, so this module stubs those three and points the data
folders at a temporary directory before it imports the app. Nothing here touches a
real screen, mouse, clipboard, browser or network.
"""
import atexit
import ctypes
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from typing import get_args

REPO_ROOT = Path(__file__).resolve().parents[1]
MAIN = None
_ROOT = Path(tempfile.mkdtemp(prefix="jarvis-tool-wiring-"))
_ORIGINAL_WINDLL = getattr(ctypes, "windll", None)
# The folder is left for any later module that reuses the imported app, and removed
# when the interpreter exits.
atexit.register(shutil.rmtree, _ROOT, True)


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
    global MAIN
    _stub_windows_modules()
    if "jarvis.main" in sys.modules:
        # Another test module already built the app; use that one.
        MAIN = sys.modules["jarvis.main"]
        return
    for key, folder in (
        ("DATA_DIR", "data"),
        ("WORKSPACE_DIR", "workspace"),
        ("LOGS_DIR", "logs"),
    ):
        os.environ[key] = str(_ROOT / folder)
    from jarvis.core import config

    config.settings.data_dir = _ROOT / "data"
    config.settings.workspace_dir = _ROOT / "workspace"
    config.settings.logs_dir = _ROOT / "logs"
    for folder in (_ROOT / "data", _ROOT / "workspace", _ROOT / "logs"):
        folder.mkdir(parents=True, exist_ok=True)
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


# --------------------------------------------------------------------------- fakes
class FakeToolService:
    """A service that runs a tool by name and records the call."""

    def __init__(self, result):
        self.result = result
        self.calls = []

    def run_tool(self, tool, argument="", text="", *extra):
        self.calls.append((tool, argument, text, *extra))
        return dict(self.result)


class FakeReminders:
    """The reminder service, without a clock: the wiring is what is under test."""

    def __init__(self, result=None):
        self.result = result or {
            "status": "ok",
            "action": "reminders.add",
            "reason": "",
            "message": "",
            "detail": {
                "id": "r1",
                "text": "أشرب",
                "due_at": "2026-12-22T00:45:00+02:00",
                "due_in_seconds": 300,
                "delay_seconds": 300,
                "set_by": "remind_in",
                "when_text": "النهاردة 12:45 ص",
                "when_text_en": "12:45 AM",
            },
        }
        self.calls = []

    def run_tool(self, tool, argument="", text="", *, conversation_id="default"):
        self.calls.append((tool, argument, text, conversation_id))
        return dict(self.result)


class FakeClipboard:
    def read(self):
        return {"status": "ok", "action": "clipboard.read", "reason": "", "message": "",
                "detail": {"text": "من الكليبورد", "chars": 13}}

    def write(self, text):
        return {"status": "ok", "action": "clipboard.write", "reason": "", "message": "",
                "detail": {"chars": len(text)}}


class FakeWebSearch:
    def __init__(self, results=None, error=None):
        self.results = results if results is not None else [
            {"title": "سعر الدولار", "url": "https://example.com/usd", "snippet": "الدولار بكام"},
        ]
        self.error = error
        self.calls = []

    def search(self, query, limit=8):
        self.calls.append(("search", query, limit))
        if self.error is not None:
            raise self.error
        return list(self.results)

    def search_plan(self, query, limit=5):
        """The same two queries the real service builds, with the same filter."""
        from jarvis.intelligence import search_query

        self.calls.append(("search_plan", query, limit))
        if self.error is not None:
            raise self.error
        plan = search_query.build(query)
        return plan, search_query.rank(list(self.results), plan.all_terms)

    def research(self, query, provider, source_limit=3):
        self.calls.append(("research", query, source_limit))
        if self.error is not None:
            raise self.error
        return {
            "answer": "الدولار بيساوي كذا [1].",
            "sources": [{"id": "1", "title": "سعر الدولار", "url": "https://example.com/usd",
                         "domain": "example.com"}],
            "query": query,
            "queries": [query],
            "query_line": f"بحثت بـ: {query}",
            "source_count": 1,
            "results": list(self.results),
            "degraded": False,
            "summary_error": "",
            "suggestions": {},
        }


class FakeFileIntelligence:
    def __init__(self, results=None, names=None):
        self.results = results if results is not None else [
            {"root_id": "r1", "root_label": "Downloads", "relative_path": "فواتير/فاتورة-1.pdf",
             "name": "فاتورة-1.pdf", "match": "filename", "excerpt": ""},
        ]
        self.names = names or {"results": [], "count": 0}
        self.calls = []

    def list_roots(self):
        return [{"root_id": "r1", "path": "/tmp/jarvis-root", "label": "Downloads", "is_builtin": False}]

    def search(self, query, root_id=None, limit=30):
        self.calls.append(("search", query))
        return list(self.results)

    def find_by_name(self, fragment, root_id=None, limit=20):
        self.calls.append(("find_by_name", fragment))
        return dict(self.names)

    def read_file(self, root_id, relative_path, max_chars=30_000):
        self.calls.append(("read_file", root_id, relative_path))
        return {
            "root_id": root_id,
            "root_label": "Downloads",
            "relative_path": relative_path,
            "name": Path(relative_path).name,
            "content": "أول سطر من الملف\nوتاني سطر",
            "truncated": False,
            "metadata": {"format": "pdf", "size_bytes": 4096},
            "read_only": True,
        }


class FakeVision:
    model = "moondream:1.8b"

    def __init__(self, error=None):
        self.error = error
        self.calls = []

    def analyze(self, image_base64, question):
        self.calls.append((len(image_base64), question))
        if self.error is not None:
            raise self.error
        return {"analysis": "نافذة وورد مفتوحة على مستند.", "model": self.model,
                "dimensions": {"width": 1600, "height": 1000}, "local_only": True, "read_only": True}


class FakeTerminal:
    ACTIONS = ("python_version", "node_version", "git_version", "current_directory",
               "list_workspace", "open_notepad", "open_calculator", "open_explorer", "open_browser")

    def __init__(self):
        self.calls = []
        self.pending = {}

    def actions(self):
        return [{"action": name, "title": name, "requires_approval": True} for name in self.ACTIONS]

    def preview(self, action):
        self.calls.append(("preview", action))
        if action not in self.ACTIONS:
            raise ValueError("This action is not in the safe allowlist.")
        preview_id = f"preview-{action}"
        self.pending[preview_id] = action
        return {
            "preview_id": preview_id,
            "action": action,
            "title": "Check Python version",
            "description": "Run a fixed version check.",
            "category": "diagnostic",
            "command_preview": '"C:\\Python\\python.exe" --version',
            "requires_confirmation": True,
            "expires_in_seconds": 90,
        }

    def pending_action(self, preview_id):
        if preview_id not in self.pending:
            raise PermissionError("This preview is invalid, already used, or expired.")
        return self.pending[preview_id]

    def cancel_preview(self, preview_id):
        return self.pending.pop(preview_id, None) is not None

    def execute_preview(self, preview_id, confirmed):
        self.calls.append(("execute_preview", preview_id, confirmed))
        action = self.pending.pop(preview_id, None)
        if action is None:
            raise PermissionError("This preview is invalid, already used, or expired.")
        return {"action": action, "kind": "diagnostic", "exit_code": 0,
                "stdout": "Python 3.11.5", "stderr": "", "completed": True}


class FakeAppLauncher:
    def list_apps(self):
        return [{"name": "Notepad", "kind": "shortcut"}]

    def preview(self, name):
        return {"preview_id": "app-preview", "app": {"name": name, "kind": "shortcut"}}

    def execute(self, preview_id, confirmed=False):
        return {"preview_id": preview_id, "app": {"name": "Notepad", "kind": "shortcut"}}


class FakeAssistant:
    has_pending_confirmation = False

    def __init__(self):
        self.refuses_send = False

    def open_whatsapp(self):
        return {"reply": "واتساب مفتوح.", "action": "whatsapp.open", "status": "ok", "executed": True}

    def open_chat(self, chat):
        return {"reply": f"فتحت شات {chat}.", "action": "whatsapp.open_chat", "status": "ok", "executed": True}

    def read_messages(self, limit=10):
        return {"reply": "قريت آخر الرسايل.", "action": "whatsapp.read_messages", "status": "ok", "executed": True}

    def prepare_send(self, chat, text):
        # Sending is auto tier: the controller either sent it or refused before
        # typing anything. There is no armed token for the chat route to spend.
        if self.refuses_send:
            return {"reply": f"مبعتتش حاجة: مش عارف أتأكد إن شات {chat} هو اللي فتح.",
                    "action": "whatsapp.send_message", "status": "refused", "executed": False,
                    "detail": {"chat": chat, "reason": "chat_not_verified"}}
        return {"reply": f"اتبعتت لـ {chat}: «{text}».", "action": "whatsapp.send_message",
                "status": "sent", "executed": True, "detail": {"chat": chat, "chars": len(text)}}

    def confirm_send(self, token=None):
        return {"reply": "اتبعتت.", "action": "whatsapp.send_message", "status": "sent", "executed": True}

    def recent_notifications(self, limit=5):
        return {"reply": "مفيش إشعارات.", "action": "notifications.read", "status": "ok", "executed": False}

    def drop_pending(self):
        return None


class FakeState:
    def __init__(self):
        self.assistant = FakeAssistant()


class FakeLLM:
    model = "fake-model"

    def chat(self, prompt, history=None, max_tokens=180):
        return "إجابة قصيرة."


class FakeBrain:
    """The chat brain, answering with one fixed turn."""

    def __init__(self, turn):
        self.turn = turn
        self.calls = []

    def respond(self, message, history=None, **kwargs):
        self.calls.append(message)
        return dict(self.turn)


# --------------------------------------------------------------------------- fixtures
TURNS = {
    "open_app": {"tool_argument": "notepad"},
    "list_apps": {},
    "terminal_action": {"tool_argument": "python_version"},
    "web_search": {"tool_argument": "سعر الدولار"},
    "web_research": {"tool_argument": "سعر الدولار"},
    # The mail turns name an account that cannot exist, so the dispatcher and the
    # reply writer are both exercised without opening a mailbox or the network.
    "email_inbox": {"tool_argument": "nosuchaccount 3"},
    "email_search": {"tool_argument": "nosuchaccount: فاتورة"},
    "email_read": {"tool_argument": "nosuchaccount 4"},
    "email_status": {"tool_argument": "nosuchaccount"},
    "email_send": {"chat": "someone@example.com", "tool_argument": "الموضوع", "text": "النص"},
    "email_reply": {"tool_argument": "nosuchaccount 4", "text": "الرد"},
    # A named site with no browser installed on the test machine is a refusal, not
    # a launch: the test never opens a window on his desktop.
    "browser_session": {"tool_argument": ""},
    "history_search": {"tool_argument": "فاتورة"},
    # A real scene, built in the test's own data folder, never in his.
    "create_3d_scene": {"tool_argument": "الذرة"},
    "ui_control": {"tool_argument": "studio"},
    "file_search": {"tool_argument": "فاتورة"},
    "file_read": {"tool_argument": "/tmp/jarvis-root/فواتير/فاتورة-1.pdf"},
    "screen_capture": {},
    "screen_analyze": {"tool_argument": "إيه اللي على الشاشة"},
    "screen_elements": {},
    "notifications_recent": {},
    "whatsapp_open": {},
    "whatsapp_open_chat": {"chat": "أحمد"},
    "whatsapp_read_messages": {},
    "whatsapp_send_message": {"chat": "أحمد", "text": "أنا جاي"},
    "type_text": {"text": "مرحبا"},
    "press_keys": {"tool_argument": "ctrl+s"},
    "click_at": {"tool_argument": "10,20"},
    "scroll": {"tool_argument": "-3"},
    "drag": {"tool_argument": "1,2,3,4"},
    "cursor_position": {},
    "screen_find": {"tool_argument": "حفظ"},
    "screen_click": {"tool_argument": "حفظ"},
    "clipboard_read": {},
    "clipboard_write": {"text": "نص"},
    "file_find": {"tool_argument": "فاتورة"},
    "routine_add": {"tool_argument": "08:00 daily", "text": "افتح واتساب"},
    "routine_list": {},
    "routine_delete": {"tool_argument": "واتساب"},
    "remind_in": {"tool_argument": "5 minutes", "text": "أشرب"},
    "remind_at": {"tool_argument": "بكرة 9", "text": "أروح الجيم"},
    "remind_list": {},
    "remind_cancel": {"tool_argument": "أشرب"},
    "web_open": {"tool_argument": "example.com"},
    "web_page_read": {"tool_argument": "example.com"},
    "remember_preference": {"text": "من دلوقتي لو قلتلك افتح يوتيوب افتحه في كروم"},
    # A real file, built into the temporary data folder this module points the app
    # at, from three of his own sentences so nothing has to be invented.
    "create_presentation": {
        "text": "اعمل باور بوينت عن الشمس. الشمس مصدر طاقة. الطاقة دي نظيفة. ومتجددة كمان."
    },
    "create_document": {
        "text": "اعمل وورد عن التقرير الشهري. الأرقام طلعت أحسن. والتكاليف نزلت."
    },
    "create_spreadsheet": {
        "text": "اعمل اكسل عن المصاريف. الإيجار. الأكل. المواصلات."
    },
    # The machine: every one of these is a name from the fixed table. On a machine
    # that is not Windows each one answers with the reason, which is the behaviour
    # under test here - it never answers "not wired".
    "system_status": {"tool_argument": "battery"},
    "system_set": {"tool_argument": "volume 40"},
    "system_power": {"tool_argument": "restart"},
    "system_kill": {"tool_argument": "notepad"},
    # The television and the phone. Both services are replaced by fakes below, so
    # nothing here opens a socket or starts an adb process; what is under test is
    # that every advertised name reaches a handler and comes back with a sentence.
    "tv_status": {},
    "tv_power": {"tool_argument": "off"},
    "tv_volume": {"tool_argument": "20"},
    "tv_channel": {"tool_argument": "5"},
    "tv_app": {"tool_argument": "youtube"},
    "tv_input": {"tool_argument": "HDMI1"},
    "tv_key": {"tool_argument": "ok"},
    "tv_browse": {"tool_argument": "cats"},
    "tv_pair": {"tool_argument": "192.168.1.20"},
    "tv_check": {},
    "android_status": {},
    "android_pair": {"tool_argument": "192.168.1.5 37000 123456"},
    "android_connect": {"tool_argument": "41235"},
    "android_app": {"tool_argument": "whatsapp"},
    "android_input": {"tool_argument": "tap 500 800"},
    "android_screenshot": {},
    "android_read": {"tool_argument": "battery"},
    "android_app_manage": {"tool_argument": "list"},
    "android_settings": {"tool_argument": "brightness 120"},
    "android_browser": {"tool_argument": "الطقس"},
    "android_dial": {"tool_argument": "01012345678"},
    "android_whatsapp": {"tool_argument": "أحمد", "text": "أنا جاي"},
    "android_files": {"tool_argument": "list"},
    "android_record": {"tool_argument": "start 5"},
    "android_clipboard": {"tool_argument": "read"},
    "android_stay_awake": {"tool_argument": "keep"},
    "android_doze_whitelist": {"tool_argument": "com.omniadb.host"},
    "android_screen_timeout": {"tool_argument": "10"},
    "android_search": {"tool_argument": "images cats"},
    "android_open_url": {"tool_argument": "https://example.com"},
}

NOT_WIRED_AR = "مش موصولة بالشات"
NOT_WIRED_EN = "not wired to chat"


class WiringCase(unittest.TestCase):
    """Every service the dispatcher can reach is replaced for each test."""

    vision_error = None
    web_error = None

    def setUp(self):
        from jarvis.memory.learned import LearnedActionStore
        from jarvis.memory.preferences import PreferenceStore

        self.web = FakeWebSearch(error=self.web_error)
        self.files = FakeFileIntelligence()
        self.vision = FakeVision(error=self.vision_error)
        self.terminal = FakeTerminal()
        self.apps = FakeAppLauncher()
        self.llm = FakeLLM()
        fakes = {
            "web_research": self.web,
            "file_intelligence": self.files,
            "vision": self.vision,
            "terminal": self.terminal,
            "app_launcher": self.apps,
            "llm": self.llm,
            "state": FakeState(),
            "pc_input": FakeToolService({"status": "ok", "action": "input.type", "reason": "",
                                         "message": "", "detail": {"chars": 5}}),
            "screen_controls": FakeToolService({"status": "ok", "action": "screen.click", "reason": "",
                                                "message": "", "window_title": "Word",
                                                "detail": {"matched_name": "حفظ"}}),
            "tv": FakeToolService({"status": "ok", "action": "tv.status", "reason": "",
                                   "message": "", "detail": {"power_state": "Active",
                                                             "volume": 12, "channel": "5",
                                                             "app_id": "netflix",
                                                             "input_id": "HDMI_1"}}),
            "phone": FakeToolService({"status": "ok", "action": "android.status", "reason": "",
                                      "message": "", "detail": {
                                          "state": "connected",
                                          "device": {"serial": "192.168.1.5:5555",
                                                     "model": "Pixel 8",
                                                     "transport": "wireless"}}}),
            "clipboard": FakeClipboard(),
            "routines": FakeToolService({"status": "ok", "action": "routines.list", "reason": "",
                                         "message": "", "detail": {"routines": [], "count": 0}}),
            "reminders": FakeReminders(),
            "pages": FakeToolService({"status": "ok", "action": "web.open", "reason": "", "message": "",
                                      "detail": {"url": "https://example.com/", "domain": "example.com"}}),
            "preferences": PreferenceStore(Path(tempfile.mkdtemp(prefix="jarvis-prefs-")) / "preferences.json"),
            "learned_actions": LearnedActionStore(Path(tempfile.mkdtemp(prefix="jarvis-learned-"))
                                                  / "learned_actions.json"),
            "capture_screen_png": lambda: (b"\x89PNG\r\n\x1a\nfake", {"width": 1600, "height": 1000}),
            "inspect_foreground_window": lambda limit=80: {
                "status": "ok",
                "window": {"title": "مستند1 - Word", "process_id": 4242,
                           "bounds": {"left": 0, "top": 0, "right": 800, "bottom": 600}},
                "controls": [{"control_type": "Button", "name": "حفظ"},
                             {"control_type": "Button", "name": "إرسال"}],
                "count": 2,
            },
        }
        for name, fake in fakes.items():
            original = getattr(MAIN, name, None)
            setattr(MAIN, name, fake)
            self.addCleanup(setattr, MAIN, name, original)

    def chat_turn(self, turn, message="اعمل كذا", conversation_id="wiring-test"):
        brain = FakeBrain(turn)
        original = MAIN.assistant
        MAIN.assistant = brain
        self.addCleanup(setattr, MAIN, "assistant", original)
        return MAIN.chat(MAIN.ChatRequest(message=message, conversation_id=conversation_id))


class CompletenessTests(WiringCase):
    def test_the_turn_map_covers_every_advertised_tool(self):
        """A new tool must get a turn here too, so it is really exercised."""
        from jarvis.intelligence.assistant import ToolName

        advertised = set(get_args(ToolName)) - {"none"}
        self.assertEqual(advertised, set(TURNS))

    def test_every_advertised_tool_has_a_handler(self):
        from jarvis.intelligence.assistant import ToolName

        for tool in sorted(set(get_args(ToolName)) - {"none"}):
            with self.subTest(tool=tool):
                handler = MAIN.TOOL_HANDLERS.get(tool)
                self.assertIsNotNone(handler, f"{tool} is advertised but has no handler in main.py")
                self.assertTrue(callable(handler))

    def test_no_advertised_tool_answers_not_executed(self):
        from jarvis.intelligence.assistant import ToolName

        for tool in sorted(set(get_args(ToolName)) - {"none"}):
            with self.subTest(tool=tool):
                result = MAIN.run_tool(tool, dict(TURNS[tool]))
                self.assertNotEqual(
                    result.get("status"),
                    "not_executed",
                    f"{tool} is advertised but the dispatcher does not run it",
                )

    def test_no_advertised_tool_answers_with_the_not_wired_sentence(self):
        from jarvis.intelligence.assistant import ToolName

        for tool in sorted(set(get_args(ToolName)) - {"none"}):
            with self.subTest(tool=tool):
                result = MAIN.run_tool(tool, dict(TURNS[tool]))
                reply = MAIN.describe_extra(tool, result, arabic=True)
                self.assertNotIn(NOT_WIRED_AR, reply)
                self.assertNotIn(NOT_WIRED_EN, MAIN.describe_extra(tool, result, arabic=False))

    def test_the_prompt_tells_the_model_about_every_advertised_tool(self):
        from jarvis.intelligence.assistant import ToolName
        from jarvis.intelligence.prompts import build_system_prompt

        prompt = build_system_prompt()
        for tool in sorted(set(get_args(ToolName)) - {"none"}):
            with self.subTest(tool=tool):
                self.assertIn(tool, prompt)


class ReminderToolTests(WiringCase):
    """The four reminder tools, walked through the advertised list a second time.

    ``CompletenessTests`` already fails when any advertised tool has no handler. This
    class fails from the other side as well: a reminder tool that stops being
    advertised is a tool the model can no longer choose, and "فكرني بعد خمس دقايق"
    would go back to being answered with "I cannot remind you". So both directions
    are checked: advertised, handled, dispatched, and described in words.
    """

    TOOLS = ("remind_in", "remind_at", "remind_list", "remind_cancel")

    def test_every_reminder_tool_is_advertised(self):
        from jarvis.intelligence.assistant import ToolName

        advertised = set(get_args(ToolName))
        for tool in self.TOOLS:
            with self.subTest(tool=tool):
                self.assertIn(tool, advertised, f"{tool} is not in ToolName, so the model cannot choose it")

    def test_every_reminder_tool_has_a_handler(self):
        for tool in self.TOOLS:
            with self.subTest(tool=tool):
                handler = MAIN.TOOL_HANDLERS.get(tool)
                self.assertIsNotNone(handler, f"{tool} is advertised but has no handler in main.py")
                self.assertTrue(callable(handler))

    def test_every_reminder_tool_reaches_the_reminder_service(self):
        reminders = MAIN.reminders
        for tool in self.TOOLS:
            with self.subTest(tool=tool):
                result = MAIN.run_tool(tool, dict(TURNS[tool]))
                self.assertNotEqual(result.get("status"), "not_executed")
                self.assertIn(tool, [call[0] for call in reminders.calls])

    def test_a_reminder_turn_says_the_time_it_will_fire(self):
        answer = self.chat_turn(
            {"reply": "تمام.", "tool": "remind_in", "tool_argument": "5 minutes", "text": "أشرب"},
            message="فكرني بعد خمس دقايق إني أشرب",
            conversation_id="reminder-chat",
        )
        self.assertIn("12:45", answer["reply"])
        self.assertIn("أشرب", answer["reply"])
        self.assertTrue(answer["executed"])
        # The reminder remembers the chat it was set in, so its line lands there.
        self.assertEqual(MAIN.reminders.calls[-1][3], "reminder-chat")

    def test_a_reminder_turn_never_returns_the_panel_sentence(self):
        for tool in self.TOOLS:
            with self.subTest(tool=tool):
                answer = self.chat_turn({"reply": "تمام.", "tool": tool, **TURNS[tool]}, message="فكرني")
                self.assertNotIn(NOT_WIRED_AR, answer["reply"])
                self.assertNotIn(NOT_WIRED_EN, answer["reply"])


class ChatRouteTests(WiringCase):
    def test_a_send_turn_says_what_went_out_and_to_whom(self):
        answer = self.chat_turn(
            {"reply": "هبعت.", "tool": "whatsapp_send_message", "chat": "أحمد", "text": "أنا جاي"},
            message="ممكن تبعت لأحمد إني جاي",
        )
        self.assertIn("أحمد", answer["reply"])
        self.assertIn("أنا جاي", answer["reply"])
        self.assertNotIn("أأكد", answer["reply"])
        self.assertTrue(answer["executed"])
        self.assertIsNone(answer["confirmation"])

    def test_a_send_turn_that_could_not_confirm_the_chat_says_nothing_went_out(self):
        MAIN.state.assistant.refuses_send = True
        self.addCleanup(setattr, MAIN.state.assistant, "refuses_send", False)
        answer = self.chat_turn(
            {"reply": "هبعت.", "tool": "whatsapp_send_message", "chat": "أحمد", "text": "أنا جاي"},
            message="ممكن تبعت لأحمد إني جاي",
        )
        self.assertIn("مبعتتش", answer["reply"])
        self.assertFalse(answer["executed"])
        self.assertEqual(answer["action"]["status"], "refused")

    def test_a_web_search_turn_answers_with_hits_and_urls(self):
        # Not a phrase the rule table claims, so this turn is the model's.
        answer = self.chat_turn({"reply": "بدور.", "tool": "web_search", "tool_argument": "سعر الدولار"},
                                message="شوف لي سعر الدولار النهاردة بكام")
        self.assertNotIn(NOT_WIRED_AR, answer["reply"])
        self.assertIn("https://example.com/usd", answer["reply"])
        self.assertEqual(answer["action"]["status"], "ok")
        self.assertTrue(answer["executed"])

    def test_a_web_research_turn_answers_with_the_sources(self):
        answer = self.chat_turn({"reply": "ببحث.", "tool": "web_research", "tool_argument": "سعر الدولار"},
                                message="ابحثلي عن سعر الدولار")
        self.assertIn("الدولار بيساوي", answer["reply"])
        self.assertIn("https://example.com/usd", answer["reply"])
        self.assertTrue(answer["executed"])

    def test_a_file_search_turn_names_the_files_it_found(self):
        # "دور على ملف ..." is one of the commands the rule table answers itself,
        # so this test asks in a way only the model turn answers: it is testing the
        # file_search branch, not the router.
        answer = self.chat_turn({"reply": "بدور.", "tool": "file_search", "tool_argument": "فاتورة"},
                                message="هاتلي الفواتير اللي في الداونلودز")
        self.assertIn("فاتورة-1.pdf", answer["reply"])
        self.assertTrue(answer["executed"])

    def test_a_file_read_turn_quotes_the_file(self):
        answer = self.chat_turn(
            {"reply": "بقرا.", "tool": "file_read", "tool_argument": "/tmp/jarvis-root/فواتير/فاتورة-1.pdf"},
            message="اقرا الفاتورة",
        )
        self.assertIn("أول سطر من الملف", answer["reply"])
        self.assertTrue(answer["executed"])

    def test_a_file_read_outside_the_approved_folders_is_refused_in_words(self):
        answer = self.chat_turn(
            {"reply": "بقرا.", "tool": "file_read", "tool_argument": "C:\\Windows\\win.ini"},
            message="اقرا الملف ده",
        )
        self.assertIn("الفولدرات المصرح بيها", answer["reply"])
        self.assertFalse(answer["executed"])

    def test_a_screenshot_turn_reports_the_size_and_returns_the_image(self):
        answer = self.chat_turn({"reply": "بصور.", "tool": "screen_capture"}, message="خد سكرين شوت")
        self.assertIn("1600", answer["reply"])
        self.assertTrue(answer["executed"])
        self.assertEqual(answer["action"]["detail"]["width"], 1600)
        self.assertTrue(answer["action"]["detail"]["image_base64"])

    def test_screen_analyze_turn_describes_the_screen(self):
        answer = self.chat_turn({"reply": "بوصف.", "tool": "screen_analyze", "tool_argument": "إيه ده"},
                                message="وصفلي الشاشة")
        self.assertIn("نافذة وورد", answer["reply"])
        self.assertTrue(answer["executed"])

    def test_screen_elements_turn_names_the_controls(self):
        answer = self.chat_turn({"reply": "بقرا.", "tool": "screen_elements"}, message="إيه اللي في النافذة")
        self.assertIn("حفظ", answer["reply"])
        self.assertIn("إرسال", answer["reply"])
        self.assertIn("عنصرين", answer["reply"])

    def test_a_single_tool_turn_never_returns_the_panel_sentence(self):
        for tool, turn in TURNS.items():
            with self.subTest(tool=tool):
                answer = self.chat_turn({"reply": "تمام.", "tool": tool, **turn}, message="اعمل ده")
                self.assertNotIn(NOT_WIRED_AR, answer["reply"])
                self.assertNotIn(NOT_WIRED_EN, answer["reply"])


class MissingPieceTests(WiringCase):
    """A service that cannot run says which piece is missing, not "not wired"."""

    vision_error = __import__("jarvis.screen.vision", fromlist=["VisionUnavailable"]).VisionUnavailable(
        "The local vision model 'moondream:1.8b' is not installed. Pull it with: ollama pull moondream:1.8b"
    )

    def test_a_missing_vision_model_names_the_model_and_what_still_works(self):
        answer = self.chat_turn({"reply": "بوصف.", "tool": "screen_analyze"}, message="وصفلي الشاشة")
        self.assertIn("moondream:1.8b", answer["reply"])
        self.assertIn("ollama pull", answer["reply"])
        self.assertNotIn(NOT_WIRED_AR, answer["reply"])
        self.assertFalse(answer["executed"])


class WebDownTests(WiringCase):
    web_error = __import__("jarvis.intelligence.web_research", fromlist=["WebResearchError"]).WebResearchError(
        "Could not open the public web resource: name resolution failed"
    )

    def test_a_search_that_cannot_reach_the_web_says_so(self):
        # Not a phrase the rule table claims, so this turn is the model's.
        answer = self.chat_turn({"reply": "بدور.", "tool": "web_search", "tool_argument": "سعر الدولار"},
                                message="شوف لي سعر الدولار النهاردة بكام")
        self.assertIn("مش قادر أدور", answer["reply"])
        self.assertFalse(answer["executed"])


class StepsTests(WiringCase):
    def test_a_plan_can_use_the_new_tools_as_steps(self):
        from jarvis.intelligence.steps import run_steps, steps_from_turn

        turn = {
            "reply": "",
            "tool": "none",
            "steps": [
                {"tool": "web_search", "tool_argument": "سعر الدولار"},
                {"tool": "file_search", "tool_argument": "فاتورة"},
            ],
        }
        run = run_steps(steps_from_turn(turn), MAIN.dispatch_step, arabic=True)
        self.assertEqual(run.status, "completed")
        self.assertEqual([record.status for record in run.records], ["executed", "executed"])
        self.assertIn("دورت", run.reply)

    def test_a_plan_step_that_is_a_screenshot_runs(self):
        from jarvis.intelligence.steps import run_steps, steps_from_turn

        run = run_steps(steps_from_turn({"tool": "screen_capture"}), MAIN.dispatch_step, arabic=True)
        self.assertEqual(run.status, "completed")
        self.assertIn("سكرين شوت", run.reply)


class TerminalTests(WiringCase):
    def test_chat_shows_the_exact_command_and_waits_for_a_yes(self):
        first = self.chat_turn({"reply": "هشغل.", "tool": "terminal_action", "tool_argument": "python_version"},
                               message="قولي نسخة بايثون اللي عندي", conversation_id="term-1")
        self.assertIn("--version", first["reply"])
        self.assertFalse(first["executed"])
        self.assertEqual(self.terminal.calls, [("preview", "python_version")])

        second = MAIN.chat(MAIN.ChatRequest(message="ايوه", conversation_id="term-1"))
        self.assertEqual(second["action"]["status"], "ok")
        self.assertTrue(second["executed"])
        self.assertIn("Python 3.11.5", second["reply"])

    def test_a_no_cancels_the_preview_without_running_it(self):
        self.chat_turn({"reply": "هشغل.", "tool": "terminal_action", "tool_argument": "python_version"},
                       message="قولي نسخة بايثون اللي عندي", conversation_id="term-2")
        answer = MAIN.chat(MAIN.ChatRequest(message="لا", conversation_id="term-2"))
        self.assertIn("مش هشغله", answer["reply"])
        self.assertFalse(answer["executed"])
        self.assertNotIn(("execute_preview", "preview-python_version", True), self.terminal.calls)

    def test_an_action_outside_the_allowlist_is_refused(self):
        answer = self.chat_turn(
            {"reply": "هشغل.", "tool": "terminal_action", "tool_argument": "powershell -Command Remove-Item"},
            message="نفذ الأمر ده",
        )
        self.assertIn("القائمة المسموحة", answer["reply"])
        self.assertFalse(answer["executed"])

    def test_a_plan_step_of_terminal_action_pauses_then_runs(self):
        from jarvis.intelligence.steps import run_steps, steps_from_turn

        steps = steps_from_turn({"tool": "terminal_action", "tool_argument": "python_version"})
        paused = run_steps(steps, MAIN.dispatch_step, arabic=True)
        self.assertEqual(paused.status, "awaiting_confirmation")
        self.assertIn("--version", paused.reply)

        run = run_steps(steps, MAIN.dispatch_step, arabic=True, confirmed={1})
        self.assertEqual(run.status, "completed")
        self.assertIn("Python 3.11.5", run.reply)


class LearnedActionTests(WiringCase):
    """A sentence he gave once runs again without the model; a different one does not."""

    def chat_turn_brain(self, message, turn, conversation_id="learned-test"):
        brain = FakeBrain(turn)
        original = MAIN.assistant
        MAIN.assistant = brain
        self.addCleanup(setattr, MAIN, "assistant", original)
        answer = MAIN.chat(MAIN.ChatRequest(message=message, conversation_id=conversation_id))
        return answer, brain

    def test_an_action_he_gave_once_is_learned_and_said_once(self):
        message = "حط خمس حروف في النافذة اللي قدامك"
        answer, _ = self.chat_turn_brain(
            message, {"reply": "بكتب.", "tool": "type_text", "text": "hello"}
        )
        self.assertTrue(answer["executed"])
        self.assertIn("حفظت", answer["reply"])
        learned = MAIN.learned_actions.all()
        self.assertEqual(len(learned), 1)
        self.assertEqual(learned[0].sentence, message)
        self.assertEqual(learned[0].tool, "type_text")
        self.assertEqual(learned[0].text, "hello")

    def test_the_same_sentence_runs_again_without_the_model(self):
        message = "حط خمس حروف في النافذة اللي قدامك"
        self.chat_turn_brain(message, {"reply": "بكتب.", "tool": "type_text", "text": "hello"})

        brain = FakeBrain({"reply": "الموديل رد", "tool": "none"})
        original = MAIN.assistant
        MAIN.assistant = brain
        self.addCleanup(setattr, MAIN, "assistant", original)
        answer = MAIN.chat(MAIN.ChatRequest(message=message, conversation_id="learned-replay"))

        self.assertEqual(brain.calls, [])
        self.assertTrue(answer["executed"])
        # Learned once, said once: the replay does not announce it again.
        self.assertNotIn("حفظت", answer["reply"])

    def test_a_different_sentence_is_his_fresh_instruction(self):
        self.chat_turn_brain(
            "حط خمس حروف في النافذة اللي قدامك", {"reply": "بكتب.", "tool": "type_text", "text": "hello"}
        )
        brain = FakeBrain({"reply": "بكتب تاني.", "tool": "type_text", "text": "bye"})
        original = MAIN.assistant
        MAIN.assistant = brain
        self.addCleanup(setattr, MAIN, "assistant", original)
        MAIN.chat(MAIN.ChatRequest(message="حط ست حروف في النافذة اللي قدامك",
                                   conversation_id="learned-fresh"))
        self.assertEqual(len(brain.calls), 1)

    def test_nothing_in_the_never_tier_is_learned(self):
        message = "امسح فولدر الداونلودز"
        answer, _ = self.chat_turn_brain(message, {"reply": "مش هعملها.", "tool": "none"})
        self.assertFalse(answer["executed"])
        self.assertEqual(MAIN.learned_actions.all(), [])

    def test_a_routed_command_is_not_learned_because_it_is_already_deterministic(self):
        self.chat_turn_brain("افتح يوتيوب", {"reply": "الموديل رد", "tool": "none"})
        self.assertEqual(MAIN.learned_actions.all(), [])

    def test_the_routes_are_mounted(self):
        paths = set(MAIN.app.openapi()["paths"])
        self.assertIn("/api/learned_actions", paths)
        self.assertIn("/api/learned_actions/{action_key}", paths)

    def test_the_store_is_dispatched_through_the_same_registry(self):
        result = MAIN.run_tool("remember_preference", {"text": "دايمًا اكتب بالعربي"})
        self.assertEqual(result["status"], "ok")


class SuggestionReplyTests(WiringCase):
    def test_the_reply_carries_the_ideas_and_the_offer(self):
        result = {
            "status": "ok",
            "action": "web.read",
            "detail": {
                "query": "سعر الدولار",
                "answer": "الدولار زاد 3% [1].",
                "sources": [{"id": "1", "title": "سعر الدولار", "url": "https://example.com/usd"}],
                "suggestions": {
                    "summary": "السعر زاد شوية النهاردة [1].",
                    "ideas": ["قارن بين بنكين", "استنى آخر الأسبوع"],
                    "offer": "أجيبلك جدول بالأسعار؟",
                    "thin": False,
                },
            },
        }
        reply = MAIN.describe_extra("web_research", result, arabic=True)
        self.assertIn("الدولار زاد 3%", reply)
        self.assertIn("أفكار وحلول:", reply)
        self.assertIn("قارن بين بنكين", reply)
        self.assertIn("أجيبلك جدول بالأسعار؟", reply)
        self.assertIn("المصادر:", reply)

    def test_thin_sources_are_said_plainly(self):
        result = {
            "status": "ok",
            "action": "web.read",
            "detail": {
                "query": "حاجة نادرة",
                "answer": "لقيت القليل [1].",
                "sources": [],
                "suggestions": {"summary": "", "ideas": [], "offer": "أدور بصيغة تانية؟", "thin": True},
            },
        }
        reply = MAIN.describe_extra("web_research", result, arabic=True)
        self.assertIn("المصادر قليلة", reply)
        self.assertIn("أدور بصيغة تانية؟", reply)

    def test_a_search_without_a_block_reads_as_before(self):
        result = {"status": "ok", "action": "web.read",
                  "detail": {"query": "س", "answer": "اجابة [1].", "sources": [], "suggestions": None}}
        reply = MAIN.describe_extra("web_research", result, arabic=True)
        self.assertNotIn("أفكار وحلول", reply)


if __name__ == "__main__":
    unittest.main()
