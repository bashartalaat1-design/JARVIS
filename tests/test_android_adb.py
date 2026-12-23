"""The phone: ADB resolution, the four connection states, every capability, sentences.

No adb process is started here. ``AdbClient`` takes a runner, so a test answers the
argv the client would have run and checks the argv itself - which is how the parts
that matter are held: that the bundled copy is preferred over whatever is on PATH,
that "no binary", "no phone", "unauthorized" and "offline" are four different
answers, that a typed sentence never becomes a shell command, and that a capability
says it ran only when the phone answered.
"""
from __future__ import annotations

import os
import unittest
from pathlib import Path
from tempfile import mkdtemp
from unittest import mock

from jarvis.android import adb as adb_module
from jarvis.android import describe as phone_describe
from jarvis.android import intents as phone_intents
from jarvis.android.service import PhoneService, PhoneStore


class FakeAdb:
    """Answers the argv ``adb`` would have received, and records it."""

    def __init__(self, *, devices: str = "", pair: str = "", connect: str = "",
                 packages: str = "", battery: str = "", notifications: str = "",
                 screenshot: bytes = b"", wm: str = "Physical size: 1080x2400",
                 monkey: str = "Events injected: 1", fail: dict | None = None):
        self.devices_text = devices
        self.pair_text = pair
        self.connect_text = connect
        self.packages_text = packages
        self.battery_text = battery
        self.notifications_text = notifications
        self.screenshot_bytes = screenshot
        self.wm_text = wm
        self.monkey_text = monkey
        self.fail = fail or {}
        self.calls: list[list[str]] = []

    def __call__(self, args, timeout, binary):
        self.calls.append(list(args))
        joined = " ".join(args)
        for key, value in self.fail.items():
            if key in joined:
                return 1, b"" if binary else "", value
        if "devices" in args:
            return 0, self.devices_text, ""
        if args[:1] == ["pair"]:
            return (0 if "Successfully paired" in self.pair_text else 1), self.pair_text, ""
        if args[:1] == ["connect"]:
            return 0, self.connect_text, ""
        if "exec-out" in args:
            return 0, self.screenshot_bytes, ""
        if "package" in args and "list" in args:
            return 0, self.packages_text, ""
        if "monkey" in args:
            return 0, self.monkey_text, ""
        if "dumpsys" in args and "battery" in args:
            return 0, self.battery_text, ""
        if "dumpsys" in args and "notification" in args:
            return 0, self.notifications_text, ""
        if "wm" in args:
            return 0, self.wm_text, ""
        return 0, "", ""


def client(fake: FakeAdb, **kwargs) -> adb_module.AdbClient:
    return adb_module.AdbClient("/fake/adb", runner=fake, **kwargs)


DEVICES_ONE = """List of devices attached
192.168.1.5:5555       device product:husky model:Pixel_8 device:husky transport_id:1
"""
DEVICES_UNAUTHORIZED = """List of devices attached
R58M12345              unauthorized usb:1-1 transport_id:2
"""
DEVICES_OFFLINE = """List of devices attached
emulator-5554          offline transport_id:3
"""
DEVICES_NONE = "List of devices attached\n\n"


# --------------------------------------------------------------------------- resolution
class BinaryTests(unittest.TestCase):
    def test_an_explicit_path_wins(self):
        with mock.patch.object(adb_module.Path, "is_file", return_value=True):
            self.assertEqual(adb_module.find_adb("/chosen/adb"), "/chosen/adb")

    def test_the_environment_variable_is_honoured(self):
        with mock.patch.dict("os.environ", {"JARVIS_ADB": "/from/env/adb"}), \
                mock.patch.object(adb_module.Path, "is_file", return_value=True):
            self.assertEqual(adb_module.find_adb(""), "/from/env/adb")

    def test_nothing_anywhere_is_an_empty_answer_not_a_guess(self):
        with mock.patch.dict("os.environ", {"JARVIS_ADB": "", "LOCALAPPDATA": ""}), \
                mock.patch.object(adb_module.Path, "is_file", return_value=False), \
                mock.patch.object(adb_module.shutil, "which", return_value=None):
            self.assertEqual(adb_module.find_adb(""), "")

    def test_the_bundled_copy_is_preferred_over_path(self):
        """The app carries its own adb: a different one on PATH must not win."""
        bundled = adb_module.Path(adb_module.__file__).resolve().parents[3] / adb_module.BUNDLED_ADB

        def is_file(path_self):
            return str(path_self) == str(bundled)

        with mock.patch.dict("os.environ", {"JARVIS_ADB": "", "LOCALAPPDATA": ""}), \
                mock.patch.object(adb_module.Path, "is_file", is_file), \
                mock.patch.object(adb_module.shutil, "which", return_value="/usr/bin/adb"):
            self.assertEqual(adb_module.find_adb(""), str(bundled))


