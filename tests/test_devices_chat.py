"""His sentences about the TV and the phone, all the way through the chat route.

The point of this file is the rule he gave: every capability has to be reachable by
a normal sentence, not only by a button. So each case here is a sentence, sent to
``main.chat`` exactly as the interface sends it, with the two services replaced by
fakes - no television, no phone, no adb process, no socket.

It also holds the boundary between the laptop and the two devices: a sentence with
no device word in it must never reach them, and the TV and phone tools must all be
registered in the permission boundary and in the step dispatcher.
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
_ROOT = Path(tempfile.mkdtemp(prefix="jarvis-devices-"))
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


class FakeTvService:
    """The TV service, answering in the shape the reply writer reads."""

    def __init__(self, result=None):
        self.calls: list[tuple] = []
        self.result = result or {
            "status": "ok",
            "action": "tv.status",
            "reason": "",
            "message": "",
            "detail": {"power_state": "Active", "app_id": "netflix", "channel": "5",
                       "channel_name": "النهار", "volume": 12, "muted": False,
                       "input_id": "HDMI_1", "unread": [], "host": "192.168.1.20"},
        }

    def run_tool(self, tool, argument="", text=""):
        self.calls.append((tool, argument, text))
        result = dict(self.result)
        if tool == "tv_pair":
            result = {
                "status": "ok",
                "action": "tv.pair",
                "reason": "",
                "message": "",
                "detail": {"waiting": True, "host": "192.168.1.20", "state": "waiting", "started": True},
            }
        return result


class FakePhoneService:
    def __init__(self, result=None):
        self.calls: list[tuple] = []
        self.result = result or {
            "status": "ok",
            "action": "android.status",
            "reason": "",
            "message": "",
            "detail": {"state": "connected",
                       "device": {"serial": "192.168.1.5:5555", "model": "Pixel 8",
                                  "transport": "wireless"}},
        }

    def run_tool(self, tool, argument="", text=""):
        self.calls.append((tool, argument, text))
        result = dict(self.result)
        if tool == "android_screenshot":
            result = {"status": "ok", "action": "android.screenshot", "reason": "", "message": "",
                      "detail": {"path": "/tmp/phone-1.png", "bytes": 4096, "name": "phone-1.png"}}
        if tool == "android_input":
            result = {"status": "ok", "action": "android.input", "reason": "", "message": "",
                      "detail": {"gesture": "tap", "x": 500, "y": 800}}
        return result


class DeviceCase(unittest.TestCase):
    def setUp(self):
        self.tv = FakeTvService()
        self.phone = FakePhoneService()
        for name, fake in (("tv", self.tv), ("phone", self.phone)):
            original = getattr(MAIN, name, None)
            setattr(MAIN, name, fake)
            self.addCleanup(setattr, MAIN, name, original)

    def say(self, message, conversation_id="devices"):
        return MAIN.chat(MAIN.ChatRequest(message=message, conversation_id=conversation_id))


class TelevisionChatTests(DeviceCase):
    def test_a_sentence_turns_the_tv_off(self):
        answer = self.say("اقفل التلفزيون")

        self.assertEqual(self.tv.calls[0][0], "tv_power")
        self.assertEqual(self.tv.calls[0][1], "off")
        self.assertTrue(answer["reply"].strip())
        self.assertEqual(answer["tool_request"]["tool"], "tv_power")

    def test_a_question_asks_the_tv_for_its_state(self):
        answer = self.say("التلفزيون شغال؟")

        self.assertEqual(self.tv.calls[0][0], "tv_status")
        self.assertIn("القناة 5", answer["reply"])

    def test_opening_an_app_on_the_tv_is_not_opening_it_on_the_laptop(self):
        answer = self.say("افتح يوتيوب على التلفزيون")

        self.assertEqual(self.tv.calls[0][0], "tv_app")
        self.assertEqual(self.tv.calls[0][1], "يوتيوب")
        self.assertEqual(answer["tool_request"]["tool"], "tv_app")

    def test_pairing_asks_once_and_says_press_allow_on_the_tv(self):
        answer = self.say("اربط التلفزيون")

        self.assertEqual(self.tv.calls[0][0], "tv_pair")
        self.assertIn("Allow", answer["reply"])
        self.assertIn("30", answer["reply"])

    def test_a_volume_sentence_carries_the_number(self):
        self.say("خلي صوت التلفزيون 30")
        self.assertEqual(self.tv.calls[0], ("tv_volume", "30", ""))

    def test_a_channel_sentence_carries_the_number(self):
        self.say("غير القناة لـ 7 على التلفزيون")
        self.assertEqual(self.tv.calls[0][:2], ("tv_channel", "7"))

    def test_a_remote_key_sentence_reaches_the_key_tool(self):
        self.say("دوس OK على التلفزيون")
        self.assertEqual(self.tv.calls[0][0], "tv_key")


class PhoneChatTests(DeviceCase):
    def test_a_question_asks_the_phone_for_its_state(self):
        answer = self.say("الموبايل متوصل؟")

        self.assertEqual(self.phone.calls[0][0], "android_status")
        self.assertIn("Pixel 8", answer["reply"])

    def test_a_screenshot_sentence_saves_one_and_names_it(self):
        answer = self.say("صور الشاشة من الموبايل")

        self.assertEqual(self.phone.calls[0][0], "android_screenshot")
        self.assertIn("/tmp/phone-1.png", answer["reply"])

    def test_an_app_sentence_names_the_app(self):
        self.say("افتح واتساب على الموبايل")
        self.assertEqual(self.phone.calls[0][:2], ("android_app", "واتساب"))

    def test_his_pairing_sentence_goes_to_the_phone_and_never_to_the_tv(self):
        """The live bug: «اربط بالتلفون» was answered by the television's timeout line."""
        answer = self.say("اربط بالتلفون")

        self.assertEqual(self.phone.calls[0][0], "android_pair")
        self.assertEqual(self.tv.calls, [])
        self.assertNotIn("التلفزيون نايم", answer["reply"])

    def test_both_devices_named_goes_to_the_one_attached_to_the_verb(self):
        self.say("اربط الموبايل على التلفزيون")
        self.assertEqual(self.phone.calls[0][0], "android_pair")
        self.assertEqual(self.tv.calls, [])

    def test_a_bare_pairing_verb_asks_which_device(self):
        answer = self.say("اربط")

        self.assertEqual(self.phone.calls, [])
        self.assertEqual(self.tv.calls, [])
        self.assertIn("التلفزيون", answer["reply"])
        self.assertIn("الموبايل", answer["reply"])

    def test_the_battery_settings_sentence_is_a_change(self):
        """It used to be answered with the battery level, because reading was all there was."""
        self.say("غير اعدادات البطاريه في التلفون وخلي الشاشه متقفلش")
        self.assertEqual(self.phone.calls[0][0], "android_stay_awake")

    def test_the_search_sentence_searches_instead_of_only_screenshotting(self):
        self.say("افتح البحث واكتب بلانت سيل وهات صوره وافتحها على التلفون")
        self.assertEqual(self.phone.calls[0][0], "android_search")
        self.assertIn("بلانت سيل", self.phone.calls[0][1])

    def test_a_tap_sentence_carries_the_points(self):
        self.say("دوس على الموبايل عند 500 800")
        self.assertEqual(self.phone.calls[0][:2], ("android_input", "tap 500 800"))

    def test_an_unauthorized_phone_says_to_allow_it_on_the_phone(self):
        self.phone.result = {
            "status": "failed", "action": "android.status", "reason": "unauthorized",
            "message": "", "detail": {"state": "unauthorized",
                                      "devices": [{"serial": "R58M", "state": "unauthorized"}]},
        }
        answer = self.say("الموبايل متوصل؟")

        self.assertIn("Allow", answer["reply"])

    def test_no_adb_says_the_one_time_step(self):
        self.phone.result = {
            "status": "failed", "action": "android.status", "reason": "no_binary",
            "message": "", "detail": {"state": "no_binary"},
        }
        answer = self.say("حالة الموبايل")

        self.assertIn("platform-tools", answer["reply"])


