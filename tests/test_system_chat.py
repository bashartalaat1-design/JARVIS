"""The machine, through chat: routed, executed, and confirmed where it costs work.

The two things this file pins are the ones that would embarrass him: "الصوت 40"
changes the volume without a model in the loop and the reply says what the volume
actually is, and "اقفل الجهاز" stops and asks before it closes anything.
"""
from __future__ import annotations

import atexit
import ctypes
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path

from jarvis.system.powershell import ShellResult

REPO_ROOT = Path(__file__).resolve().parents[1]
MAIN = None
_ROOT = Path(tempfile.mkdtemp(prefix="jarvis-system-"))
_ORIGINAL_WINDLL = getattr(ctypes, "windll", None)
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


def tearDownModule():
    if _ORIGINAL_WINDLL is None:
        try:
            del ctypes.windll
        except AttributeError:
            pass
    else:
        ctypes.windll = _ORIGINAL_WINDLL


class CannedShell:
    """The scripts the surface would run on Windows, answered from a list."""

    def __init__(self, *outputs):
        self.outputs = list(outputs)
        self.scripts: list[str] = []

    def __call__(self, script, timeout=None):
        from jarvis.system.powershell import ShellResult

        self.scripts.append(script)
        if not self.outputs:
            return ShellResult(0, "", "")
        value = self.outputs.pop(0)
        if isinstance(value, ShellResult):
            return value
        if isinstance(value, (dict, list)):
            return ShellResult(0, json.dumps(value), "")
        return ShellResult(0, str(value), "")

    @property
    def shell(self):
        from jarvis.system.powershell import Shell

        return Shell(self, windows=True)


class AnsweringBrain:
    """A model that answers in prose and runs nothing."""

    def __init__(self, reply):
        self.reply = reply

    def respond(self, message, history=None, **kwargs):
        return {"reply": self.reply, "tool": "none", "tool_argument": "", "chat": "", "text": "", "steps": []}


class SystemChatTests(unittest.TestCase):
    def chat(self, message, conversation_id="sys-test"):
        return MAIN.chat(MAIN.ChatRequest(message=message, conversation_id=conversation_id))

    def use_shell(self, canned):
        """Point the system service at a canned shell for this test."""
        from jarvis.system import service as system_service

        original = system_service.Shell
        system_service.Shell = lambda *args, **kwargs: canned.shell
        self.addCleanup(setattr, system_service, "Shell", original)

    def test_the_volume_command_runs_and_reports_the_value_it_read_back(self):
        # First script sets, second reads back: the reply quotes the read-back.
        canned = CannedShell(ShellResult(0, "", ""), {"level": 40, "muted": False})
        self.use_shell(canned)

        answer = self.chat("الصوت 40", conversation_id="sys-volume")

        self.assertTrue(answer["executed"])
        self.assertEqual(answer["tool_request"]["tool"], "system_set")
        self.assertIn("40", answer["reply"])
        self.assertEqual(len(canned.scripts), 2, "one script to set, one to read back")

    def test_the_battery_question_is_answered_from_a_reading(self):
        self.use_shell(CannedShell({"EstimatedChargeRemaining": 66, "BatteryStatus": 2}))

        answer = self.chat("البطارية كام", conversation_id="sys-battery")

        self.assertIn("66", answer["reply"])
        self.assertIn("بتشحن", answer["reply"])

    def test_a_capability_that_cannot_work_says_why_in_one_line(self):
        # No bluetooth adapter on the machine: the reply carries the reason.
        self.use_shell(CannedShell(ShellResult(0, "", ""), {"service": "", "devices": 0}))

        answer = self.chat("شغل البلوتوث", conversation_id="sys-bt")

        self.assertFalse(answer["executed"])
        self.assertIn("بلوتوث", answer["reply"])

    def test_shutting_the_laptop_down_asks_first_and_runs_only_after_a_yes(self):
        canned = CannedShell()
        self.use_shell(canned)

        first = self.chat("اقفل الجهاز", conversation_id="sys-power")

        self.assertFalse(first["executed"])
        self.assertEqual(canned.scripts, [], "nothing may run before his yes")

        second = self.chat("ايوه", conversation_id="sys-power")

        self.assertTrue(second["executed"])
        self.assertTrue(any("shutdown.exe" in script for script in canned.scripts))

    def test_a_no_leaves_the_machine_alone(self):
        canned = CannedShell()
        self.use_shell(canned)

        self.chat("اقفل الجهاز", conversation_id="sys-power-no")
        answer = self.chat("لا", conversation_id="sys-power-no")

        self.assertFalse(answer["executed"])
        self.assertEqual(canned.scripts, [])

    def test_a_question_about_the_machine_is_not_an_action_on_it(self):
        canned = CannedShell()
        self.use_shell(canned)
        original = MAIN.assistant
        MAIN.assistant = AnsweringBrain("اقفلها من زرار Windows + L.")
        self.addCleanup(setattr, MAIN, "assistant", original)

        # "how do I lock the screen" is a question: it must not lock anything.
        answer = self.chat("ازاي اقفل الشاشة", conversation_id="sys-question")

        self.assertFalse(answer["executed"])
        self.assertEqual(canned.scripts, [])


if __name__ == "__main__":
    unittest.main()
