"""The wider phone surface: every capability, how it is done, and what blocked it.

No adb process runs here either: ``AdbClient`` takes a runner, so each test answers
the argv adb would have received and checks the argv itself. What is held down:

* each direct capability really sends the command its row claims;
* a capability Android removed (clipboard, sometimes bluetooth, airplane, ringer)
  comes back blocked with a reason, never as a success;
* every one of these is reachable from a normal sentence, and the sentence needs
  the phone word;
* installing and uninstalling are the confirm tier, and nothing else new is.
"""
from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import mkdtemp
from unittest import mock
from urllib.parse import quote

from jarvis.android import actions as phone_actions
from jarvis.android import adb as adb_module
from jarvis.android import describe as phone_describe
from jarvis.android import intents as phone_intents
from jarvis.android.service import PhoneService, PhoneStore

DEVICES_ONE = """List of devices attached
192.168.1.5:5555       device product:husky model:Pixel_8 device:husky transport_id:1
"""


class FakeRunner:
    """Answers the argv adb would have received, and records it."""

    def __init__(self, *, fail: dict | None = None, output: dict | None = None):
        self.fail = dict(fail or {})
        self.output = dict(output or {})
        self.calls: list[list[str]] = []

    def __call__(self, args, timeout, binary):
        self.calls.append(list(args))
        joined = " ".join(args)
        for key, value in self.fail.items():
            if key in joined:
                return 1, b"" if binary else "", value
        for key, value in self.output.items():
            if key in joined:
                return 0, value, ""
        if "devices" in args:
            return 0, DEVICES_ONE, ""
        if "packages" in args and "list" in args:
            return 0, "package:com.whatsapp\npackage:com.android.chrome\n", ""
        return 0, "", ""

    def last(self) -> list[str]:
        return self.calls[-1]


def client(runner: FakeRunner) -> adb_module.AdbClient:
    return adb_module.AdbClient("/fake/adb", runner=runner)


class ServiceCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(mkdtemp(prefix="jarvis-phone-wide-"))
        self.store = PhoneStore(self.root / "phone.json")

    def service(self, runner: FakeRunner) -> PhoneService:
        return PhoneService(self.store, client_factory=lambda: client(runner))


# --------------------------------------------------------------------------- apps
class AppTests(unittest.TestCase):
    def test_force_stop_is_one_am_command(self):
        runner = FakeRunner()
        answer = phone_actions.force_stop(client(runner), "com.whatsapp")

        self.assertEqual(answer["how"], "direct")
        self.assertIn("am", runner.last())
        self.assertIn("force-stop", runner.last())
        self.assertIn("com.whatsapp", runner.last())

    def test_install_takes_a_real_apk_and_says_when_the_file_is_not_one(self):
        runner = FakeRunner(output={"install": "Performing Streamed Install\nSuccess"})
        apk = self.root_apk()
        answer = phone_actions.install_apk(client(runner), str(apk))

        self.assertEqual(answer["name"], "probe.apk")
        self.assertIn("install", runner.last())
        self.assertIn("-r", runner.last())

        with self.assertRaises(phone_actions.CapabilityFailed) as caught:
            phone_actions.install_apk(client(runner), str(apk.with_suffix(".txt")))
        self.assertEqual(caught.exception.reason, "not_an_apk")

        with self.assertRaises(phone_actions.CapabilityFailed) as missing:
            phone_actions.install_apk(client(runner), str(apk.parent / "nope.apk"))
        self.assertEqual(missing.exception.reason, "file_not_found")

    def root_apk(self) -> Path:
        folder = Path(mkdtemp(prefix="jarvis-apk-"))
        apk = folder / "probe.apk"
        apk.write_bytes(b"PK\x03\x04 not really an apk")
        (folder / "probe.txt").write_text("not an apk")
        return apk

    def test_install_that_the_phone_refuses_is_a_failure_not_a_success(self):
        runner = FakeRunner(fail={"install": "Failure [INSTALL_FAILED_INSUFFICIENT_STORAGE]"})
        with self.assertRaises(phone_actions.CapabilityFailed) as caught:
            phone_actions.install_apk(client(runner), str(self.root_apk()))
        self.assertEqual(caught.exception.reason, "install_failed")

    def test_uninstall_removes_by_package(self):
        runner = FakeRunner(output={"uninstall": "Success"})
        phone_actions.uninstall(client(runner), "com.whatsapp")
        self.assertIn("uninstall", runner.last())
        self.assertIn("com.whatsapp", runner.last())

    def test_list_counts_third_party_packages(self):
        runner = FakeRunner()
        answer = phone_actions.list_third_party(client(runner))
        self.assertEqual(answer["packages"], ["com.android.chrome", "com.whatsapp"])
        self.assertEqual(answer["count"], 2)


