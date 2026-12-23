"""The two device routers: what the panel actually calls, with the services faked.

The panel is the one place where the TV's accept prompt and the phone's six-digit
code can be shown properly, so the routes behind it are part of the feature. These
tests mount the real routers on a small app, with the services replaced, and check
the four things the panel depends on: a status that answers even when nothing is
paired, a pairing call that returns the invite sentence while it waits, the error
codes the page turns into a message, and the reply sentence on every result.
"""
from __future__ import annotations

import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from jarvis.android.service import PHONE_TOOLS
from jarvis.api.android_api import build_router as build_phone_router
from jarvis.api.tv_api import build_router as build_tv_router
from jarvis.tv.service import TV_TOOLS


class FakeTv:
    def __init__(self):
        self.paired = False
        self.calls: list[tuple] = []
        self.pair_result = {
            "status": "failed", "action": "tv.pair", "reason": "pair_timeout",
            "message": "no answer in 32s",
            "detail": {"host": "192.168.1.20", "waited_seconds": 32, "register_sent": True},
        }

    def status(self):
        if not self.paired:
            return {"status": "refused", "action": "tv.status", "reason": "not_paired",
                    "message": "No TV is paired yet.", "detail": {"paired": False}}
        return {"status": "ok", "action": "tv.status", "reason": "", "message": "",
                "detail": {"paired": True, "power_state": "Active", "host": "192.168.1.20",
                           "volume": 12, "channel": "5", "app_id": "netflix", "input_id": "HDMI_1"}}

    def saved(self):
        return {"host": "192.168.1.20" if self.paired else "", "name": "LG TV", "paired_at": ""}

    def pairing_state(self):
        return {"state": "idle"}

    def find(self, timeout=3.0):
        return {"status": "ok", "action": "tv.status", "reason": "", "message": "",
                "detail": {"found": [{"host": "192.168.1.20", "name": "LG TV"}], "count": 1}}

    start_failure: dict | None = None
    start_state = "waiting"

    def start_pairing(self, host="", wait_seconds=None):
        self.calls.append(("start_pairing", host, wait_seconds))
        if self.start_failure is not None:
            return dict(self.start_failure)
        return {"state": self.start_state, "host": "192.168.1.20",
                "started_at": "", "register_sent": True, "result": {}}

    def pair(self, host="", wait_seconds=None):
        self.calls.append(("pair", host, wait_seconds))
        if self.pair_result["status"] == "ok":
            self.paired = True
        return dict(self.pair_result)

    def forget(self):
        self.paired = False
        return {"status": "ok", "action": "tv.pair", "reason": "", "message": "",
                "detail": {"forgotten": True}}

    def run_tool(self, tool, argument="", text=""):
        self.calls.append((tool, argument, text))
        return {"status": "ok", "action": "tv.volume", "reason": "", "message": "",
                "detail": {"volume": 30}}


class FakePhone:
    def __init__(self):
        self.calls: list[tuple] = []
        self.pair_result = {"status": "ok", "action": "android.pair", "reason": "", "message": "",
                            "detail": {"address": "192.168.1.5:41235", "connected": True,
                                       "connect_port": 41235, "model": "Pixel 8"}}
        self.connect_result = {"status": "ok", "action": "android.connect", "reason": "", "message": "",
                               "detail": {"address": "192.168.1.5:40123", "connect_port": 40123,
                                          "model": "Pixel 8"}}

    def status(self):
        return {"status": "failed", "action": "android.status", "reason": "unauthorized",
                "message": "", "detail": {"state": "unauthorized", "devices": []}}

    store = type("Store", (), {"load": staticmethod(lambda: {"host": "192.168.1.5", "address": "192.168.1.5:5555"})})()

    def pair(self, host, port, code, connect_port=""):
        self.calls.append(("pair", host, port, code, connect_port))
        return dict(self.pair_result)

    def connect(self, port="", host=""):
        self.calls.append(("connect", port, host))
        return dict(self.connect_result)

    def forget(self):
        return {"status": "ok", "action": "android.pair", "reason": "", "message": "",
                "detail": {"forgotten": True}}

    def run_tool(self, tool, argument="", text=""):
        self.calls.append((tool, argument, text))
        return {"status": "ok", "action": "android.input", "reason": "", "message": "",
                "detail": {"gesture": "tap", "x": 500, "y": 800}}


def app_for(tv: FakeTv, phone: FakePhone) -> FastAPI:
    app = FastAPI()
    app.include_router(build_tv_router(tv))
    app.include_router(build_phone_router(phone))
    return app


