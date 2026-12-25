"""The four live gaps, held in one place.

Every test here is a sentence he actually said, or the adb answer that made it fail:

* «اربط بالتلفون» went to the television, and the answer was the TV's timeout line.
* «افتح واتساب» listed system packages instead of opening WhatsApp.
* «غير اعدادات البطاريه» was answered with the battery level, because the only
  phone tool that existed could read.
* «افتح البحث واكتب بلانت سيل وهات صوره» ended at a screenshot: nothing was searched.

No adb process is started and no page is opened: the runner answers the argv the
client would have run, and the assertions are on that argv and on the sentence.
"""
from __future__ import annotations

import os
import struct
import unittest
from pathlib import Path
from tempfile import mkdtemp
from unittest import mock

from jarvis.android import adb as adb_module
from jarvis.android import describe as phone_describe
from jarvis.android import intents as phone_intents
from jarvis.android.service import PhoneService, PhoneStore
from jarvis.devices import route_device

DEVICES_ONE = """List of devices attached
192.168.1.2:5555       device product:RE58 model:realme_GT_Master_Edition transport_id:1
"""
DEVICES_TWICE = """List of devices attached
192.168.1.2:5555       device product:RE58 model:realme_GT_Master_Edition transport_id:1
adb-dc5336ea-WVKmUr._adb-tls-connect._tcp      device product:RE58 model:realme_GT_Master_Edition transport_id:2
"""
DEVICES_TWO_PHONES = """List of devices attached
192.168.1.2:5555       device product:RE58 model:realme_GT_Master_Edition transport_id:1
192.168.1.9:5555       device product:husky model:Pixel_8 transport_id:2
"""

HIS_PACKAGES = (
    "package:com.whatsapp\n"
    "package:org.telegram.messenger\n"
    "package:com.instagram.android\n"
    "package:com.openai.chatgpt\n"
    "package:com.omniadb.host\n"
)


def _png(width: int = 1080, height: int = 2400) -> bytes:
    header = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">II", width, height) + b"\x08\x06\x00\x00\x00"
    return header + struct.pack(">I", 13) + b"IHDR" + ihdr + b"\x00\x00\x00\x00"


class FakeRunner:
    def __init__(self, **overrides):
        self.calls: list[list[str]] = []
        self.overrides = overrides

    def __call__(self, args, timeout, binary):
        self.calls.append(list(args))
        joined = " ".join(args)
        for key, value in self.overrides.items():
            if key in joined:
                return value if isinstance(value, tuple) else (0, value, "")
        if "devices" in args:
            return 0, DEVICES_ONE, ""
        if "list" in args and "package" in args and "-3" in args:
            return 0, "package:com.whatsapp\npackage:com.omniadb.host\n", ""
        if "list" in args and "package" in args:
            return 0, HIS_PACKAGES, ""
        if "exec-out" in args:
            return 0, _png(), ""
        if "monkey" in args:
            return 0, "Events injected: 1", ""
        if "am" in args and "start" in args:
            return 0, "Status: ok\ncmp=com.android.chrome/.Main", ""
        return 0, "", ""

    @property
    def flat(self) -> str:
        return " | ".join(" ".join(call) for call in self.calls)


def make_service(runner: FakeRunner) -> PhoneService:
    client = adb_module.AdbClient("/fake/adb", runner=runner)
    return PhoneService(PhoneStore(Path(mkdtemp()) / "phone.json"),
                        client_factory=lambda: client)