# --------------------------------------------------------------------------- settings
class SettingTests(unittest.TestCase):
    def test_brightness_writes_the_level_and_leaves_auto_mode(self):
        runner = FakeRunner()
        phone_actions.set_brightness(client(runner), "120")

        joined = [" ".join(call) for call in runner.calls]
        self.assertTrue(any(line.endswith("settings put system screen_brightness_mode 0")
                            for line in joined), joined)
        self.assertTrue(any(line.endswith("settings put system screen_brightness 120")
                            for line in joined), joined)

    def test_brightness_auto_and_the_bad_value(self):
        runner = FakeRunner()
        self.assertEqual(phone_actions.set_brightness(client(runner), "auto")["brightness"], "auto")
        with self.assertRaises(phone_actions.CapabilityFailed):
            phone_actions.set_brightness(client(runner), "bright")

    def test_volume_uses_media_session_for_the_named_stream(self):
        runner = FakeRunner()
        answer = phone_actions.set_volume(client(runner), "ring", "4")

        self.assertEqual(answer["stream"], "ring")
        self.assertIn("media_session", " ".join(runner.last()))
        self.assertIn("--stream", runner.last())
        self.assertIn("2", runner.last())

    def test_volume_falls_back_to_keyevents_when_the_command_is_missing(self):
        runner = FakeRunner(fail={"media_session": "Unknown command: media_session"})
        answer = phone_actions.set_volume(client(runner), "music", "3")

        self.assertEqual(answer.get("fallback"), "keyevent")
        self.assertTrue(any("keyevent" in call for call in runner.calls))

    def test_ringer_sets_the_mode_or_says_what_blocked_it(self):
        runner = FakeRunner()
        self.assertEqual(phone_actions.set_ringer(client(runner), "vibrate")["ringer"], "vibrate")
        self.assertIn("set-ringer-mode", " ".join(runner.last()))

        blocked = FakeRunner(fail={"set-ringer-mode": "Error: java.lang.SecurityException"})
        with self.assertRaises(phone_actions.Blocked) as caught:
            phone_actions.set_ringer(client(blocked), "silent")
        self.assertEqual(caught.exception.reason, "ringer_blocked")
        self.assertIn("رنين", caught.exception.why_ar)

    def test_wifi_is_one_svc_command(self):
        runner = FakeRunner()
        answer = phone_actions.toggle_radio(client(runner), "wifi", "on")

        self.assertEqual(answer["radio"], "wifi")
        self.assertTrue(any(" ".join(call).endswith("svc wifi enable") for call in runner.calls))

    def test_bluetooth_and_airplane_say_what_blocked_them(self):
        for radio, reason in (("bluetooth", "bluetooth_blocked"), ("airplane", "airplane_blocked")):
            runner = FakeRunner(fail={"svc bluetooth" if radio == "bluetooth" else "airplane-mode":
                                      "Error: not allowed"})
            with self.assertRaises(phone_actions.Blocked) as caught:
                phone_actions.toggle_radio(client(runner), radio, "on")
            self.assertEqual(caught.exception.reason, reason)
            self.assertTrue(caught.exception.why_ar)

    def test_a_settings_screen_opens_its_own_activity(self):
        runner = FakeRunner()
        answer = phone_actions.open_settings_screen(client(runner), "wifi")

        self.assertEqual(answer["activity"], "com.android.settings.wifi.WifiSettings")
        self.assertIn("am", runner.last())

    def test_an_unknown_settings_name_opens_settings_not_a_made_up_activity(self):
        runner = FakeRunner()
        answer = phone_actions.open_settings_screen(client(runner), "kettles")
        self.assertEqual(answer["activity"], "com.android.settings")