class BundledTests(unittest.TestCase):
    def test_the_tree_ships_its_own_adb_with_the_files_it_needs(self):
        """No download, no PATH: the phone path works on a first run without internet."""
        tools = adb_module.Path(adb_module.__file__).resolve().parents[3] / "vendor" / "platform-tools"

        self.assertTrue((tools / "adb.exe").is_file(), "vendor/platform-tools/adb.exe is missing")
        self.assertTrue((tools / "AdbWinApi.dll").is_file())
        self.assertTrue((tools / "AdbWinUsbApi.dll").is_file())
        self.assertTrue((tools / "NOTICE.txt").is_file(), "Google's notice must ship with the binaries")


class ParseTests(unittest.TestCase):
    def test_a_ready_phone_is_one_device_with_its_model(self):
        devices = adb_module.parse_devices(DEVICES_ONE)
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0].serial, "192.168.1.5:5555")
        self.assertEqual(devices[0].state, "device")
        self.assertEqual(devices[0].model, "Pixel 8")
        self.assertEqual(devices[0].transport, "wireless")
        self.assertTrue(devices[0].connected)

    def test_unauthorized_and_offline_are_their_own_states(self):
        self.assertEqual(adb_module.parse_devices(DEVICES_UNAUTHORIZED)[0].state, "unauthorized")
        self.assertEqual(adb_module.parse_devices(DEVICES_OFFLINE)[0].state, "offline")
        self.assertEqual(adb_module.parse_devices(DEVICES_NONE), [])

    def test_the_header_line_is_not_a_device(self):
        self.assertEqual(adb_module.parse_devices("List of devices attached\n"), [])


class EscapeTests(unittest.TestCase):
    def test_spaces_become_what_input_expects(self):
        self.assertEqual(adb_module.escape_input_text("hello world"), "hello%sworld")

    def test_shell_characters_are_escaped_so_they_stay_text(self):
        escaped = adb_module.escape_input_text("a;b|c&d>e")
        self.assertNotIn(";", escaped.replace("\\;", ""))
        self.assertIn("\\;", escaped)
        self.assertIn("\\|", escaped)
        self.assertIn("\\&", escaped)

    def test_arabic_is_left_alone(self):
        self.assertEqual(adb_module.escape_input_text("مرحبا"), "مرحبا")


# --------------------------------------------------------------------------- states
class StateTests(unittest.TestCase):
    def test_no_binary_is_its_own_state_and_never_runs_anything(self):
        # The tree ships its own adb, so this case is reached by there being no
        # copy anywhere - which is what find_adb answers with nothing found.
        with mock.patch.object(adb_module, "find_adb", return_value=""):
            client_ = adb_module.AdbClient("")
            state = client_.state()
        self.assertEqual(state["state"], "no_binary")

    def test_no_device(self):
        self.assertEqual(client(FakeAdb(devices=DEVICES_NONE)).state()["state"], "no_device")

    def test_unauthorized(self):
        state = client(FakeAdb(devices=DEVICES_UNAUTHORIZED)).state()
        self.assertEqual(state["state"], "unauthorized")
        self.assertEqual(state["devices"][0]["state"], "unauthorized")

    def test_offline(self):
        self.assertEqual(client(FakeAdb(devices=DEVICES_OFFLINE)).state()["state"], "offline")

    def test_connected_names_the_phone(self):
        state = client(FakeAdb(devices=DEVICES_ONE)).state()
        self.assertEqual(state["state"], "connected")
        self.assertEqual(state["device"]["model"], "Pixel 8")

    def test_a_command_with_no_phone_raises_the_reason(self):
        with self.assertRaises(adb_module.NoDevice):
            client(FakeAdb(devices=DEVICES_NONE)).pick()
        with self.assertRaises(adb_module.Unauthorized):
            client(FakeAdb(devices=DEVICES_UNAUTHORIZED)).pick()


