"""Tests for jarvis.android.browse: a search is a URL, not a keyboard."""

from __future__ import annotations

import struct
import subprocess
from pathlib import Path

import pytest

from jarvis.android import adb_server
from jarvis.android.adb_server import Adb
from jarvis.android.browse import (
    describe,
    is_openable,
    open_url,
    png_size,
    search_and_show,
    search_url,
    screenshot,
)


def make_png(width=1080, height=2400) -> bytes:
    header = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">II", width, height) + b"\x08\x06\x00\x00\x00"
    return header + struct.pack(">I", 13) + b"IHDR" + ihdr + b"\x00\x00\x00\x00"


class FakeRunner:
    def __init__(self, responses, binary=None):
        self.calls = []
        self.responses = responses
        self.binary = binary

    def __call__(self, argv, env, timeout):
        self.calls.append(list(argv))
        joined = " ".join(argv)
        for matcher, code, out, err in self.responses:
            if matcher in joined:
                return subprocess.CompletedProcess(list(argv), code, out, err)
        return subprocess.CompletedProcess(list(argv), 0, "", "")

    @property
    def flat(self):
        return " | ".join(" ".join(c[1:]) for c in self.calls)


def make_adb(runner, monkeypatch, binary=None):
    monkeypatch.setattr(adb_server, "port_open", lambda port, **kw: False)
    return Adb(
        "C:/JARVIS/vendor/platform-tools/adb.exe",
        port=5038,
        environ={"PATH": ""},
        runner=runner,
        binary_runner=binary,
    )


# --------------------------------------------------------------------- urls


def test_a_web_search_is_a_google_url():
    assert search_url("بلانت سيل") == (
        "https://www.google.com/search?q=%D8%A8%D9%84%D8%A7%D9%86%D8%AA+%D8%B3%D9%8A%D9%84"
    )


def test_images_are_the_same_search_with_tbm_isch():
    url = search_url("بلانت سيل", "images")
    assert "tbm=isch" in url
    assert url.startswith("https://www.google.com/search?q=")


def test_the_other_kinds_build_their_own_urls():
    assert search_url("python", "youtube").startswith("https://www.youtube.com/results?search_query=python")
    assert search_url("الجيزة", "maps").startswith("https://www.google.com/maps/search/?api=1&query=")
    assert search_url("whatsapp", "play").startswith("https://play.google.com/store/search?q=whatsapp")


def test_an_empty_search_is_refused():
    with pytest.raises(ValueError):
        search_url("   ")


def test_an_unknown_kind_is_refused():
    with pytest.raises(ValueError):
        search_url("x", "torrent")


def test_only_a_web_page_can_be_opened():
    assert is_openable("https://www.google.com/search?q=a&tbm=isch")
    assert not is_openable("file:///sdcard/secret.txt")
    assert not is_openable("intent://scan/#Intent;end")
    assert not is_openable("javascript:alert(1)")


# --------------------------------------------------------------------- open


def test_open_url_uses_view_and_reports_the_app_that_took_it(monkeypatch):
    runner = FakeRunner(
        [("am start", 0, "Starting: Intent { act=android.intent.action.VIEW dat=https://... }\n"
                        "Status: ok\nActivity: com.android.chrome/.Main\ncmp=com.android.chrome/.Main", "")]
    )
    opened = open_url(make_adb(runner, monkeypatch), "S", "https://www.google.com/search?q=test")
    assert opened.ok
    assert opened.handler == "com.android.chrome"
    assert "am start -a android.intent.action.VIEW -d" in runner.flat


def test_the_url_is_quoted_for_the_phones_own_shell(monkeypatch):
    runner = FakeRunner([("am start", 0, "Status: ok", "")])
    open_url(make_adb(runner, monkeypatch), "S", "https://www.google.com/search?q=a&tbm=isch")
    command = runner.calls[-1]
    assert command[-1].startswith("'") and command[-1].endswith("'")
    assert "&tbm=isch" in command[-1]


def test_a_file_url_never_reaches_the_phone(monkeypatch):
    runner = FakeRunner([])
    opened = open_url(make_adb(runner, monkeypatch), "S", "file:///sdcard/x.png")
    assert not opened.ok
    assert opened.reason == "bad_url"
    assert runner.calls == []