# --------------------------------------------------------------- device routing
class DeviceRoutingTests(unittest.TestCase):
    def test_his_pairing_sentence_is_the_phone(self):
        for sentence in ("اربط بالتلفون", "اربط بالهاتف", "اربط الموبايل", "اربط الجوال"):
            with self.subTest(sentence=sentence):
                self.assertEqual(route_device(sentence), "phone")

    def test_a_television_sentence_is_the_television(self):
        for sentence in ("اربط التلفزيون", "شغل يوتيوب على التلفزيون", "الريموت مش شغال"):
            with self.subTest(sentence=sentence):
                self.assertEqual(route_device(sentence), "tv")

    def test_both_named_goes_to_the_device_attached_to_the_verb(self):
        self.assertEqual(route_device("اربط الموبايل على التلفزيون"), "phone")
        self.assertEqual(route_device("اربط التلفزيون بالموبايل"), "tv")

    def test_a_bare_pairing_verb_asks_instead_of_guessing(self):
        self.assertEqual(route_device("اربط"), "ask")
        # "وصلت البيت" is an ordinary sentence, not a pairing order.
        self.assertIsNone(route_device("وصلت البيت"))

    def test_no_device_word_stays_the_laptop(self):
        for sentence in ("افتح يوتيوب", "اكتب التقرير", "البطارية كام"):
            with self.subTest(sentence=sentence):
                self.assertIsNone(route_device(sentence))

    def test_the_phone_parser_now_claims_the_word_he_used(self):
        """«بالتلفون» is بال + تلفون; the old marker only knew «تليفون»."""
        intent = phone_intents.parse("اربط بالتلفون")
        self.assertIsNotNone(intent)
        self.assertEqual(intent.tool, phone_intents.ANDROID_PAIR)

    def test_the_television_parser_is_never_asked_about_a_phone_sentence(self):
        # What the chat route does: the device word decides, then one parser runs.
        self.assertEqual(route_device("اربط بالتلفون"), "phone")
        self.assertIsNone(phone_intents.parse("اربط التلفزيون"))


# ---------------------------------------------------------------------- intents
class SentenceTests(unittest.TestCase):
    def test_changing_the_battery_settings_is_a_change_not_a_reading(self):
        intent = phone_intents.parse("غير اعدادات البطاريه في التلفون وخلي الشاشه متقفلش")
        self.assertEqual(intent.tool, phone_intents.ANDROID_STAY_AWAKE)

    def test_reading_the_battery_level_is_still_a_reading(self):
        intent = phone_intents.parse("البطارية كام في الموبايل")
        self.assertEqual(intent.tool, phone_intents.ANDROID_READ)
        self.assertEqual(intent.argument, "battery")

    def test_a_search_becomes_a_kind_and_a_topic(self):
        intent = phone_intents.parse("دور على بلانت سيل صور على الموبايل")
        self.assertEqual(intent.tool, phone_intents.ANDROID_SEARCH)
        self.assertEqual(intent.argument, "images بلانت سيل")

    def test_the_search_he_asked_for_is_not_read_as_an_app(self):
        intent = phone_intents.parse("افتح البحث واكتب بلانت سيل وهات صوره وافتحها على التلفون")
        self.assertEqual(intent.tool, phone_intents.ANDROID_SEARCH)
        self.assertIn("بلانت سيل", intent.argument)

    def test_a_link_is_opened_not_searched_as_an_app(self):
        intent = phone_intents.parse("افتح الرابط https://example.com على الموبايل")
        self.assertEqual(intent.tool, phone_intents.ANDROID_OPEN_URL)
        self.assertEqual(intent.argument, "https://example.com")

    def test_a_screen_timeout_in_minutes(self):
        intent = phone_intents.parse("مهلة الشاشة 10 على الموبايل")
        self.assertEqual(intent.tool, phone_intents.ANDROID_SCREEN_TIMEOUT)
        self.assertEqual(intent.argument, "10")

    def test_a_browser_sentence_still_belongs_to_the_browser_tool(self):
        intent = phone_intents.parse("دور علي صور قطط في متصفح الموبايل")
        self.assertEqual(intent.tool, phone_intents.ANDROID_BROWSER)


# ---------------------------------------------------------------------- service
class AppOpenTests(unittest.TestCase):
    def test_the_word_he_says_opens_the_app(self):
        runner = FakeRunner()
        result = make_service(runner).run_tool("android_app", "واتساب")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["detail"]["package"], "com.whatsapp")
        self.assertIn("monkey -p com.whatsapp", runner.flat)

    def test_the_reply_names_the_package_it_opened(self):
        result = make_service(FakeRunner()).run_tool("android_app", "انستجرام")
        line = phone_describe.describe(result, arabic=True)
        self.assertIn("com.instagram.android", line)

    def test_an_unknown_app_lists_his_own_apps_not_system_packages(self):
        result = make_service(FakeRunner()).run_tool("android_app", "برنامج مش موجود")
        self.assertEqual(result["status"], "failed")
        line = phone_describe.describe(result, arabic=True)
        self.assertIn("WhatsApp", line)
        self.assertNotIn("advanced.scientific", line)