class PairingTests(unittest.TestCase):
    def test_a_successful_pair_sends_the_address_and_the_code_once(self):
        fake = FakeAdb(pair="Successfully paired to 192.168.1.5:37000 [guid=adb-xyz]")
        answer = client(fake).pair("192.168.1.5", 37000, "123456")

        self.assertIn("address", answer)
        self.assertEqual(fake.calls[0], ["pair", "192.168.1.5:37000", "123456"])

    def test_a_rejected_code_says_the_code_was_the_problem(self):
        fake = FakeAdb(pair="Failed: Wrong password or connection was dropped.")
        with self.assertRaises(adb_module.CommandFailed) as raised:
            client(fake).pair("192.168.1.5", 37000, "000000")
        self.assertEqual(raised.exception.detail.get("reason"), "code_rejected")

    def test_an_expired_code_says_so(self):
        fake = FakeAdb(pair="Failed: pairing code expired")
        with self.assertRaises(adb_module.CommandFailed) as raised:
            client(fake).pair("192.168.1.5", 37000, "111111")
        self.assertEqual(raised.exception.detail.get("reason"), "code_rejected")

    def test_connecting_sets_the_serial_the_commands_use(self):
        fake = FakeAdb(connect="connected to 192.168.1.5:5555")
        client_ = client(fake)
        client_.connect("192.168.1.5", 5555)
        self.assertEqual(client_.serial, "192.168.1.5:5555")

    def test_a_failed_connect_is_not_reported_as_connected(self):
        fake = FakeAdb(connect="failed to connect to '10.0.0.2:5555'")
        with self.assertRaises(adb_module.CommandFailed):
            client(fake).connect("10.0.0.2", 5555)


# --------------------------------------------------------------------------- capabilities
class CapabilityTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeAdb(
            devices=DEVICES_ONE,
            packages="package:com.whatsapp\npackage:com.google.android.youtube\npackage:com.android.chrome\n",
            battery="Current Battery Service state:\n  level: 87\n  status: 2\n  temperature: 305\n  powered: true\n",
            notifications=(
                "NotificationRecord(0x01: pkg=com.whatsapp userid=0)\n"
                "  android.title=String (أحمد)\n"
                "  android.text=String (أنا جاي)\n"
                "NotificationRecord(0x02: pkg=com.android.chrome userid=0)\n"
                "  android.title=String (Chrome)\n"
                "  android.text=String (تم التحميل)\n"
            ),
            screenshot=b"\x89PNG\r\n\x1a\n" + b"0" * 64,
            wm="Physical size: 1080x2400\n",
        )
        self.client = client(self.fake)

    def test_a_tap_sends_the_two_points(self):
        self.client.tap(500, 800)
        self.assertEqual(self.fake.calls[-1][-4:], ["input", "tap", "500", "800"])

    def test_a_swipe_sends_four_points_and_a_duration(self):
        self.client.swipe(100, 900, 100, 200, 250)
        self.assertEqual(self.fake.calls[-1][-6:], ["swipe", "100", "900", "100", "200", "250"])

    def test_typing_is_escaped_and_sent_as_one_argument(self):
        self.client.type_text("hello world")
        self.assertEqual(self.fake.calls[-1][-2:], ["text", "hello%sworld"])

    def test_an_unknown_key_is_refused_before_adb_runs(self):
        before = len(self.fake.calls)
        with self.assertRaises(adb_module.AdbError):
            self.client.key("teleport")
        self.assertEqual(len(self.fake.calls), before)

    def test_the_named_keys_are_their_android_keycodes(self):
        for name, code in (("back", "4"), ("home", "3"), ("lock", "26"), ("play", "126"), ("next", "87")):
            self.client.key(name)
            self.assertEqual(self.fake.calls[-1][-2:], ["keyevent", code])

    def test_a_screenshot_is_a_png_written_to_disk(self):
        directory = Path(mkdtemp(prefix="jarvis-phone-"))
        path = self.client.screenshot(directory)

        self.assertTrue(path.exists())
        self.assertTrue(path.read_bytes().startswith(b"\x89PNG"))
        self.assertIn("exec-out", self.fake.calls[-1])

    def test_something_that_is_not_a_png_is_a_failure_not_a_file(self):
        directory = Path(mkdtemp(prefix="jarvis-phone-"))
        broken = client(FakeAdb(devices=DEVICES_ONE, screenshot=b"not a png"))
        with self.assertRaises(adb_module.CommandFailed):
            broken.screenshot(directory)
        self.assertEqual(list(directory.glob("*.png")), [])

    def test_the_battery_is_read_not_guessed(self):
        battery = self.client.battery()
        self.assertEqual(battery["level"], 87)
        self.assertEqual(battery["status"], "charging")
        self.assertEqual(battery["temperature_c"], 30.5)

    def test_the_notifications_keep_their_text(self):
        items = self.client.notifications()
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["package"], "com.whatsapp")
        self.assertIn("أحمد", items[0]["title"])
        self.assertIn("أنا جاي", items[0]["text"])

    def test_an_app_is_launched_by_package_through_monkey(self):
        self.client.launch_package("com.whatsapp")
        self.assertIn("monkey", self.fake.calls[-1])
        self.assertIn("com.whatsapp", self.fake.calls[-1])

    def test_the_screen_size_is_read(self):
        self.assertEqual(self.client.screen_size(), (1080, 2400))