# --------------------------------------------------------------------------- browser, dial, whatsapp
class OpenTests(unittest.TestCase):
    def test_a_search_becomes_a_percent_encoded_google_url(self):
        runner = FakeRunner()
        answer = phone_actions.open_browser(client(runner), "صور قطط")

        self.assertEqual(answer["url"],
                         "https://www.google.com/search?q=" + quote("صور قطط", safe=""))
        self.assertIn(answer["url"], runner.last())

    def test_a_full_url_is_opened_as_it_is(self):
        runner = FakeRunner()
        answer = phone_actions.open_browser(client(runner), "https://example.com/a b")
        self.assertEqual(answer["url"], "https://example.com/a b")

    def test_dial_opens_the_dialler_with_the_number_and_does_not_call(self):
        runner = FakeRunner()
        answer = phone_actions.dial(client(runner), "+20 122 181 1344")

        self.assertEqual(answer["number"], "+201221811344")
        self.assertFalse(answer["placed"])
        self.assertIn("tel:+201221811344", runner.last())
        self.assertIn("android.intent.action.DIAL", runner.last())

    def test_a_whatsapp_chat_opens_with_the_words_typed_and_unsent(self):
        runner = FakeRunner()
        answer = phone_actions.whatsapp_chat(client(runner), "201221811344", "أنا جاي")

        self.assertFalse(answer["sent"])
        link = runner.last()[-1]
        self.assertTrue(link.startswith("https://wa.me/201221811344?text="))
        self.assertIn(quote("أنا جاي", safe=""), link)


# --------------------------------------------------------------------------- files, recording, clipboard
class FileTests(unittest.TestCase):
    def test_push_sends_a_real_file_to_the_phone(self):
        folder = Path(mkdtemp(prefix="jarvis-push-"))
        source = folder / "note.txt"
        source.write_text("hello")
        runner = FakeRunner(output={"push": "1 file pushed."})

        answer = phone_actions.push_file(client(runner), str(source))

        self.assertEqual(answer["to"], "/sdcard/Download/note.txt")
        self.assertIn("push", runner.last())

    def test_push_of_a_missing_file_is_refused_before_adb_runs(self):
        runner = FakeRunner()
        with self.assertRaises(phone_actions.CapabilityFailed) as caught:
            phone_actions.push_file(client(runner), "/tmp/definitely-not-here.txt")
        self.assertEqual(caught.exception.reason, "file_not_found")
        self.assertEqual(runner.calls, [])

    def test_pull_takes_a_phone_path_to_a_local_folder(self):
        folder = Path(mkdtemp(prefix="jarvis-pull-"))
        runner = FakeRunner(output={"pull": "1 file pulled."})

        answer = phone_actions.pull_file(client(runner), "/sdcard/DCIM/a.jpg", str(folder))

        self.assertEqual(answer["name"], "a.jpg")
        self.assertEqual(answer["to"], str(folder / "a.jpg"))
        self.assertIn("pull", runner.last())

    def test_a_phone_path_without_a_slash_is_taken_as_sdcard(self):
        runner = FakeRunner()
        answer = phone_actions.list_files(client(runner), "Download")
        self.assertEqual(answer["path"], "/sdcard/Download")

    def test_recording_starts_in_the_background_and_stops_with_the_file(self):
        folder = Path(mkdtemp(prefix="jarvis-record-"))
        runner = FakeRunner(output={"pull": "1 file pulled."})
        recorder = phone_actions.Recorder()

        with mock.patch("subprocess.Popen") as popen:
            started = recorder.start(client(runner), seconds=30)
            self.assertTrue(started["recording"])
            self.assertEqual(popen.call_count, 1)
            argv = popen.call_args[0][0]
            self.assertIn("screenrecord", argv)
            self.assertIn("--time-limit", argv)

            with self.assertRaises(phone_actions.CapabilityFailed) as caught:
                recorder.start(client(runner), seconds=30)
            self.assertEqual(caught.exception.reason, "already_recording")

            stopped = recorder.stop(client(runner))

        self.assertFalse(stopped["recording"])
        self.assertTrue(stopped["local"].endswith(".mp4"))
        self.assertTrue(any("pkill" in call for call in runner.calls))

    def test_the_clipboard_is_blocked_with_the_android_version_that_removed_it(self):
        runner = FakeRunner(fail={"clipboard": "Error: Unknown command: clipboard"})
        for call in (phone_actions.clipboard_read, lambda c: phone_actions.clipboard_write(c, "x")):
            with self.assertRaises(phone_actions.Blocked) as caught:
                call(client(runner))
            self.assertEqual(caught.exception.reason, "clipboard_blocked")
            self.assertIn("10", caught.exception.why_ar)

    def test_storage_reads_df(self):
        runner = FakeRunner(output={"df": "Filesystem Size Used Available Use% Mounted on\n"
                                          "/dev/block/dm-4 108G 74G 34G 69% /sdcard\n"})
        answer = phone_actions.storage(client(runner))
        self.assertEqual(answer["size"], "108G")
        self.assertEqual(answer["free"], "34G")

    def test_battery_detail_adds_health_and_voltage(self):
        runner = FakeRunner(output={
            "dumpsys battery": "Current Battery Service state:\n  level: 87\n  health: 2\n"
                               "  voltage: 4321\n  technology: Li-ion\n",
            "dumpsys": "level: 87\n",
        })
        with mock.patch.object(adb_module.AdbClient, "battery",
                               return_value={"level": 87, "charging": True}):
            answer = phone_actions.battery_detail(client(runner))
        self.assertEqual(answer["health"], "good")
        self.assertEqual(answer["voltage_mv"], "4321")
        self.assertEqual(answer["level"], 87)