def test_am_error_is_reported_not_swallowed(monkeypatch):
    runner = FakeRunner([("am start", 0, "Error: Activity not started, unable to resolve Intent", "")])
    opened = open_url(make_adb(runner, monkeypatch), "S", "https://example.com")
    assert not opened.ok
    assert "unable to resolve" in opened.detail


# -------------------------------------------------------------- screenshot


def test_a_png_is_checked_and_saved(monkeypatch, tmp_path):
    binary = lambda argv, env, timeout: subprocess.CompletedProcess(list(argv), 0, make_png(), b"")
    adb = make_adb(FakeRunner([]), monkeypatch, binary=binary)
    shot = screenshot(adb, "S", tmp_path, name="shot.png")
    assert shot.ok
    assert (shot.width, shot.height) == (1080, 2400)
    assert Path(shot.path).read_bytes().startswith(b"\x89PNG")


def test_an_error_page_is_not_handed_back_as_an_image(monkeypatch, tmp_path):
    binary = lambda argv, env, timeout: subprocess.CompletedProcess(
        list(argv), 0, b"error: device offline\n", b""
    )
    adb = make_adb(FakeRunner([]), monkeypatch, binary=binary)
    shot = screenshot(adb, "S", tmp_path)
    assert not shot.ok
    assert shot.reason == "not_png"


def test_png_size_reads_the_header_and_nothing_else():
    assert png_size(make_png(720, 1600)) == (720, 1600)
    assert png_size(b"not a png at all, really not") is None


# ------------------------------------------------------------------- search


def test_search_opens_the_images_url_then_takes_the_picture(monkeypatch, tmp_path):
    runner = FakeRunner([("am start", 0, "cmp=com.android.chrome/.Main", "")])
    binary_calls = []

    def binary(argv, env, timeout):
        binary_calls.append(list(argv))
        return subprocess.CompletedProcess(list(argv), 0, make_png(), b"")

    adb = make_adb(runner, monkeypatch, binary=binary)

    report = search_and_show(
        adb, "S", "بلانت سيل", kind="images", folder=tmp_path, sleep=lambda seconds: None
    )

    assert report.ok
    assert "tbm=isch" in report.url
    assert report.shot is not None and report.shot.ok
    assert "am start -a android.intent.action.VIEW -d" in runner.flat
    assert any("exec-out" in call and "screencap" in call for call in binary_calls)


def test_the_sentence_names_the_url_the_app_and_the_picture(monkeypatch, tmp_path):
    runner = FakeRunner([("am start", 0, "cmp=com.android.chrome/.Main", "")])
    binary = lambda argv, env, timeout: subprocess.CompletedProcess(list(argv), 0, make_png(1080, 2400), b"")
    adb = make_adb(runner, monkeypatch, binary=binary)
    report = search_and_show(adb, "S", "بلانت سيل", kind="images", folder=tmp_path, sleep=lambda s: None)
    sentence = describe(report)
    assert "بلانت سيل" in sentence
    assert "google.com/search" in sentence
    assert "com.android.chrome" in sentence
    assert "1080×2400" in sentence


def test_a_search_that_could_not_open_says_so_and_takes_no_picture(monkeypatch, tmp_path):
    runner = FakeRunner([("am start", 0, "Error: Activity not started", "")])
    binary = lambda argv, env, timeout: subprocess.CompletedProcess(list(argv), 0, make_png(), b"")
    adb = make_adb(runner, monkeypatch, binary=binary)
    report = search_and_show(adb, "S", "x", folder=tmp_path, sleep=lambda s: None)
    assert not report.ok
    assert report.shot is None
    assert "مااتفتحش" in describe(report)


def test_a_page_that_opened_but_a_shot_that_failed_is_reported_as_two_facts(monkeypatch, tmp_path):
    runner = FakeRunner([("am start", 0, "cmp=com.android.chrome/.Main", "")])
    binary = lambda argv, env, timeout: subprocess.CompletedProcess(list(argv), 0, b"", b"")
    adb = make_adb(runner, monkeypatch, binary=binary)
    report = search_and_show(adb, "S", "x", folder=tmp_path, sleep=lambda s: None)
    assert report.ok
    assert report.shot is not None and not report.shot.ok
    assert "ماجتش" in describe(report)