# --------------------------------------------------------------------------- service
class ServiceCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(mkdtemp(prefix="jarvis-phone-svc-"))
        self.store = PhoneStore(self.root / "phone.json")

    def service(self, fake: FakeAdb) -> PhoneService:
        return PhoneService(self.store, client_factory=lambda: client(fake))


class ServiceStateTests(ServiceCase):
    def test_no_binary_says_which_one_time_step_fixes_it(self):
        service = PhoneService(self.store, client_factory=lambda: adb_module.AdbClient(""))
        with mock.patch.object(adb_module, "find_adb", return_value=""):
            result = service.status()

        self.assertEqual(result["reason"], "no_binary")
        line = phone_describe.describe(result, arabic=True)
        self.assertIn("platform-tools", line)

    def test_unauthorized_says_to_tap_allow_on_the_phone(self):
        result = self.service(FakeAdb(devices=DEVICES_UNAUTHORIZED)).status()
        self.assertEqual(result["reason"], "unauthorized")
        line = phone_describe.describe(result, arabic=True)
        self.assertIn("Allow", line)

    def test_no_device_says_the_cable_or_the_network(self):
        result = self.service(FakeAdb(devices=DEVICES_NONE)).status()
        self.assertEqual(result["reason"], "no_device")
        self.assertIn("كابل", phone_describe.describe(result, arabic=True))

    def test_no_device_also_says_that_locking_the_phone_drops_wireless_debugging(self):
        """What he hit: the connection went away when the phone locked."""
        result = self.service(FakeAdb(devices=DEVICES_NONE)).status()
        line = phone_describe.describe(result, arabic=True)

        self.assertIn("Stay awake", line)
        self.assertIn("يقفل شاشته", line)

    def test_connected_says_the_model_and_how_it_is_attached(self):
        result = self.service(FakeAdb(devices=DEVICES_ONE)).status()
        self.assertEqual(result["status"], "ok")
        line = phone_describe.describe(result, arabic=True)
        self.assertIn("Pixel 8", line)
        self.assertIn("واي فاي", line)