class BoundaryTests(DeviceCase):
    def test_a_sentence_without_a_device_word_never_reaches_the_devices(self):
        for sentence in ("علي الصوت", "افتح الحاسبة", "البطارية كام", "صور الشاشة"):
            with self.subTest(sentence=sentence):
                self.tv.calls.clear()
                self.phone.calls.clear()
                parsed = MAIN.tv_intents.parse(sentence) or MAIN.phone_intents.parse(sentence)
                self.assertIsNone(parsed)
                self.assertEqual(self.tv.calls, [])
                self.assertEqual(self.phone.calls, [])

    def test_every_device_action_is_registered_in_the_boundary(self):
        from jarvis.security.permissions import ACTION_TIERS, ActionTier, tier_for

        actions = [
            "tv.status", "tv.power", "tv.volume", "tv.channel", "tv.app", "tv.input",
            "tv.key", "tv.browse", "tv.pair",
            "android.status", "android.pair", "android.app", "android.input",
            "android.screenshot", "android.read",
        ]
        for action in actions:
            with self.subTest(action=action):
                self.assertIn(action, ACTION_TIERS, f"{action} is not registered")
                self.assertIs(tier_for(action), ActionTier.AUTO)

    def test_every_device_tool_is_in_the_step_dispatcher(self):
        from jarvis.intelligence.steps import TOOL_PERMISSION

        from jarvis.android.service import PHONE_TOOLS
        from jarvis.tv.service import TV_TOOLS

        for tool in (*TV_TOOLS, *PHONE_TOOLS):
            with self.subTest(tool=tool):
                self.assertIn(tool, TOOL_PERMISSION)

    def test_every_device_tool_is_advertised_to_the_model(self):
        from jarvis.desktop.capabilities import catalog_names
        from jarvis.intelligence.assistant import ToolName

        from jarvis.android.service import PHONE_TOOLS
        from jarvis.tv.service import TV_TOOLS

        advertised = set(get_args(ToolName))
        catalog = set(catalog_names())
        for tool in (*TV_TOOLS, *PHONE_TOOLS):
            with self.subTest(tool=tool):
                self.assertIn(tool, advertised)
                self.assertIn(tool, catalog)

    def test_the_prompt_tells_the_model_about_both_devices(self):
        from jarvis.intelligence.prompts import build_system_prompt

        prompt = build_system_prompt()
        self.assertIn("tv_status", prompt)
        self.assertIn("android_status", prompt)
        self.assertIn("افتح يوتيوب على التلفزيون", prompt)
        self.assertIn("صور الشاشة من الموبايل", prompt)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()


