"""The machine surface: every reading, every switch, and every honest refusal.

Two properties are pinned here. Each set action reports the value the machine reads
back, not the value it was sent, so a change that did not happen is a failure. And
nothing the caller says reaches a shell: a capability name is looked up in a fixed
table and a value is a number in a range or one of two words, checked before any
script runs. Everything runs against a fake shell, because this sandbox is Linux.
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from jarvis.system import controls, power, service, status
from jarvis.system.powershell import Shell, ShellResult


class FakeShell:
    """Canned script results, in order, and a record of what was asked."""

    def __init__(self, *outputs):
        self.outputs = list(outputs)
        self.scripts: list[str] = []

    def __call__(self, script, timeout=None):
        self.scripts.append(script)
        if not self.outputs:
            return ShellResult(0, "", "")
        result = self.outputs.pop(0)
        return result if isinstance(result, ShellResult) else ShellResult(0, result, "")

    @property
    def shell(self):
        return Shell(self, windows=True)


def json_out(payload) -> ShellResult:
    return ShellResult(0, json.dumps(payload), "")


class RunnerTests(unittest.TestCase):
    def test_off_windows_every_reading_says_windows_is_missing(self):
        reading = status.battery(Shell())

        self.assertFalse(reading.ok)
        self.assertIn("Windows", reading.reason)

    def test_a_broken_runner_is_a_failed_reading_not_a_crash(self):
        def explode(script, timeout=None):
            raise RuntimeError("the shell died")

        reading = status.volume(Shell(explode, windows=True))

        self.assertFalse(reading.ok)
        self.assertIn("shell died", reading.reason)

    def test_an_unknown_reading_is_named_not_guessed(self):
        reading = status.read("toaster", Shell(FakeShell(), windows=True))

        self.assertFalse(reading.ok)
        self.assertIn("toaster", reading.reason)


class ReadingTests(unittest.TestCase):
    def test_battery_percent_and_charging(self):
        shell = FakeShell(json_out({"EstimatedChargeRemaining": 78, "BatteryStatus": 2}))

        reading = status.battery(shell.shell)

        self.assertTrue(reading.ok)
        self.assertEqual(reading.value, 78)
        self.assertTrue(reading.detail["charging"])

    def test_a_desktop_has_no_battery_and_says_so(self):
        reading = status.battery(FakeShell(json_out(None)).shell)

        self.assertFalse(reading.ok)
        self.assertIn("no battery", reading.reason)

    def test_wifi_name_and_signal(self):
        shell = FakeShell("HomeNet\n", "    Signal                 : 87%\n")

        reading = status.wifi(shell.shell)

        self.assertEqual(reading.value, "HomeNet")
        self.assertEqual(reading.detail["signal"], 87)

    def test_not_connected_is_an_answer_not_a_failure(self):
        reading = status.wifi(FakeShell(ShellResult(1, "", "no profiles")).shell)

        self.assertTrue(reading.ok)
        self.assertIsNone(reading.value)
        self.assertFalse(reading.detail["connected"])

    def test_no_bluetooth_adapter_is_named(self):
        reading = status.bluetooth(FakeShell(json_out({"service": "", "devices": 0})).shell)

        self.assertFalse(reading.ok)
        self.assertIn("no bluetooth adapter", reading.reason)

    def test_bluetooth_on_when_the_radio_reports_devices(self):
        reading = status.bluetooth(FakeShell(json_out({"service": "Running", "devices": 2})).shell)

        self.assertTrue(reading.value)

    def test_volume_level_and_mute(self):
        reading = status.volume(FakeShell(json_out({"level": 55, "muted": True})).shell)

        self.assertEqual(reading.value, 55)
        self.assertTrue(reading.detail["muted"])

    def test_a_monitor_without_brightness_control_says_so(self):
        reading = status.brightness(FakeShell("").shell)

        self.assertFalse(reading.ok)
        self.assertIn("brightness", reading.reason)

    def test_disks_are_gigabytes_and_a_percentage(self):
        payload = [{"Name": "C", "Used": 300 * 1024 ** 3, "Free": 200 * 1024 ** 3}]

        reading = status.disks(FakeShell(json_out(payload)).shell)

        self.assertEqual(reading.value[0]["drive"], "C")
        self.assertEqual(reading.value[0]["free_gb"], 200.0)
        self.assertEqual(reading.value[0]["used_percent"], 60)

    def test_top_processes_are_in_megabytes(self):
        payload = [{"Name": "chrome", "Id": 42, "WorkingSet64": 900 * 1024 ** 2}]

        reading = status.processes(FakeShell(json_out(payload)).shell)

        self.assertEqual(reading.value[0]["name"], "chrome")
        self.assertEqual(reading.value[0]["memory_mb"], 900)

    def test_uptime_user_and_resolution(self):
        self.assertEqual(status.uptime(FakeShell("125\n").shell).value, 125)
        self.assertEqual(status.user(FakeShell("LAPTOP\\bashar\n").shell).value, "LAPTOP\\bashar")
        self.assertEqual(
            status.resolution(FakeShell(json_out({"width": 1920, "height": 1080, "screens": 1})).shell).value,
            "1920x1080",
        )


class SetTests(unittest.TestCase):
    def test_volume_reports_the_value_it_read_back(self):
        shell = FakeShell(ShellResult(0, "", ""), json_out({"level": 40, "muted": False}))

        change = controls.set_volume(shell.shell, 40)

        self.assertTrue(change.ok)
        self.assertEqual(change.actual, 40)
        self.assertIn("SetVolume(40)", shell.scripts[0])

    def test_a_change_the_machine_did_not_take_is_a_failure(self):
        shell = FakeShell(ShellResult(0, "", ""), json_out({"level": 12, "muted": False}))

        change = controls.set_volume(shell.shell, 40)

        self.assertFalse(change.ok)
        self.assertEqual(change.actual, 12)
        self.assertIn("still reads", change.reason)

    def test_a_volume_out_of_range_is_refused_before_any_script_runs(self):
        shell = FakeShell()

        change = controls.set_volume(shell.shell, 200)

        self.assertFalse(change.ok)
        self.assertEqual(shell.scripts, [])

    def test_mute_reads_the_muted_flag_back(self):
        shell = FakeShell(ShellResult(0, "", ""), json_out({"level": 30, "muted": True}))

        change = controls.set_mute(shell.shell, "on")

        self.assertTrue(change.ok)
        self.assertTrue(change.actual)

    def test_brightness_is_floored_above_a_black_screen(self):
        shell = FakeShell(ShellResult(0, "", ""), "5")

        change = controls.set_brightness(shell.shell, 0)

        self.assertTrue(change.ok)
        self.assertEqual(change.requested, 5)

    def test_wifi_off_reads_the_connection_back(self):
        shell = FakeShell(ShellResult(0, "", ""), ShellResult(1, "", "no profiles"))

        change = controls.set_wifi(shell.shell, "off")

        self.assertTrue(change.ok)
        self.assertIsNone(change.actual)

    def test_a_switch_that_needs_admin_says_so(self):
        shell = FakeShell(ShellResult(1, "", "Access is denied."))

        change = controls.set_bluetooth(shell.shell, "off")

        self.assertFalse(change.ok)
        self.assertIn("administrator", change.reason)

    def test_airplane_mode_turns_both_radios_off_and_reports_each(self):
        shell = FakeShell(
            ShellResult(0, "", ""), ShellResult(1, "", "no profiles"),        # wifi off
            ShellResult(0, "", ""), json_out({"service": "", "devices": 0}),  # bluetooth off
        )

        change = controls.set_airplane(shell.shell, "on")

        self.assertTrue(change.ok)
        radios = {entry["capability"]: entry["ok"] for entry in change.detail["radios"]}
        self.assertTrue(radios["wifi"])
        # No adapter at all is reported as unavailable, which is not a crash.
        self.assertFalse(radios["bluetooth"])

    def test_night_light_is_refused_with_the_reason(self):
        change = controls.set_night_light(FakeShell("present").shell, "on")

        self.assertFalse(change.ok)
        self.assertIn("Settings", change.reason)

    def test_lock_screen_runs_one_fixed_script(self):
        shell = FakeShell(ShellResult(0, "", ""))

        change = controls.lock_screen(shell.shell)

        self.assertTrue(change.ok)
        self.assertIn("LockWorkStation", shell.scripts[0])

    def test_media_names_are_a_fixed_table(self):
        self.assertTrue(controls.media(FakeShell(ShellResult(0, "", "")).shell, "next").ok)
        self.assertFalse(controls.media(FakeShell().shell, "eject").ok)

    def test_an_unknown_capability_is_refused_by_name(self):
        change = controls.set_capability("format_disk", FakeShell().shell, "yes", folder=Path("/tmp"))

        self.assertFalse(change.ok)
        self.assertIn("format_disk", change.reason)

    def test_a_screenshot_is_written_into_the_documents_folder(self):
        with TemporaryDirectory() as folder:
            with patch("jarvis.screen.capture.capture_screen_png",
                       return_value=(b"\x89PNG\r\n\x1a\nfake", {"width": 800, "height": 600})):
                change = controls.screenshot(FakeShell().shell, folder=Path(folder))
            written = Path(str(change.actual))

            self.assertTrue(change.ok)
            self.assertTrue(written.exists())
            self.assertEqual(written.suffix, ".png")
            self.assertEqual(change.detail["width"], 800)

    def test_a_screenshot_that_cannot_be_taken_says_why(self):
        from jarvis.screen.capture import ScreenCaptureError

        with patch("jarvis.screen.capture.capture_screen_png", side_effect=ScreenCaptureError("no desktop")):
            change = controls.screenshot(FakeShell().shell, folder=Path("/tmp"))

        self.assertFalse(change.ok)
        self.assertIn("no desktop", change.reason)


class PowerTests(unittest.TestCase):
    def test_each_power_action_is_one_fixed_command(self):
        for action, expected in (("shutdown", "/s"), ("restart", "/r"), ("sign_out", "/l"), ("hibernate", "/h")):
            with self.subTest(action=action):
                shell = FakeShell(ShellResult(0, "", ""))
                change = power.power_action(shell.shell, action)
                self.assertTrue(change.ok)
                self.assertIn(expected, shell.scripts[0])

    def test_an_unknown_power_action_is_refused(self):
        self.assertFalse(power.power_action(FakeShell().shell, "explode").ok)

    def test_a_process_name_with_anything_else_in_it_is_refused_before_any_command(self):
        for name in ("chrome; whoami", "..\\cmd", "a b", "$(x)", "x" * 80):
            with self.subTest(name=name):
                shell = FakeShell()
                change = power.kill_process(shell.shell, name)
                self.assertFalse(change.ok)
                self.assertEqual(shell.scripts, [], "no command may run for a bad name")

    def test_a_process_that_is_not_running_is_reported(self):
        change = power.kill_process(FakeShell(ShellResult(0, "", "")).shell, "notepad")

        self.assertFalse(change.ok)
        self.assertIn("No process", change.reason)

    def test_a_kill_is_verified_by_looking_again(self):
        shell = FakeShell(ShellResult(0, "1234\n"), ShellResult(0, "", ""), ShellResult(0, "", ""))

        change = power.kill_process(shell.shell, "notepad")

        self.assertTrue(change.ok)
        self.assertEqual(change.actual, "stopped")

    def test_a_process_that_survives_the_kill_is_a_failure(self):
        shell = FakeShell(ShellResult(0, "1234\n"), ShellResult(0, "", ""), ShellResult(0, "1234\n"))

        change = power.kill_process(shell.shell, "notepad")

        self.assertFalse(change.ok)
        self.assertIn("still running", change.reason)


class ServiceTests(unittest.TestCase):
    def test_a_status_request_returns_readings_and_names_what_is_unavailable(self):
        shell = FakeShell(
            json_out({"EstimatedChargeRemaining": 50, "BatteryStatus": 1}),
            ShellResult(1, "", "no profiles"),
            json_out({"service": "", "devices": 0}),
            json_out({"level": 20, "muted": False}),
            "",
            json_out([{"Name": "C", "Used": 1, "Free": 1}]),
            "60",
            "LAPTOP\\bashar",
            json_out({"width": 1920, "height": 1080, "screens": 1}),
        )

        result = service.run_status("all", shell.shell)

        self.assertEqual(result["status"], "ok")
        names = [reading["name"] for reading in result["detail"]["readings"]]
        self.assertIn("battery", names)
        self.assertIn("bluetooth", result["detail"]["unavailable"])

    def test_the_argument_is_a_capability_and_a_value(self):
        self.assertEqual(service.split_set_argument("volume 40"), ("volume", "40"))
        self.assertEqual(service.split_set_argument("البلوتوث on"), ("bluetooth", "on"))
        self.assertEqual(service.split_set_argument("اقفل الشاشة"), ("lock", ""))

    def test_a_set_request_runs_through_the_table(self):
        shell = FakeShell(ShellResult(0, "", ""), json_out({"level": 40, "muted": False}))

        result = service.run_set("volume 40", shell=shell.shell)

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["detail"]["actual"], 40)

    def test_an_unknown_capability_comes_back_with_the_list(self):
        result = service.run_set("toaster 3", shell=FakeShell().shell)

        self.assertEqual(result["status"], "refused")
        self.assertIn("volume", result["detail"]["known"])

    def test_a_power_word_from_his_sentence_names_the_action(self):
        self.assertEqual(service.run_power("ريستارت", shell=FakeShell(ShellResult(0, "", "")).shell)["status"], "ok")
        self.assertEqual(service.run_power("اعمل قهوة", shell=FakeShell().shell)["status"], "refused")

    def test_run_tool_refuses_a_name_that_is_not_a_system_tool(self):
        result = service.run_tool("format_disk", shell=FakeShell().shell)

        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "unknown_tool")


if __name__ == "__main__":
    unittest.main()