class ServiceCapabilityTests(ServiceCase):
    def fake(self, **kwargs) -> FakeAdb:
        base = dict(devices=DEVICES_ONE,
                    packages="package:com.whatsapp\npackage:com.google.android.youtube\n",
                    battery="  level: 55\n  status: 3\n",
                    notifications="NotificationRecord(0x01: pkg=com.whatsapp userid=0)\n"
                                  "  android.title=String (أحمد)\n",
                    screenshot=b"\x89PNG\r\n\x1a\n" + b"0" * 32)
        base.update(kwargs)
        return FakeAdb(**base)

    def test_an_app_by_the_name_he_says_is_matched_against_the_phone(self):
        result = self.service(self.fake()).run_tool("android_app", "واتساب")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["detail"]["package"], "com.whatsapp")

    def test_a_package_name_works_as_itself(self):
        result = self.service(self.fake()).run_tool("android_app", "com.google.android.youtube")
        self.assertEqual(result["detail"]["package"], "com.google.android.youtube")

    def test_an_app_the_phone_does_not_have_names_what_it_does_have(self):
        result = self.service(self.fake()).run_tool("android_app", "netflix")
        self.assertEqual(result["reason"], "not_found")
        self.assertTrue(result["detail"]["close"])

    def test_a_tap_from_chat_carries_the_points(self):
        result = self.service(self.fake()).run_tool("android_input", "tap 500 800")
        self.assertEqual(result["detail"]["gesture"], "tap")
        self.assertEqual((result["detail"]["x"], result["detail"]["y"]), (500, 800))

    def test_typing_from_chat_uses_the_text_field(self):
        result = self.service(self.fake()).run_tool("android_input", "type", "مرحبا")
        self.assertEqual(result["detail"]["chars"], len("مرحبا"))

    def test_a_media_command_maps_to_a_key(self):
        result = self.service(self.fake()).run_tool("android_input", "media play")
        self.assertEqual(result["detail"]["key"], "play")

    def test_a_gesture_it_does_not_know_is_refused(self):
        result = self.service(self.fake()).run_tool("android_input", "juggle 1 2")
        self.assertEqual(result["reason"], "invalid_argument")

    def test_the_screenshot_lands_in_the_data_folder(self):
        from jarvis.core import config

        # Pointed at a temporary folder: the app's own data folder is his, and a test
        # does not write into it.
        root = Path(mkdtemp(prefix="jarvis-phone-data-"))
        with mock.patch.object(config.settings, "data_dir", root):
            result = self.service(self.fake()).run_tool("android_screenshot")

        self.assertEqual(result["status"], "ok")
        self.assertTrue(Path(result["detail"]["path"]).exists())
        self.assertEqual(Path(result["detail"]["path"]).parent, root / "screenshots")
        self.assertIn("سكرين شوت", phone_describe.describe(result, arabic=True))

    def test_the_battery_reading_is_said_with_its_state(self):
        result = self.service(self.fake()).run_tool("android_read", "battery")
        self.assertEqual(result["detail"]["level"], 55)
        line = phone_describe.describe(result, arabic=True)
        self.assertIn("55", line)
        self.assertIn("بيفرغ", line)

    def test_the_notifications_are_listed_with_who_and_what(self):
        result = self.service(self.fake()).run_tool("android_read", "notifications")
        line = phone_describe.describe(result, arabic=True)
        self.assertIn("أحمد", line)

    def test_pairing_with_the_code_from_the_phone_stores_the_address(self):
        fake = self.fake(pair="Successfully paired to 192.168.1.5:37000", connect="connected to 192.168.1.5:5555")
        service = self.service(fake)

        result = service.run_tool("android_pair", "192.168.1.5 37000 123456")

        self.assertEqual(result["status"], "ok")
        self.assertEqual(self.store.load()["address"], "192.168.1.5:5555")
        self.assertIn("اتربط", phone_describe.describe(result, arabic=True))

    def test_pairing_with_no_code_asks_for_the_live_step_instead_of_guessing(self):
        result = self.service(self.fake()).run_tool("android_pair", "")
        self.assertEqual(result["reason"], "needs_code")
        line = phone_describe.describe(result, arabic=True)
        self.assertIn("Pair device with pairing code", line)


# --------------------------------------------------------------------------- the real process
@unittest.skipIf(os.name == "nt", "the stand-in binary is a shell script")
class RealProcessTests(unittest.TestCase):
    """The one path a fake cannot cover: the argv actually handed to a process.

    A small script stands in for adb. It records the argv it received and prints a
    ``devices -l`` listing, which is enough to prove three things: no shell is
    involved (a name with a space in it arrives as one argument), the arguments
    keep their order, and the output is parsed the same way it is parsed from a
    real adb.
    """

    def setUp(self):
        self.root = Path(mkdtemp(prefix="jarvis-adb-bin-"))
        self.log = self.root / "argv.txt"
        self.script = self.root / "adb"
        self.script.write_text(
            "#!/bin/sh\n"
            f'printf "%s\\n" "$@" > "{self.log}"\n'
            'case "$1" in\n'
            '  devices) echo "List of devices attached"; echo "R58M12345	device product:husky model:Pixel_8 device:husky transport_id:1";;\n'
            '  *) echo "ok";;\n'
            "esac\n",
            encoding="utf-8",
        )
        self.script.chmod(0o755)

    def test_the_arguments_reach_the_process_unchanged_and_unquoted(self):
        client_ = adb_module.AdbClient(str(self.script))
        client_.tap(120, 340)

        argv = self.log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(argv, ["shell", "input", "tap", "120", "340"])

    def test_a_sentence_with_a_space_stays_one_argument(self):
        client_ = adb_module.AdbClient(str(self.script))
        client_.type_text("hello there")

        argv = self.log.read_text(encoding="utf-8").splitlines()
        # The whole escaped sentence is one argv entry: the laptop's shell never
        # sees it, so nothing in it can run as a command here.
        self.assertEqual(argv[-1], "hello%sthere")
        self.assertEqual(argv[:2], ["shell", "input"])

    def test_the_devices_listing_is_read_from_a_real_process(self):
        client_ = adb_module.AdbClient(str(self.script))
        state = client_.state()

        self.assertEqual(state["state"], "connected")
        self.assertEqual(state["device"]["model"], "Pixel 8")


