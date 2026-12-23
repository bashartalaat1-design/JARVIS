"""The studio, reachable from chat: the tool, the router, and the file it really writes."""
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

from jarvis.intelligence.router import route

_ROOT = Path(tempfile.mkdtemp(prefix="jarvis-studio-"))
atexit.register(shutil.rmtree, _ROOT, True)
MAIN = None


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
    MAIN.studio = MAIN.Model3DService(_ROOT / "data" / "models", llm=None)


class RouterTests(unittest.TestCase):
    def test_the_phrasings_he_uses_land_on_the_tool(self):
        for message, topic in (
            ("اعمل موديل 3D للذرة", "الذرة"),
            ("اعمل مجسم للمجموعة الشمسية", "المجموعة الشمسية"),
            ("صمم موديل للخلية", "الخلية"),
            ("اعمل موديل 3D عن الخلية", "الخلية"),
        ):
            with self.subTest(message=message):
                command = route(message)
                self.assertIsNotNone(command)
                self.assertEqual(command.tool, "create_3d_scene")
                self.assertEqual(command.tool_argument, topic)

    def test_a_sentence_that_mentions_3d_is_left_to_the_model(self):
        self.assertIsNone(route("الفرق بين الحرارة والضغط في 3D"))
        self.assertIsNone(route("اشرحلي المجموعة الشمسية"))


class RoundTripTests(unittest.TestCase):
    def test_the_tool_writes_a_scene_and_the_reply_names_it(self):
        result = MAIN.run_tool("create_3d_scene", {"tool_argument": "الذرة"})

        self.assertEqual(result["status"], "ok")
        detail = result["detail"]
        path = Path(str(detail["path"]))
        self.assertTrue(path.is_file())
        self.assertTrue(Path(str(detail["glb_path"])).is_file())
        self.assertGreaterEqual(int(detail["part_count"]), 1)

        reply = MAIN.describe_extra("create_3d_scene", result, arabic=True)
        self.assertIn(str(path), reply)
        self.assertIn(str(detail["part_count"]), reply)
        self.assertIn("الاستوديو", reply)

    def test_an_empty_request_is_refused_instead_of_building_something(self):
        result = MAIN.run_tool("create_3d_scene", {"tool_argument": ""})

        self.assertEqual(result["status"], "refused")

    def test_the_tool_is_advertised_with_an_auto_tier(self):
        from jarvis.intelligence.steps import permission_action
        from jarvis.security.permissions import ActionTier, tier_for

        self.assertEqual(tier_for(permission_action("create_3d_scene")), ActionTier.AUTO)


if __name__ == "__main__":
    unittest.main()