class BatteryTests(unittest.TestCase):
    def test_changing_the_battery_settings_runs_three_commands_and_reads_back(self):
        runner = FakeRunner(**{"settings get": "1800000\n"})
        result = make_service(runner).run_tool("android_stay_awake", "keep")
        self.assertEqual(result["status"], "ok")
        self.assertIn("svc power stayon true", runner.flat)
        self.assertIn("dumpsys deviceidle whitelist +com.omniadb.host", runner.flat)
        self.assertIn("settings put system screen_off_timeout 1800000", runner.flat)
        self.assertEqual(result["detail"]["screen_timeout_minutes"], 30)

    def test_the_reply_says_what_changed_and_what_did_not(self):
        runner = FakeRunner(**{"svc power": (1, "", "error: device offline"),
                               "settings get": "600000\n"})
        result = make_service(runner).run_tool("android_stay_awake", "keep")
        self.assertEqual(result["status"], "failed")
        line = phone_describe.describe(result, arabic=True)
        self.assertIn("ماحصلش", line)
        self.assertIn("10 دقيقة", line)

    def test_turning_it_off_puts_the_timeout_back(self):
        runner = FakeRunner()
        make_service(runner).run_tool("android_stay_awake", "off")
        self.assertIn("stayon false", runner.flat)
        self.assertNotIn("deviceidle", runner.flat)

    def test_a_screen_timeout_is_clamped(self):
        runner = FakeRunner()
        make_service(runner).run_tool("android_screen_timeout", "999")
        self.assertIn("screen_off_timeout 1800000", runner.flat)

    def test_one_app_can_be_taken_out_of_doze(self):
        runner = FakeRunner()
        result = make_service(runner).run_tool("android_doze_whitelist", "com.whatsapp")
        self.assertEqual(result["status"], "ok")
        self.assertIn("whitelist +com.whatsapp", runner.flat)


class SearchTests(unittest.TestCase):
    def test_images_opens_the_images_url_then_shows_the_page(self):
        runner = FakeRunner()
        result = make_service(runner).run_tool("android_search", "images بلانت سيل")
        self.assertEqual(result["status"], "ok")
        self.assertIn("tbm=isch", result["detail"]["url"])
        self.assertIn("am start -a android.intent.action.VIEW", runner.flat)
        self.assertIn("exec-out screencap -p", runner.flat)
        self.assertTrue(result["detail"]["screenshot"])

    def test_the_reply_names_the_url_and_the_app(self):
        result = make_service(FakeRunner()).run_tool("android_search", "web cats")
        line = phone_describe.describe(result, arabic=True)
        self.assertIn("google.com/search", line)
        self.assertIn("com.android.chrome", line)

    def test_a_file_url_never_reaches_the_phone(self):
        runner = FakeRunner()
        result = make_service(runner).run_tool("android_open_url", "file:///sdcard/x.png")
        self.assertEqual(result["status"], "refused")
        self.assertNotIn("am start", runner.flat)


# -------------------------------------------------------------------------- adb
class ServerTests(unittest.TestCase):
    def test_jarvis_runs_its_own_server_off_his_port(self):
        client = adb_module.AdbClient("/fake/adb", runner=FakeRunner())
        env = client.environment()
        self.assertEqual(env["ANDROID_ADB_SERVER_PORT"], "5038")
        self.assertNotIn("ADB_SERVER_SOCKET", env)

    def test_the_port_can_be_shared_again_from_the_environment(self):
        with mock.patch.dict(os.environ, {"JARVIS_ADB_SERVER_PORT": "5037"}):
            client = adb_module.AdbClient("/fake/adb", runner=FakeRunner())
            self.assertEqual(client.environment()["ANDROID_ADB_SERVER_PORT"], "5037")

    def test_one_phone_twice_is_not_two_phones(self):
        client = adb_module.AdbClient("/fake/adb", runner=FakeRunner(**{"devices": DEVICES_TWICE}))
        device = client.pick()
        self.assertEqual(device.serial, "192.168.1.2:5555")

    def test_two_real_phones_is_a_question_not_a_guess(self):
        client = adb_module.AdbClient("/fake/adb",
                                      runner=FakeRunner(**{"devices": DEVICES_TWO_PHONES}))
        with self.assertRaises(adb_module.ManyDevices):
            client.pick()

    def test_the_saved_address_wins_when_it_is_there(self):
        client = adb_module.AdbClient("/fake/adb",
                                      runner=FakeRunner(**{"devices": DEVICES_TWO_PHONES}))
        client.serial = "192.168.1.9:5555"
        self.assertEqual(client.pick().serial, "192.168.1.9:5555")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