# --------------------------------------------------------------------------- sentences
class SentenceTests(unittest.TestCase):
    CASES = (
        ("الموبايل متوصل؟", "android_status", ""),
        ("حالة الموبايل", "android_status", ""),
        ("افتح واتساب على الموبايل", "android_app", "واتساب"),
        ("شغل يوتيوب على الموبايل", "android_app", "يوتيوب"),
        ("دوس على الموبايل عند 500 800", "android_input", "tap 500 800"),
        ("اسحب على الموبايل من 100 900 100 200", "android_input", "swipe 100 900 100 200"),
        ("ارجع على الموبايل", "android_input", "key back"),
        ("اقفل الموبايل", "android_input", "key lock"),
        ("شغل الموسيقى على الموبايل", "android_input", "media play"),
        ("صور الشاشة من الموبايل", "android_screenshot", ""),
        ("البطارية كام في الموبايل", "android_read", "battery"),
        ("الإشعارات على الموبايل", "android_read", "notifications"),
        ("اربط الموبايل", "android_pair", ""),
    )

    def test_his_sentences_reach_the_right_tool(self):
        for sentence, tool, argument in self.CASES:
            with self.subTest(sentence=sentence):
                parsed = phone_intents.parse(sentence)
                self.assertIsNotNone(parsed, f"{sentence} was not recognised")
                self.assertEqual(parsed.tool, tool)
                self.assertEqual(parsed.argument, argument)

    def test_the_pairing_sentence_can_carry_the_three_values(self):
        parsed = phone_intents.parse("اربط الموبايل 192.168.1.5 37000 123456")
        self.assertEqual(parsed.tool, "android_pair")
        self.assertEqual(parsed.argument, "192.168.1.5 37000 123456")

    def test_typing_says_the_words(self):
        parsed = phone_intents.parse("اكتب على الموبايل: أنا في البيت")
        self.assertEqual(parsed.tool, "android_input")
        self.assertTrue(parsed.argument.startswith("type "))
        self.assertIn("أنا في البيت", parsed.argument)

    def test_a_pc_command_is_not_a_phone_command(self):
        for sentence in ("افتح واتساب", "صور الشاشة", "البطارية كام", "دوس على حفظ"):
            with self.subTest(sentence=sentence):
                self.assertIsNone(phone_intents.parse(sentence))

    def test_a_send_is_not_a_phone_command_even_with_a_name(self):
        self.assertIsNone(phone_intents.parse("ابعت لأحمد: أنا جاي"))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()


class TwoPortFakeAdb:
    """adb where pairing and connecting are different ports, as on Android 11+."""

    def __init__(self, *, pair_ok: bool = True, connect_ok_ports=(41235,), mdns_port: int | None = 41235,
                 devices_before: str = "", packages: str = "package:com.whatsapp\n"):
        self.pair_ok = pair_ok
        self.connect_ok_ports = set(connect_ok_ports)
        self.mdns_port = mdns_port
        self.devices_before = devices_before
        self.packages = packages
        self.connected: list[str] = []
        self.calls: list[list[str]] = []

    def __call__(self, args, timeout, binary):
        self.calls.append(list(args))
        if "devices" in args:
            lines = ["List of devices attached"]
            if self.devices_before:
                lines.append(self.devices_before)
            for address in self.connected:
                lines.append(f"{address}	device product:husky model:Pixel_8 device:husky")
            return 0, "\n".join(lines) + "\n", ""
        if args[:1] == ["pair"]:
            text = "Successfully paired to 192.168.1.5:37000" if self.pair_ok else "Failed: wrong password"
            return (0 if self.pair_ok else 1), text, ""
        if args[:1] == ["connect"]:
            address = args[1]
            port = int(address.rsplit(":", 1)[1])
            if port in self.connect_ok_ports:
                self.connected.append(address)
                return 0, f"connected to {address}", ""
            return 1, f"failed to connect to {address}", ""
        if "mdns" in args:
            if self.mdns_port is None:
                return 0, "List of discovered mdns services\n", ""
            return 0, (
                "List of discovered mdns services\n"
                f"adb-ABC123-XyZ\t_adb-tls-connect._tcp.\t192.168.1.5:{self.mdns_port}\n"
            ), ""
        if "package" in args and "list" in args:
            return 0, self.packages, ""
        return 0, "", ""


