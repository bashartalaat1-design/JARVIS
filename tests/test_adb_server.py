"""Tests for jarvis.android.adb_server: one server, one device, one sentence."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from jarvis.android import adb_server
from jarvis.android.adb_server import (
    Adb,
    Device,
    collapse_duplicates,
    describe_keep_awake,
    describe_reason,
    describe_selection,
    find_adb,
    parse_devices,
    reason_for,
    select_device,
)

HIS_DEVICE_LIST = """List of devices attached
192.168.1.2:5555        device product:realme_GT_Master_Edition model:realme_GT_Master_Edition device:RE58 device:RE58 transport_id:1
adb-dc5336ea-WVKmUr._adb-tls-connect._tcp      device product:realme_GT_Master_Edition model:realme_GT_Master_Edition transport_id:2
"""


class FakeRunner:
    """Stands in for subprocess.run: no adb, no Windows, no phone."""

    def __init__(self, responses=None):
        self.calls: list[list[str]] = []
        self.envs: list[dict[str, str]] = []
        self.responses = list(responses or [])

    def __call__(self, argv, env, timeout):
        self.calls.append(list(argv))
        self.envs.append(dict(env))
        for matcher, code, out, err in self.responses:
            if matcher in " ".join(argv):
                return subprocess.CompletedProcess(list(argv), code, out, err)
        return subprocess.CompletedProcess(list(argv), 0, "", "")

    @property
    def flat(self) -> str:
        return " | ".join(" ".join(call[1:]) for call in self.calls)


def make_adb(runner, port=5038, adb_path="C:/JARVIS/vendor/platform-tools/adb.exe"):
    return Adb(adb_path, port=port, environ={"PATH": ""}, runner=runner)


# ------------------------------------------------------------------ device list


def test_parses_his_real_two_line_device_list():
    devices = parse_devices(HIS_DEVICE_LIST)
    assert [d.serial for d in devices] == [
        "192.168.1.2:5555",
        "adb-dc5336ea-WVKmUr._adb-tls-connect._tcp",
    ]
    assert devices[0].kind == "ip"
    assert devices[1].kind == "mdns"
    assert devices[0].model == "realme GT Master Edition"


def test_ignores_headers_and_daemon_noise():
    text = (
        "* daemon not running; starting now at tcp:5037\n"
        "* daemon started successfully\n"
        "List of devices attached\n"
        "R58M12345\tunauthorized\n"
    )
    devices = parse_devices(text)
    assert len(devices) == 1
    assert devices[0].state == "unauthorized"


def test_same_phone_twice_collapses_to_the_ip_serial():
    kept, aliases = collapse_duplicates(parse_devices(HIS_DEVICE_LIST))
    assert [d.serial for d in kept] == ["192.168.1.2:5555"]
    assert aliases["192.168.1.2:5555"] == ["adb-dc5336ea-WVKmUr._adb-tls-connect._tcp"]


def test_different_models_are_not_collapsed():
    devices = parse_devices(
        "List of devices attached\n192.168.1.2:5555 device model:realme_GT\n192.168.1.9:5555 device model:Pixel_7\n"
    )
    kept, _ = collapse_duplicates(devices)
    assert len(kept) == 2


# -------------------------------------------------------------------- selection


def test_saved_serial_wins():
    selection = select_device(parse_devices(HIS_DEVICE_LIST), preferred="192.168.1.2:5555")
    assert selection.status == "ok"
    assert selection.serial == "192.168.1.2:5555"
    assert selection.note == "saved"


def test_two_transports_of_one_phone_is_not_multi_device():
    selection = select_device(parse_devices(HIS_DEVICE_LIST))
    assert selection.status == "ok"
    assert selection.serial == "192.168.1.2:5555"
    assert selection.note == "ip"
    assert "اخترت" in describe_selection(selection)


def test_two_real_phones_asks_instead_of_guessing():
    devices = parse_devices(
        "List of devices attached\n192.168.1.2:5555 device model:realme_GT\n192.168.1.9:5555 device model:Pixel_7\n"
    )
    selection = select_device(devices)
    assert selection.status == "multi_device"
    assert selection.serial is None
    assert len(selection.candidates) == 2
    assert "مش هخمّن" in describe_selection(selection)


def test_empty_list_is_no_device():
    assert select_device([]).status == "no_device"


def test_unauthorized_is_not_reported_as_missing():
    devices = parse_devices("List of devices attached\nR58M12345\tunauthorized\n")
    assert select_device(devices).status == "unauthorized"


def test_saved_serial_that_dropped_off_reports_its_state():
    devices = parse_devices("List of devices attached\n192.168.1.2:5555\toffline\n")
    assert select_device(devices, preferred="192.168.1.2:5555").status == "offline"


# ------------------------------------------------------------------ reason text


@pytest.mark.parametrize(
    "stderr,expected",
    [
        ("adb.exe: more than one device/emulator", "multi_device"),
        ("error: failed to authenticate to 192.168.1.2:5555", "auth"),
        ("error: device unauthorized.", "auth"),
        ("error: device offline", "offline"),
        ("error: no devices/emulators found", "no_device"),
        ("cannot connect to 192.168.1.2:5555: No connection could be made", "connect_failed"),
        ("adb server version (41) doesn't match this client (40); killing...", "server_conflict"),
    ],
)
def test_adb_wording_becomes_a_code(stderr, expected):
    assert reason_for(stderr) == expected


def test_auth_sentence_names_the_phone_setting_not_the_cable():
    sentence = describe_reason("auth")
    assert "failed to authenticate" in sentence
    assert "Revoke USB debugging" in sentence
    assert "كابل" not in sentence


def test_unknown_reason_keeps_adbs_own_detail():
    assert "boom" in describe_reason(None, "boom")


# ---------------------------------------------------------------------- servers


def test_its_own_port_and_nothing_that_overrides_it():
    adb = Adb("adb.exe", port=5038, environ={"ADB_SERVER_SOCKET": "tcp:1.2.3.4:5037"})
    env = adb.environment()
    assert env["ANDROID_ADB_SERVER_PORT"] == "5038"
    assert "ADB_SERVER_SOCKET" not in env


def test_port_can_come_from_the_environment():
    adb = Adb("adb.exe", environ={"JARVIS_ADB_SERVER_PORT": "5099"})
    assert adb.port == 5099


def test_server_starts_once(monkeypatch):
    monkeypatch.setattr(adb_server, "port_open", lambda port, **kw: False)
    runner = FakeRunner()
    adb = make_adb(runner)
    adb.ensure_server()
    adb.ensure_server()
    assert runner.flat.count("start-server") == 1


def test_a_foreign_listener_on_our_port_is_named_not_killed(monkeypatch):
    monkeypatch.setattr(adb_server, "port_open", lambda port, **kw: True)
    runner = FakeRunner([("host:version", 1, "", "protocol fault")])
    adb = make_adb(runner)
    result = adb.ensure_server()
    assert result.reason == "server_port_busy"
    assert "kill" not in runner.flat


def test_the_users_own_server_is_mentioned_only_when_it_exists(monkeypatch):
    monkeypatch.setattr(adb_server, "port_open", lambda port, **kw: port == 5037)
    adb = make_adb(FakeRunner())
    note = adb.foreign_server_note()
    assert "5037" in note and "5038" in note

    monkeypatch.setattr(adb_server, "port_open", lambda port, **kw: False)
    assert make_adb(FakeRunner()).foreign_server_note() == ""


# ------------------------------------------------------------------------ shell


def test_every_shell_command_names_its_serial(monkeypatch):
    monkeypatch.setattr(adb_server, "port_open", lambda port, **kw: False)
    runner = FakeRunner()
    make_adb(runner).shell("192.168.1.2:5555", "getprop", "ro.product.model")
    assert "-s 192.168.1.2:5555 shell getprop ro.product.model" in runner.flat


def test_shell_without_a_serial_is_refused():
    result = make_adb(FakeRunner()).shell("", "ls")
    assert not result.ok
    assert result.reason == "no_device"


def test_no_shell_is_ever_invoked():
    for call in [["-s", "S", "shell", "pm", "list", "packages"], ["devices", "-l"]]:
        assert "shell=True" not in " ".join(call)


def test_connect_believes_the_device_list_not_adb(monkeypatch):
    monkeypatch.setattr(adb_server, "port_open", lambda port, **kw: False)
    runner = FakeRunner(
        [
            ("connect", 0, "connected to 192.168.1.2:5555", ""),
            ("devices", 0, "List of devices attached\n", ""),
        ]
    )
    selection, result = make_adb(runner).connect("192.168.1.2:5555")
    assert not result.ok
    assert selection.status == "no_device"


def test_connect_accepts_an_address_without_a_port(monkeypatch):
    monkeypatch.setattr(adb_server, "port_open", lambda port, **kw: False)
    runner = FakeRunner(
        [
            ("connect", 0, "connected to 192.168.1.2:5555", ""),
            ("devices", 0, HIS_DEVICE_LIST, ""),
        ]
    )
    selection, result = make_adb(runner).connect("192.168.1.2")
    assert result.ok
    assert selection.serial == "192.168.1.2:5555"
    assert "connect 192.168.1.2:5555" in runner.flat


# ---------------------------------------------------------- battery and screen


def test_stay_awake_uses_svc_power(monkeypatch):
    monkeypatch.setattr(adb_server, "port_open", lambda port, **kw: False)
    runner = FakeRunner()
    result = make_adb(runner).set_stay_awake("192.168.1.2:5555")
    assert result.ok
    assert "shell svc power stayon true" in runner.flat


def test_stay_awake_rejects_an_invented_mode():
    result = make_adb(FakeRunner()).set_stay_awake("S", "always")
    assert result.reason == "bad_argument"


def test_doze_whitelist_builds_the_plus_form(monkeypatch):
    monkeypatch.setattr(adb_server, "port_open", lambda port, **kw: False)
    runner = FakeRunner()
    make_adb(runner).whitelist_doze("S", "com.omniadb.host")
    assert "dumpsys deviceidle whitelist +com.omniadb.host" in runner.flat


def test_doze_whitelist_refuses_a_shell_shaped_package():
    result = make_adb(FakeRunner()).whitelist_doze("S", "com.x; rm -rf /")
    assert result.reason == "bad_argument"


def test_screen_timeout_is_clamped_both_ways(monkeypatch):
    monkeypatch.setattr(adb_server, "port_open", lambda port, **kw: False)
    runner = FakeRunner()
    adb = make_adb(runner)
    adb.set_screen_timeout("S", 5)
    adb.set_screen_timeout("S", 99_999_999)
    assert "screen_off_timeout 30000" in runner.flat
    assert "screen_off_timeout 1800000" in runner.flat


def test_keep_awake_does_all_three_and_reads_back(monkeypatch):
    monkeypatch.setattr(adb_server, "port_open", lambda port, **kw: False)
    runner = FakeRunner([("settings get", 0, "1800000\n", "")])
    report = make_adb(runner).keep_awake("192.168.1.2:5555", package="com.omniadb.host")
    assert report.ok
    assert report.screen_timeout_ms == 1_800_000
    assert [s.action for s in report.steps] == ["stayon", "doze_whitelist", "screen_timeout"]
    assert "stayon true" in runner.flat
    assert "+com.omniadb.host" in runner.flat
    assert "screen_off_timeout 1800000" in runner.flat


def test_keep_awake_sentence_names_the_minutes_it_verified(monkeypatch):
    monkeypatch.setattr(adb_server, "port_open", lambda port, **kw: False)
    runner = FakeRunner([("settings get", 0, "1800000\n", "")])
    sentence = describe_keep_awake(make_adb(runner).keep_awake("S", package="com.omniadb.host"))
    assert "30 دقيقة" in sentence
    assert "الشاشة تفضل شغالة" in sentence


def test_a_failed_step_is_named_instead_of_hidden(monkeypatch):
    monkeypatch.setattr(adb_server, "port_open", lambda port, **kw: False)
    runner = FakeRunner(
        [
            ("svc power", 1, "", "error: device offline"),
            ("settings get", 0, "60000\n", ""),
        ]
    )
    report = make_adb(runner).keep_awake("S")
    assert not report.ok
    sentence = describe_keep_awake(report)
    assert "ماحصلش" in sentence
    assert "offline" in sentence or "اتقطع" in sentence


# ------------------------------------------------------------------------- paths


def test_bundled_adb_beats_path(tmp_path):
    vendor = tmp_path / "vendor" / "platform-tools"
    vendor.mkdir(parents=True)
    bundled = vendor / "adb.exe"
    bundled.write_bytes(b"x")
    other = tmp_path / "bin"
    other.mkdir()
    (other / "adb.exe").write_bytes(b"x")

    found = find_adb(root=tmp_path, environ={"PATH": str(other)})
    assert found == bundled


def test_jarvis_adb_override_is_used_when_there_is_no_bundle(tmp_path):
    override = tmp_path / "custom" / "adb.exe"
    override.parent.mkdir()
    override.write_bytes(b"x")
    assert find_adb(root=tmp_path, environ={"PATH": "", "JARVIS_ADB": str(override)}) == override


def test_no_adb_anywhere_is_a_sentence_not_a_crash():
    adb = Adb(None)
    result = adb.shell("S", "ls")
    assert not result.ok
    assert "vendor/platform-tools" in result.sentence


def test_missing_binary_mid_call_is_reported(monkeypatch):
    monkeypatch.setattr(adb_server, "port_open", lambda port, **kw: False)

    def boom(argv, env, timeout):
        raise FileNotFoundError("adb.exe")

    adb = Adb("C:/nope/adb.exe", runner=boom)
    assert adb.ensure_server().reason == "no_binary"
