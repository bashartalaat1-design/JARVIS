"""Every feature reachable by a sentence, and a guard so that stays true."""
from __future__ import annotations

import atexit
import ctypes
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path

from jarvis import ui_state
from jarvis.intelligence.router import route

_ROOT = Path(tempfile.mkdtemp(prefix="jarvis-ui-"))
atexit.register(shutil.rmtree, _ROOT, True)
MAIN = None

PHRASES = {
    "افتح الاستوديو": "studio",
    "اقفل الاستوديو": "studio_close",
    "وضع الكيمياء": "chemistry",
    "وضع الفيزياء": "physics",
    "وضع الهندسة": "geometry",
    "وضع البناء": "build",
    "شغّل التحكم بالإيد": "hand_on",
    "اقفل التحكم بالإيد": "hand_off",
    "شغّل الصوت": "voice_on",
    "اقفل الصوت": "voice_off",
    "اسكت": "mute",
    "اقفل المايك": "mute",
    "ثيم الحديد": "theme_iron",
    "الوضع العادي": "theme_normal",
    "افتح خريطة الدماغ": "brain",
    "هو فاكر عني إيه": "brain",
    "وريهم كروت": "cards",
}


class _AnyCall:
    def __call__(self, *args, **kwargs):
        return 0

    def __getattr__(self, name):
        return _AnyCall()


def setUpModule():
    global MAIN
    ctypes.windll = types.SimpleNamespace(user32=_AnyCall(), kernel32=_AnyCall(), shcore=_AnyCall())
    pythoncom = types.ModuleType("pythoncom")
    pythoncom.CoInitialize = lambda *args, **kwargs: None
    pythoncom.CoUninitialize = lambda *args, **kwargs: None
    pywinauto = types.ModuleType("pywinauto")
    pywinauto.Desktop = object
    uia = types.ModuleType("pywinauto.uia_defines")
    uia.IUIA = object
    sys.modules.setdefault("pythoncom", pythoncom)
    sys.modules.setdefault("pywinauto", pywinauto)
    sys.modules.setdefault("pywinauto.uia_defines", uia)
    if "jarvis.main" in sys.modules:
        MAIN = sys.modules["jarvis.main"]
        return
    for key, folder in (("DATA_DIR", "data"), ("WORKSPACE_DIR", "workspace"), ("LOGS_DIR", "logs")):
        os.environ[key] = str(_ROOT / folder)
    from jarvis.core import config

    config.settings.data_dir = _ROOT / "data"
    config.settings.workspace_dir = _ROOT / "workspace"
    config.settings.logs_dir = _ROOT / "logs"
    for folder in (_ROOT / "data", _ROOT / "workspace", _ROOT / "logs"):
        folder.mkdir(parents=True, exist_ok=True)
    import jarvis.main as main_module

    MAIN = main_module


class RoutingTests(unittest.TestCase):
    def test_every_sentence_reaches_the_ui_tool_with_its_view(self):
        for phrase, view in PHRASES.items():
            with self.subTest(phrase=phrase):
                command = route(phrase)
                self.assertIsNotNone(command, f"{phrase} routed nowhere")
                self.assertEqual(command.tool, "ui_control")
                self.assertEqual(command.tool_argument, view)

    def test_a_sentence_that_is_not_a_view_is_left_to_the_model(self):
        self.assertIsNone(route("اشرحلي وضع الكيمياء في الثانوية"))


class StateTests(unittest.TestCase):
    def test_a_view_sets_the_value_the_page_reads_and_bumps_the_revision(self):
        before = ui_state.snapshot()["revision"]

        applied = ui_state.apply("chemistry")

        self.assertTrue(applied["ok"])
        state = ui_state.snapshot()
        self.assertTrue(state["studio_open"])
        self.assertEqual(state["studio_mode"], "chemistry")
        self.assertGreater(state["revision"], before)

    def test_an_unknown_view_is_refused(self):
        self.assertFalse(ui_state.apply("nonsense")["ok"])

    def test_the_tool_and_the_reply_agree(self):
        result = MAIN.run_tool("ui_control", {"tool_argument": "theme_iron"})

        self.assertEqual(result["status"], "ok")
        self.assertEqual(ui_state.snapshot()["theme"], "iron")
        self.assertIn("الحديد", MAIN.describe_extra("ui_control", result, arabic=True))

    def test_an_unknown_view_says_what_the_views_are(self):
        result = MAIN.run_tool("ui_control", {"tool_argument": "nonsense"})

        self.assertEqual(result["status"], "refused")
        self.assertIn("studio", result["detail"]["views"])


class NoOrphanToolTests(unittest.TestCase):
    def test_every_catalogued_tool_has_a_handler_or_a_router_phrase(self):
        """The discipline the parent asked for: no feature without a way to reach it."""
        from jarvis.desktop.capabilities import catalog_names

        routed = set()
        for phrase in PHRASES:
            command = route(phrase)
            if command is not None:
                routed.add(command.tool)
        orphans = [
            name for name in catalog_names()
            if name not in MAIN.TOOL_HANDLERS and name not in routed
        ]
        self.assertEqual(orphans, [], f"advertised with no handler and no phrasing: {orphans}")


if __name__ == "__main__":
    unittest.main()