class TwoPortPairingTests(ServiceCase):
    def service(self, fake):
        return PhoneService(self.store, client_factory=lambda: adb_module.AdbClient("/fake/adb", runner=fake))

    def test_a_pair_that_connects_on_the_advertised_port_is_connected(self):
        fake = TwoPortFakeAdb()
        result = self.service(fake).run_tool("android_pair", "192.168.1.5 37000 123456")

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["detail"]["connect_port"], 41235)
        saved = self.store.load()
        self.assertEqual(saved["address"], "192.168.1.5:41235")
        self.assertFalse(saved["needs_connect_port"])
        self.assertIn("اتربط", phone_describe.describe(result, arabic=True))

    def test_the_pairing_port_is_never_used_as_the_connect_port(self):
        fake = TwoPortFakeAdb(connect_ok_ports=())
        self.service(fake).run_tool("android_pair", "192.168.1.5 37000 123456")

        connects = [call for call in fake.calls if call[:1] == ["connect"]]
        self.assertTrue(connects)
        for call in connects:
            self.assertNotIn(":37000", call[1])

    def test_a_pair_that_cannot_connect_asks_for_the_connect_port_not_the_cable(self):
        fake = TwoPortFakeAdb(connect_ok_ports=(), mdns_port=None)
        result = self.service(fake).run_tool("android_pair", "192.168.1.5 37000 123456")

        self.assertEqual(result["reason"], "pair_ok_no_connect")
        line = phone_describe.describe(result, arabic=True)
        self.assertIn("IP address & Port", line)
        self.assertIn("الربط نجح", line)
        self.assertNotIn("كابل", line)
        self.assertNotIn("Allow USB debugging", line)
        self.assertTrue(self.store.load()["needs_connect_port"])

    def test_the_connect_port_he_reads_off_the_phone_is_tried_first(self):
        fake = TwoPortFakeAdb(connect_ok_ports=(40123,), mdns_port=None)
        service = self.service(fake)
        service.run_tool("android_pair", "192.168.1.5 37000 123456")

        result = service.run_tool("android_connect", "40123")

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["detail"]["connect_port"], 40123)
        self.assertEqual(self.store.load()["connect_port"], 40123)

    def test_a_port_that_changed_is_found_again_by_connecting(self):
        fake = TwoPortFakeAdb(connect_ok_ports=(40123,), mdns_port=40123)
        service = self.service(fake)
        self.store.save({"host": "192.168.1.5", "address": "192.168.1.5:41235",
                         "connect_port": 41235, "needs_connect_port": True})

        result = service.run_tool("android_connect", "")

        self.assertEqual(result["status"], "ok")
        self.assertEqual(self.store.load()["connect_port"], 40123)

    def test_status_after_a_failed_connect_says_the_port_and_not_the_cable(self):
        fake = TwoPortFakeAdb(connect_ok_ports=(), mdns_port=None)
        service = self.service(fake)
        self.store.save({"host": "192.168.1.5", "address": "", "connect_port": 0,
                         "needs_connect_port": True})

        result = service.status()
        line = phone_describe.describe(result, arabic=True)

        self.assertIn("IP address & Port", line)
        self.assertNotIn("كابل", line)

    def test_mdns_names_the_port_the_phone_is_listening_on(self):
        fake = TwoPortFakeAdb(mdns_port=41235)
        client_ = adb_module.AdbClient("/fake/adb", runner=fake)

        self.assertEqual(client_.mdns_connect_ports("192.168.1.5"), [41235])
        self.assertEqual(client_.mdns_connect_ports("10.9.9.9"), [])

    def test_connecting_without_a_pairing_says_to_pair_first(self):
        result = self.service(TwoPortFakeAdb()).run_tool("android_connect", "41235")
        self.assertEqual(result["reason"], "not_paired")

    def test_the_sentence_for_connecting_names_the_port(self):
        parsed = phone_intents.parse("وصل الموبايل 41235")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.tool, "android_connect")
        self.assertEqual(parsed.argument, "41235")