# --------------------------------------------------------------------------- the table
class CapabilityTableTests(unittest.TestCase):
    def test_every_capability_has_a_row_a_tier_and_a_sentence(self):
        names = [item.name for item in phone_actions.CAPABILITIES]
        self.assertEqual(len(names), len(set(names)))
        for item in phone_actions.CAPABILITIES:
            with self.subTest(name=item.name):
                self.assertIn(item.how, {phone_actions.DIRECT, phone_actions.SCREEN,
                                         phone_actions.BLOCKED})
                self.assertTrue(item.direct_command)
                self.assertTrue(item.note_ar)

    def test_the_blocked_ones_are_the_ones_android_removed(self):
        blocked = set(phone_actions.blocked_names())
        self.assertIn("clipboard_read", blocked)
        self.assertIn("clipboard_write", blocked)
        self.assertIn("play_store_install", blocked)
        self.assertIn("place_call", blocked)
        for name in ("open_app", "screenshot", "brightness", "push", "pull"):
            self.assertIn(name, phone_actions.direct_names())


# --------------------------------------------------------------------------- sentences
SENTENCES: tuple[tuple[str, str], ...] = (
    ("سطب probe.apk على الموبايل", phone_intents.ANDROID_APP_MANAGE),
    ("شيل تطبيق واتساب من الموبايل", phone_intents.ANDROID_APP_MANAGE),
    ("اقفل واتساب على الموبايل", phone_intents.ANDROID_APP_MANAGE),
    ("التطبيقات المسطبة على الموبايل", phone_intents.ANDROID_APP_MANAGE),
    ("خلي السطوع في الموبايل 120", phone_intents.ANDROID_SETTINGS),
    ("صوت الموبايل 7", phone_intents.ANDROID_SETTINGS),
    ("خلي رنين الموبايل اهتزاز", phone_intents.ANDROID_SETTINGS),
    ("شغل الواي فاي في الموبايل", phone_intents.ANDROID_SETTINGS),
    ("اقفل البلوتوث في الموبايل", phone_intents.ANDROID_SETTINGS),
    ("افتح شاشة الواي فاي في الموبايل", phone_intents.ANDROID_SETTINGS),
    ("افتح اعدادات الموبايل", phone_intents.ANDROID_SETTINGS),
    ("دور علي صور قطط في متصفح الموبايل", phone_intents.ANDROID_BROWSER),
    ("اطلب رقم 01000000000 من الموبايل", phone_intents.ANDROID_DIAL),
    ("ابعت واتساب ل 201221811344 : أنا جاي من الموبايل", phone_intents.ANDROID_WHATSAPP),
    ("افتح شات واتساب ل 201221811344 من الموبايل", phone_intents.ANDROID_WHATSAPP),
    ("انقل ملف /tmp/a.txt للموبايل", phone_intents.ANDROID_FILES),
    ("نزل ملف /sdcard/DCIM/a.jpg من الموبايل", phone_intents.ANDROID_FILES),
    ("ملفات الموبايل", phone_intents.ANDROID_FILES),
    ("سجل شاشة الموبايل 30", phone_intents.ANDROID_RECORD),
    ("وقف تسجيل الموبايل", phone_intents.ANDROID_RECORD),
    ("حط في الكليبورد الموبايل: مرحبا", phone_intents.ANDROID_CLIPBOARD),
    ("الكليبورد الموبايل", phone_intents.ANDROID_CLIPBOARD),
    ("المساحة في الموبايل", phone_intents.ANDROID_READ),
)