class MergedChatCardTests(unittest.TestCase):
    """The chat-cards side of the merge, checked from this side of it.

    That change fills the result cards from a chat answer: ``_extra_answer`` now
    carries the tool's own results at the top of the answer. Both families share
    this function, so a merge that quietly dropped one side would show up here.
    """

    def setUp(self):
        from jarvis.intelligence import search_query

        class FakeWeb:
            last_video_error = ""

            def search_plan(self, query, limit=5):
                return search_query.build(query), [
                    {"title": "سعر الدولار", "url": "https://example.com/usd",
                     "snippet": "الدولار بكام", "kind": "page"},
                ]

        original = MAIN.web_research
        MAIN.web_research = FakeWeb()
        self.addCleanup(setattr, MAIN, "web_research", original)

    def test_a_search_answer_carries_the_results_the_cards_draw(self):
        answer = MAIN._extra_answer(
            "web_search", {"tool_argument": "سعر الدولار"}, "ابحث عن سعر الدولار", "cards"
        )

        self.assertIn("results", answer)
        self.assertEqual(answer["results"][0]["url"], "https://example.com/usd")
        self.assertEqual(answer["web"]["count"], 1)
        self.assertTrue(answer["web"]["read_only"])

    def test_a_device_answer_has_no_cards_bolted_on(self):
        tv = FakeTvService()
        original = MAIN.tv
        MAIN.tv = tv
        self.addCleanup(setattr, MAIN, "tv", original)

        answer = MAIN._extra_answer("tv_status", {}, "التلفزيون شغال؟", "cards")

        self.assertNotIn("results", answer)
        self.assertTrue(answer["reply"])