class TvRoutesTests(unittest.TestCase):
    def setUp(self):
        self.tv = FakeTv()
        self.client = TestClient(app_for(self.tv, FakePhone()), raise_server_exceptions=False)

    def test_status_before_pairing_says_so_in_arabic(self):
        body = self.client.get("/api/tv/status").json()

        self.assertEqual(body["status"], "refused")
        self.assertIn("اربط التلفزيون", body["reply"])
        self.assertIn("pairing", body)

    def test_pairing_answers_at_once_with_the_prompt_and_does_not_wait(self):
        body = self.client.post("/api/tv/pair", json={"host": ""}).json()

        self.assertEqual(body["status"], "ok")
        self.assertTrue(body["detail"]["waiting"])
        self.assertTrue(body["detail"]["prompt_shown"])
        self.assertIn("Allow", body["invite"])
        self.assertIn("30", body["invite"])

    def test_the_page_reads_how_the_attempt_ended(self):
        self.client.post("/api/tv/pair", json={"host": ""})
        state = self.client.get("/api/tv/pairing").json()

        self.assertIn("pairing", state)
        self.assertIn(state["pairing"]["state"], {"waiting", "idle", "paired"})

    def test_a_paired_tv_reads_back(self):
        self.client.post("/api/tv/pair", json={"host": "192.168.1.20"})
        self.tv.paired = True

        body = self.client.get("/api/tv/status").json()
        self.assertEqual(body["status"], "ok")
        self.assertIn("القناة 5", body["reply"])
        self.assertEqual(body["saved"]["host"], "192.168.1.20")

    def test_a_tv_that_never_answered_gets_no_prompt_sentence(self):
        self.tv.start_failure = {
            "status": "failed", "action": "tv.pair", "reason": "offline",
            "message": "connection refused",
            "detail": {"host": "192.168.1.20", "register_sent": False,
                       "probe": {"host": "192.168.1.20", "port": 3000, "state": "refused"},
                       "found": []},
        }

        body = self.client.post("/api/tv/pair", json={"host": "192.168.1.20"}).json()

        self.assertEqual(body["invite"], "")
        self.assertIn("ما وصلش", body["reply"])
        self.assertIn("رافض الاتصال", body["reply"])

    def test_a_command_from_the_panel_runs_the_same_tool(self):
        response = self.client.post("/api/tv/command", json={"tool": "tv_volume", "argument": "30"})

        self.assertEqual(response.status_code, 200)
        self.assertIn("30", response.json()["reply"])
        self.assertEqual(self.tv.calls[-1][:2], ("tv_volume", "30"))

    def test_finding_a_tv_lists_what_is_on_the_network(self):
        body = self.client.get("/api/tv/find").json()
        self.assertEqual(body["detail"]["count"], 1)


class PhoneRoutesTests(unittest.TestCase):
    def setUp(self):
        self.phone = FakePhone()
        self.client = TestClient(app_for(FakeTv(), self.phone), raise_server_exceptions=False)

    def test_status_explains_the_unauthorized_phone(self):
        body = self.client.get("/api/android/status").json()

        self.assertEqual(body["status"], "failed")
        self.assertIn("Allow", body["reply"])
        self.assertIn("Pair device with pairing code", body["pair_help"])

    def test_pairing_takes_the_three_values_from_the_form(self):
        response = self.client.post(
            "/api/android/pair", json={"host": "192.168.1.5", "port": "37000", "code": "123456"}
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.phone.calls[-1], ("pair", "192.168.1.5", "37000", "123456", ""))
        self.assertIn("اتربط", response.json()["reply"])

    def test_a_rejected_code_comes_back_as_an_explanation_not_a_crash(self):
        self.phone.pair_result = {"status": "failed", "action": "android.pair",
                                  "reason": "code_rejected", "message": "Failed: wrong password",
                                  "detail": {}}
        response = self.client.post(
            "/api/android/pair", json={"host": "192.168.1.5", "port": "37000", "code": "000000"}
        )

        self.assertEqual(response.status_code, 409)
        self.assertIn("الكود", response.json()["detail"])

    def test_the_second_port_travels_with_the_pair_request(self):
        self.client.post(
            "/api/android/pair",
            json={"host": "192.168.1.5", "port": "37000", "code": "123456", "connect_port": "40123"},
        )
        self.assertEqual(self.phone.calls[-1][4], "40123")

    def test_a_pair_that_did_not_connect_asks_for_the_port_not_the_cable(self):
        self.phone.pair_result = {
            "status": "failed", "action": "android.pair", "reason": "pair_ok_no_connect",
            "message": "", "detail": {"host": "192.168.1.5", "tried": [{"port": 41235, "ok": False}],
                                      "mdns_ports": []},
        }
        response = self.client.post(
            "/api/android/pair", json={"host": "192.168.1.5", "port": "37000", "code": "123456"}
        )

        self.assertEqual(response.status_code, 409)
        detail = response.json()["detail"]
        self.assertIn("IP address & Port", detail)
        self.assertNotIn("كابل", detail)

    def test_connecting_from_the_panel_passes_the_port(self):
        response = self.client.post("/api/android/connect", json={"port": "40123"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.phone.calls[-1], ("connect", "40123", ""))
        self.assertIn("40123", response.json()["reply"])

    def test_a_gesture_from_the_panel_is_reported_in_words(self):
        response = self.client.post(
            "/api/android/command", json={"tool": "android_input", "argument": "tap 500 800"}
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("500", response.json()["reply"])

    def test_every_device_tool_name_is_accepted_by_the_command_route(self):
        for tool in (*TV_TOOLS, *PHONE_TOOLS):
            with self.subTest(tool=tool):
                client = TestClient(app_for(FakeTv(), FakePhone()), raise_server_exceptions=False)
                path = "/api/tv/command" if tool in TV_TOOLS else "/api/android/command"
                response = client.post(path, json={"tool": tool, "argument": ""})
                self.assertLess(response.status_code, 500, f"{tool} blew up the route")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