class SentenceTests(unittest.TestCase):
    def test_each_wide_capability_is_reachable_from_a_sentence(self):
        seen: set[str] = set()
        for sentence, expected in SENTENCES:
            with self.subTest(sentence=sentence):
                intent = phone_intents.parse(sentence)
                self.assertIsNotNone(intent, sentence)
                self.assertEqual(intent.tool, expected)
                seen.add(intent.tool)
        for tool in (phone_intents.ANDROID_APP_MANAGE, phone_intents.ANDROID_SETTINGS,
                     phone_intents.ANDROID_BROWSER, phone_intents.ANDROID_DIAL,
                     phone_intents.ANDROID_WHATSAPP, phone_intents.ANDROID_FILES,
                     phone_intents.ANDROID_RECORD, phone_intents.ANDROID_CLIPBOARD):
            self.assertIn(tool, seen)

    def test_the_same_sentence_without_the_phone_word_is_not_the_phone(self):
        for sentence in ("شيل تطبيق واتساب", "دور علي صور قطط في المتصفح",
                         "سجل الشاشة", "المساحة"):
            with self.subTest(sentence=sentence):
                self.assertIsNone(phone_intents.parse(sentence))


# --------------------------------------------------------------------------- the service wiring
class ServiceWiringTests(ServiceCase):
    def test_the_new_tools_run_through_the_name_to_method_table(self):
        runner = FakeRunner(output={"install": "Success", "uninstall": "Success",
                                    "push": "1 file pushed.", "pull": "1 file pulled.",
                                    "df": "Filesystem Size Used Available Use% Mounted on\n"
                                          "/dev/block/dm-4 108G 74G 34G 69% /sdcard\n"})
        service = self.service(runner)
        folder = Path(mkdtemp(prefix="jarvis-svc-wide-"))
        source = folder / "note.txt"
        source.write_text("hello")

        cases = (
            ("android_app_manage", "list", "ok"),
            ("android_app_manage", "stop whatsapp", "ok"),
            ("android_settings", "brightness 90", "ok"),
            ("android_browser", "cats", "ok"),
            ("android_dial", "01000000000", "ok"),
            ("android_whatsapp", "201221811344", "ok"),
            ("android_files", f"push {source}", "ok"),
            ("android_files", "list", "ok"),
            ("android_read", "storage", "ok"),
        )
        for tool, argument, status in cases:
            with self.subTest(tool=tool, argument=argument):
                result = service.run_tool(tool, argument)
                self.assertEqual(result["status"], status, result)

    def test_a_blocked_capability_answers_with_the_reason_and_no_claim(self):
        runner = FakeRunner(fail={"clipboard": "Error: Unknown command: clipboard"})
        service = self.service(runner)

        result = service.run_tool("android_clipboard", "read")
        line = phone_describe.describe(result, arabic=True)

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["reason"], "clipboard_blocked")
        self.assertIn("10", line)
        self.assertNotIn("Unknown command", line)

    def test_the_record_tool_says_start_then_stop(self):
        runner = FakeRunner(output={"pull": "1 file pulled."})
        service = self.service(runner)

        with mock.patch("subprocess.Popen"):
            started = service.run_tool("android_record", "start 30")
            self.assertEqual(started["status"], "ok")
            self.assertTrue(started["detail"]["recording"])

            stopped = service.run_tool("android_record", "stop")
        self.assertEqual(stopped["status"], "ok")
        self.assertFalse(stopped["detail"]["recording"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
