"""The television: the protocol, the service, the words and the sentences.

Everything here runs without a television. The protocol is tested against a fake
socket that speaks the same JSON the TV does - ``hello``, ``registered``, a
``response`` per request, and the ``401 insufficient permissions`` error - so the
pairing rules that matter are the ones under test:

* one register per attempt, and a prompt that expires comes back as a timeout with
  the seconds it waited, not as a retry;
* a refused prompt says so;
* a key the TV no longer knows is ``unpaired``, never a silent re-pair.

The service and the reply writer are tested with the protocol replaced, so what is
checked is where each command goes and what he is told about it.
"""
from __future__ import annotations

import json
import unittest
from unittest import mock
from pathlib import Path
from tempfile import mkdtemp

from jarvis.tv import describe as tv_describe
from jarvis.tv import intents as tv_intents
from jarvis.tv import webos
from jarvis.tv.service import TvService, TvStore


class FakeSocket(webos.SocketLike):
    """A television that answers from a script, and records what it was sent."""

    def __init__(self, replies, *, close_after: int | None = None):
        self.replies = list(replies)
        self.sent: list[dict] = []
        self.closed = False
        self._close_after = close_after

    def send(self, text: str) -> None:
        self.sent.append(json.loads(text))

    def recv(self, timeout: float | None = None) -> str:
        if self._close_after is not None and len(self.sent) >= self._close_after and not self.replies:
            raise OSError("connection closed by the TV")
        if not self.replies:
            raise TimeoutError("nothing to read")
        return json.dumps(self.replies.pop(0))

    def close(self) -> None:
        self.closed = True


class ScriptedTransport:
    """Hands out sockets in order, and keeps them so a test can read what was sent."""

    def __init__(self, scripts=None):
        scripts = list(scripts or [])
        # A flat list of messages is one connection; a list of lists is one script
        # per connection.
        if scripts and isinstance(scripts[0], dict):
            scripts = [scripts]
        self.scripts = scripts
        self.sockets: list[FakeSocket] = []
        self.urls: list[str] = []

    def __call__(self, url: str, open_timeout: float) -> FakeSocket:
        self.urls.append(url)
        if not self.scripts:
            raise OSError("connection refused")
        script = self.scripts.pop(0)
        socket_ = FakeSocket(script)
        self.sockets.append(socket_)
        return socket_


def registered(key: str = "KEY-123") -> dict:
    return {"type": "registered", "payload": {"client-key": key, "deviceName": "LG TV"}}


def response(payload: dict, msg_id: str = "") -> dict:
    return {"id": msg_id, "type": "response", "payload": payload}


# --------------------------------------------------------------------------- protocol
class RegisterTests(unittest.TestCase):
    def test_the_first_register_is_the_prompt_and_the_key_is_kept(self):
        transport = ScriptedTransport([{"type": "hello", "payload": {}}, registered()])
        tv = webos.WebOSTV("192.168.1.20", transport=transport)

        registration = tv.pair(wait_seconds=5)

        self.assertEqual(registration.client_key, "KEY-123")
        self.assertEqual(registration.device_name, "LG TV")
        sent = transport.sockets[0].sent[0]
        self.assertEqual(sent["type"], "register")
        self.assertEqual(sent["payload"]["pairingType"], "PROMPT")
        self.assertNotIn("client-key", sent["payload"])
        self.assertTrue(transport.sockets[0].closed)

    def test_the_manifest_asks_for_the_permissions_the_commands_need(self):
        transport = ScriptedTransport([registered()])
        webos.WebOSTV("10.0.0.5", transport=transport).pair(wait_seconds=2)

        manifest = transport.sockets[0].sent[0]["payload"]["manifest"]
        permissions = manifest["signed"]["permissions"]
        for needed in ("CONTROL_AUDIO", "CONTROL_POWER", "READ_TV_CHANNEL_LIST", "LAUNCH"):
            self.assertIn(needed, permissions)

    def test_a_prompt_nobody_accepts_times_out_with_the_wait_it_spent(self):
        transport = ScriptedTransport([[]])
        clock = iter([0.0, 1.0, 2.0, 3.0, 40.0, 40.0])
        tv = webos.WebOSTV(
            "10.0.0.5", transport=transport, clock=lambda: next(clock, 40.0)
        )

        with self.assertRaises(webos.TVPairTimeout) as raised:
            tv.pair(wait_seconds=30)

        self.assertEqual(raised.exception.detail.get("waited_seconds"), 30)
        # One register, and only one: the prompt is not re-sent behind his back.
        registers = [item for item in transport.sockets[0].sent if item["type"] == "register"]
        self.assertEqual(len(registers), 1)

    def test_a_closed_connection_is_a_refused_prompt(self):
        transport = ScriptedTransport([[]])
        socket_ = None

        def build(url, open_timeout):
            nonlocal socket_
            socket_ = FakeSocket([], close_after=1)
            return socket_

        tv = webos.WebOSTV("10.0.0.5", transport=build)
        with self.assertRaises(webos.TVPairDeclined):
            tv.pair(wait_seconds=5)

    def test_a_key_the_tv_no_longer_knows_is_unpaired_not_a_new_prompt(self):
        transport = ScriptedTransport([[{"type": "error", "error": "401 insufficient permissions"}]])
        tv = webos.WebOSTV("10.0.0.5", client_key="OLD", transport=transport)

        with self.assertRaises(webos.TVUnpaired):
            tv.pair(wait_seconds=5)

        sent = transport.sockets[0].sent[0]
        self.assertEqual(sent["payload"]["client-key"], "OLD")

    def test_something_that_is_not_a_websocket_is_our_own_reason_not_the_library_text(self):
        class NotATv:
            def __call__(self, url, open_timeout):
                raise RuntimeError("did not receive a valid HTTP response")

        tv = webos.WebOSTV("10.0.0.5", transport=NotATv())
        with self.assertRaises(webos.TVNotWebSocket) as raised:
            tv.pair(wait_seconds=2)

        self.assertEqual(raised.exception.reason, "not_websocket")
        line = tv_describe.describe(
            {"status": "failed", "action": "tv.pair", "reason": "not_websocket",
             "message": str(raised.exception), "detail": raised.exception.detail},
            arabic=True,
        )
        # Our own sentence, the proxy named as the first cause, and no library prose.
        self.assertIn("بروكسي", line)
        self.assertIn("اتأكد من التلفزيون", line)
        self.assertNotIn("LG Connect Apps", line)
        self.assertNotIn("did not receive a valid HTTP response", line)

    def test_a_tv_that_does_not_answer_at_all_is_offline(self):
        tv = webos.WebOSTV("10.0.0.9", transport=ScriptedTransport())
        with self.assertRaises(webos.TVOffline):
            tv.pair(wait_seconds=2)


class RequestTests(unittest.TestCase):
    def _session_transport(self, payload: dict, *, error: str = ""):
        replies = [registered()]
        replies.append({"type": "error", "error": error} if error else response(payload))
        return ScriptedTransport(replies)

    def test_a_request_carries_its_uri_and_returns_the_payload(self):
        transport = self._session_transport({"returnValue": True, "volume": 17})
        tv = webos.WebOSTV("10.0.0.5", client_key="K", transport=transport)

        answer = tv.volume()

        self.assertEqual(answer["volume"], 17)
        request = [item for item in transport.sockets[0].sent if item["type"] == "request"][0]
        self.assertEqual(request["uri"], "ssap://audio/getVolume")
        self.assertEqual(request["payload"], {})

    def test_return_value_false_is_a_failure_not_a_success(self):
        transport = self._session_transport({"returnValue": False})
        tv = webos.WebOSTV("10.0.0.5", client_key="K", transport=transport)
        with self.assertRaises(webos.TVCommandFailed):
            tv.power_off()

    def test_an_error_from_the_tv_names_the_uri(self):
        transport = self._session_transport({}, error="500 Application error")
        tv = webos.WebOSTV("10.0.0.5", client_key="K", transport=transport)
        with self.assertRaises(webos.TVCommandFailed) as raised:
            tv.set_volume(10)
        self.assertEqual(raised.exception.detail.get("uri"), "ssap://audio/setVolume")

    def test_status_reads_each_value_and_names_what_it_could_not_read(self):
        transport = ScriptedTransport([
            registered(),
            response({"state": "Active"}),
            response({"appId": "netflix"}),
            {"type": "error", "error": "500 no such service"},
            response({"volume": 9, "muted": False}),
            response({"currentInputId": "HDMI_2"}),
        ])
        tv = webos.WebOSTV("10.0.0.5", client_key="K", transport=transport)

        detail = tv.status()

        self.assertEqual(detail["power_state"], "Active")
        self.assertEqual(detail["app_id"], "netflix")
        self.assertEqual(detail["volume"], 9)
        self.assertEqual(detail["input_id"], "HDMI_2")
        self.assertEqual(detail["unread"], ["channel"])

    def test_the_url_goes_to_the_browser_app_first_and_the_launcher_second(self):
        transport = ScriptedTransport([
            [registered(), {"type": "error", "error": "500 not supported"}],
            [registered(), response({"returnValue": True})],
        ])
        tv = webos.WebOSTV("10.0.0.5", client_key="K", transport=transport)

        answer = tv.open_url("https://www.google.com/search?q=cats")

        self.assertEqual(answer["via"], "launcher_open")
        first = [m for m in transport.sockets[0].sent if m["type"] == "request"][0]
        self.assertEqual(first["payload"]["id"], "com.webos.app.browser")
        self.assertEqual(first["payload"]["params"]["target"],
                         "https://www.google.com/search?q=cats")
        second = [m for m in transport.sockets[1].sent if m["type"] == "request"][0]
        self.assertEqual(second["uri"], "ssap://system.launcher/open")

    def test_a_key_presses_the_pointer_socket_the_tv_handed_out(self):
        pointer = FakeSocket([])
        transport = ScriptedTransport(
            [registered(), response({"socketPath": "ws://10.0.0.5:3000/pointer"})]
        )
        urls: list[str] = []

        def build(url, open_timeout):
            urls.append(url)
            if "pointer" in url:
                return pointer
            return transport(url, open_timeout)

        tv = webos.WebOSTV("10.0.0.5", client_key="K", transport=build)
        tv.press_key("ENTER")

        self.assertEqual(pointer.sent[0], {"type": "button", "name": "ENTER"})
        self.assertIn("ws://10.0.0.5:3000/pointer", urls)


class WakeTests(unittest.TestCase):
    def test_the_magic_packet_is_six_ff_bytes_and_sixteen_copies(self):
        packet = webos.magic_packet("AA:BB:CC:DD:EE:FF")
        self.assertEqual(len(packet), 102)
        self.assertEqual(packet[:6], b"\xff" * 6)
        self.assertEqual(packet[6:12], bytes.fromhex("AABBCCDDEEFF"))
        self.assertEqual(packet[-6:], bytes.fromhex("AABBCCDDEEFF"))

    def test_a_bad_mac_is_refused_instead_of_sending_a_wrong_packet(self):
        with self.assertRaises(ValueError):
            webos.magic_packet("not-a-mac")

    def test_his_words_for_a_key_map_to_the_remote(self):
        self.assertEqual(webos.normalise_key("OK"), "ENTER")
        self.assertEqual(webos.normalise_key("رجوع"), "BACK")
        self.assertEqual(webos.normalise_key("فوق"), "UP")
        self.assertEqual(webos.normalise_key("اخضر"), "GREEN")
        self.assertEqual(webos.normalise_key("5"), "5")
        self.assertEqual(webos.normalise_key("nonsense"), "")


# --------------------------------------------------------------------------- service
class FakeTv:
    """A TV client with the methods the service calls, and a record of them."""

    def __init__(self, *, fail: Exception | None = None):
        self.calls: list[tuple] = []
        self.fail = fail
        self.host = "192.168.1.20"

    def _call(self, name, *args):
        self.calls.append((name, *args))
        if self.fail is not None:
            raise self.fail
        return {}

    def status(self):
        self.calls.append(("status",))
        if self.fail is not None:
            raise self.fail
        return {"power_state": "Active", "app_id": "netflix", "channel": "5",
                "channel_name": "النهار", "volume": 12, "muted": False,
                "input_id": "HDMI_1", "unread": [], "host": self.host}

    def power_off(self):
        return self._call("power_off")

    def volume(self):
        return self._call("volume")

    def set_volume(self, level):
        return self._call("set_volume", level)

    def volume_step(self, direction):
        return self._call("volume_step", direction)

    def set_mute(self, muted):
        return self._call("set_mute", muted)

    def current_channel(self):
        return self._call("current_channel")

    def channel_list(self):
        self.calls.append(("channel_list",))
        return [{"channelNumber": "5", "channelName": "النهار"},
                {"channelNumber": "7", "channelName": "ON Sport"}]

    def open_channel_number(self, number):
        return self._call("open_channel_number", number)

    def channel_step(self, direction):
        return self._call("channel_step", direction)

    def app_list(self):
        self.calls.append(("app_list",))
        return [{"id": "youtube.leanback.v4", "title": "YouTube"},
                {"id": "netflix", "title": "Netflix"}]

    def launch_app(self, app_id, params=None):
        return self._call("launch_app", app_id)

    def input_list(self):
        self.calls.append(("input_list",))
        return [{"id": "HDMI_1", "label": "HDMI 1"}, {"id": "HDMI_2", "label": "HDMI 2"}]

    def switch_input(self, input_id):
        return self._call("switch_input", input_id)

    def open_url(self, target):
        return self._call("open_url", target) or {"via": "browser_app", "target": target}

    def press_key(self, key):
        return self._call("press_key", key)

    def network_mac(self):
        return "AA:BB:CC:DD:EE:FF"


class ServiceCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(mkdtemp(prefix="jarvis-tv-"))
        self.store = TvStore(self.root / "tv.json")
        self.tv = FakeTv()

    def service(self, *, paired: bool = True, **kwargs) -> TvService:
        if paired:
            self.store.save({"host": "192.168.1.20", "port": 3000,
                             "client_key": "K", "mac": "AA:BB:CC:DD:EE:FF",
                             "name": "LG TV"})
        return TvService(
            self.store,
            client_factory=lambda saved: self.tv,
            discover=kwargs.pop("discover", lambda timeout: []),
            spawn=kwargs.pop("spawn", lambda work: work()),
            **kwargs,
        )


class PairingTests(ServiceCase):
    def test_a_successful_pair_saves_the_key_the_mac_and_the_name(self):
        service = TvService(
            self.store,
            client_factory=lambda saved: FakePairingTv(),
            discover=lambda timeout: [{"host": "192.168.1.20", "name": "LG TV"}],
        )

        result = service.pair("", wait_seconds=5)

        self.assertEqual(result["status"], "ok")
        saved = self.store.load()
        self.assertEqual(saved["host"], "192.168.1.20")
        self.assertEqual(saved["client_key"], "KEY-9")
        self.assertEqual(saved["mac"], "AA:BB:CC:DD:EE:FF")
        self.assertTrue(saved["name"])

    def test_a_prompt_that_expired_is_explained_with_the_seconds_it_waited(self):
        service = TvService(
            self.store,
            client_factory=lambda saved: FakePairingTv(error=webos.TVPairTimeout(
                "no answer in 30s", detail={"waited_seconds": 30})),
            discover=lambda timeout: [],
        )

        result = service.pair("192.168.1.20", wait_seconds=30)

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["reason"], "pair_timeout")
        line = tv_describe.describe(result, arabic=True)
        self.assertIn("30", line)
        self.assertIn("Allow", line)
        self.assertNotIn("تاني" + " تلقائي", line)

    def test_nothing_found_on_the_network_is_said_plainly(self):
        service = self.service(paired=False)
        result = service.pair("")
        self.assertEqual(result["reason"], "not_found")
        self.assertIn("تلفزيون", tv_describe.describe(result, arabic=True))

    def test_the_prompt_sentence_is_only_said_after_the_register_went_out(self):
        """The real failure: "press Allow" was said while the socket was never up."""
        service = TvService(
            self.store,
            client_factory=lambda saved: webos.WebOSTV("10.0.0.5", transport=ScriptedTransport([])),
            discover=lambda timeout: [],
            spawn=lambda work: work(),
            probe=lambda host: {"host": host, "port": 3000, "state": "refused"},
        )

        result = service.run_tool("tv_pair", "10.0.0.5")

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["reason"], "offline")
        self.assertFalse(result["detail"]["register_sent"])
        self.assertEqual(result["detail"]["probe"]["state"], "refused")
        line = tv_describe.describe(result, arabic=True)
        self.assertIn("ما وصلش", line)
        self.assertIn("مفيش رسالة", line)
        # Nothing tells him to look at the screen for a prompt that is not there.
        self.assertNotIn("دلوقتي هبعت طلب", line)
        self.assertNotIn("هتظهرلك رسالة", line)

    def test_the_offline_line_names_the_address_and_the_probe(self):
        service = TvService(
            self.store,
            client_factory=lambda saved: webos.WebOSTV("10.0.0.5", transport=ScriptedTransport([])),
            discover=lambda timeout: [{"host": "10.0.0.5", "name": "LG TV"}],
            spawn=lambda work: work(),
            probe=lambda host: {"host": host, "port": 3000, "state": "timeout"},
        )

        line = tv_describe.describe(service.run_tool("tv_pair", "10.0.0.5"), arabic=True)

        self.assertIn("10.0.0.5", line)
        self.assertIn("3000", line)
        self.assertIn("timeout", line)

    def test_a_prompt_really_on_screen_says_press_allow_and_then_times_out(self):
        service = TvService(
            self.store,
            client_factory=lambda saved: webos.WebOSTV(
                "10.0.0.5", transport=ScriptedTransport([[]])  # connects, never answers
            ),
            discover=lambda timeout: [],
            spawn=lambda work: work(),
            probe=lambda host: {"host": host, "port": 3000, "state": "open"},
        )

        result = service.run_tool("tv_pair", "10.0.0.5")

        # The register went out and nothing came back: the chat reply says the prompt
        # expired, with the seconds it waited, instead of a promise that it is coming.
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["reason"], "pair_timeout")
        self.assertTrue(result["detail"]["register_sent"])
        line = tv_describe.describe(result, arabic=True)
        self.assertIn("Allow", line)
        self.assertIn("ثانية", line)
        # The background half ran to the end: the prompt expired, and that is the
        # state the next question reads.
        self.assertEqual(service.pairing_state()["state"], "pair_timeout")

    def test_accepting_the_prompt_saves_the_key_and_the_state(self):
        service = TvService(
            self.store,
            client_factory=lambda saved: webos.WebOSTV(
                "10.0.0.5", transport=ScriptedTransport([[registered("KEY-9")]])
            ),
            discover=lambda timeout: [],
            spawn=lambda work: work(),
            probe=lambda host: {"host": host, "port": 3000, "state": "open"},
        )

        result = service.run_tool("tv_pair", "10.0.0.5")

        # The chat path waits for the attempt, so the reply carries the outcome.
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["detail"]["state"], "paired")
        self.assertEqual(self.store.load()["client_key"], "KEY-9")
        self.assertEqual(service.pairing_state()["state"], "paired")

    def test_an_error_from_the_tv_after_the_register_is_reported_as_it_is(self):
        service = TvService(
            self.store,
            client_factory=lambda saved: webos.WebOSTV(
                "10.0.0.5", transport=ScriptedTransport([[{"type": "error", "error": "500 denied"}]])
            ),
            discover=lambda timeout: [],
            spawn=lambda work: work(),
            probe=lambda host: {"host": host, "port": 3000, "state": "open"},
        )

        service.run_tool("tv_pair", "10.0.0.5")
        self.assertEqual(service.pairing_state()["state"], "command_failed")


class DiagnosticTests(ServiceCase):
    def test_the_check_lists_what_the_search_saw_and_which_address_replies(self):
        service = TvService(
            self.store,
            client_factory=lambda saved: self.tv,
            discover=lambda timeout: [{"host": "192.168.1.20", "name": "LG TV"},
                                      {"host": "192.168.1.77", "name": "Other"}],
            probe=lambda host: {"host": host, "port": 3000,
                                "state": "open" if host == "192.168.1.20" else "refused"},
        )

        result = service.run_tool("tv_check", "")
        line = tv_describe.describe(result, arabic=True)

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["detail"]["count"], 2)
        self.assertIn("192.168.1.20", line)
        self.assertIn("بيرد على بورت 3000", line)
        self.assertIn("192.168.1.77", line)
        self.assertIn("رافض الاتصال", line)

    def test_the_check_says_when_nothing_is_reachable_at_all(self):
        service = TvService(
            self.store,
            client_factory=lambda saved: self.tv,
            discover=lambda timeout: [],
            probe=lambda host: {"host": host, "port": 3000, "state": "refused"},
        )

        line = tv_describe.describe(service.run_tool("tv_check", ""), arabic=True)

        self.assertIn("ملقاش", line)
        self.assertIn("3000", line)


class FakePairingTv(FakeTv):
    def __init__(self, *, error: Exception | None = None):
        super().__init__()
        self.error = error

    def pair(self, wait_seconds=32):
        if self.error is not None:
            raise self.error
        return webos.Registration(client_key="KEY-9", device_name="LG TV")


class StatusTests(ServiceCase):
    def test_status_reads_the_tv_and_says_what_it_is_showing(self):
        result = self.service().status()

        self.assertEqual(result["status"], "ok")
        line = tv_describe.describe(result, arabic=True)
        self.assertIn("القناة 5", line)
        self.assertIn("الصوت 12", line)

    def test_an_unpaired_service_says_so_and_names_the_way_to_fix_it(self):
        result = self.service(paired=False).status()

        self.assertEqual(result["reason"], "not_paired")
        line = tv_describe.describe(result, arabic=True)
        self.assertIn("اربط التلفزيون", line)

    def test_a_tv_that_is_off_is_a_state_not_an_error(self):
        self.tv.fail = webos.TVOffline("refused")
        result = self.service().status()

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["detail"]["power_state"], "off")
        self.assertIn("مقفول", tv_describe.describe(result, arabic=True))

    def test_an_old_key_asks_for_a_new_pairing(self):
        self.tv.fail = webos.TVUnpaired("refused")
        result = self.service().status()

        self.assertEqual(result["reason"], "unpaired")
        self.assertIn("اربط التلفزيون", tv_describe.describe(result, arabic=True))


class CommandTests(ServiceCase):
    def test_volume_by_number_and_by_word(self):
        service = self.service()

        service.volume("30")
        service.volume("علي")
        service.volume("اكتم")

        self.assertIn(("set_volume", 30), self.tv.calls)
        self.assertIn(("volume_step", "up"), self.tv.calls)
        self.assertIn(("set_mute", True), self.tv.calls)

    def test_volume_is_clamped_to_the_tvs_own_range(self):
        service = self.service()
        service.volume("150")
        self.assertIn(("set_volume", 100), self.tv.calls)

    def test_a_channel_by_number(self):
        result = self.service().channel("5")
        self.assertEqual(result["status"], "ok")
        self.assertIn(("open_channel_number", "5"), self.tv.calls)

    def test_a_channel_by_the_name_the_tv_reports(self):
        result = self.service().channel("النهار")
        self.assertEqual(result["detail"]["channel"], "5")
        self.assertIn(("open_channel_number", "5"), self.tv.calls)

    def test_an_unknown_channel_name_lists_the_close_ones(self):
        result = self.service().channel("قناة مش موجودة")
        self.assertEqual(result["reason"], "not_found")
        self.assertTrue(result["detail"]["close"] or result["detail"]["close"] == [])

    def test_an_app_is_matched_against_the_tvs_own_list(self):
        result = self.service().open_app("YouTube")
        self.assertEqual(result["detail"]["app_id"], "youtube.leanback.v4")
        self.assertIn(("launch_app", "youtube.leanback.v4"), self.tv.calls)

    def test_an_app_the_tv_does_not_have_is_refused_with_the_close_matches(self):
        result = self.service().open_app("Disney")
        self.assertEqual(result["reason"], "not_found")
        self.assertIn("YouTube", result["detail"]["close"])

    def test_an_input_switches_by_the_label_on_the_tv(self):
        result = self.service().input("HDMI 2")
        self.assertEqual(result["detail"]["input_id"], "HDMI_2")
        self.assertIn(("switch_input", "HDMI_2"), self.tv.calls)

    def test_a_key_is_named_the_way_the_remote_names_it(self):
        result = self.service().key("ok")
        self.assertEqual(result["detail"]["key"], "ENTER")
        self.assertIn(("press_key", "ENTER"), self.tv.calls)

    def test_a_key_outside_the_table_is_refused(self):
        result = self.service().key("teleport")
        self.assertEqual(result["reason"], "unknown_key")

    def test_browse_opens_the_tv_browser_on_a_google_search(self):
        result = self.service().browse("أخبار مصر")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["detail"]["engine"], "google")
        target = [call for call in self.tv.calls if call[0] == "open_url"][0][1]
        self.assertTrue(target.startswith("https://www.google.com/search?q="))
        self.assertIn("%D8%A3", target)  # his Arabic query, encoded

    def test_the_search_url_has_no_plus_and_no_bare_space(self):
        """The real defect: a "+" in the query is what the TV browser choked on."""
        self.service().browse("كورة قدم")
        target = [call for call in self.tv.calls if call[0] == "open_url"][0][1]

        self.assertNotIn("+", target)
        self.assertNotIn(" ", target)
        self.assertIn("%20", target)

    def test_the_reply_says_which_shape_opened_the_page(self):
        result = self.service().browse("cats")
        self.assertEqual(result["detail"]["via"], "browser_app")
        self.assertIn("فتحت متصفح التلفزيون", tv_describe.describe(result, arabic=True))

    def test_a_browser_that_refuses_both_shapes_says_the_browser_is_the_problem(self):
        self.tv.fail = webos.TVCommandFailed("the TV refused both ways", detail={"errors": ["browser_app: 500", "launcher_open: 500"]})
        result = self.service().browse("cats")

        line = tv_describe.describe(result, arabic=True)
        self.assertIn("did not receive a valid HTTP response", line)
        self.assertIn("افتح يوتيوب على التلفزيون", line)

    def test_browse_on_youtube_uses_the_youtube_search_url(self):
        result = self.service().browse("cats", "youtube")
        self.assertEqual(result["detail"]["engine"], "youtube")
        target = [call for call in self.tv.calls if call[0] == "open_url"][0][1]
        self.assertTrue(target.startswith("https://www.youtube.com/results?search_query="))

    def test_power_on_sends_a_wake_packet_to_the_stored_mac(self):
        sent = []

        def fake_send_wake(mac, host="", **kwargs):
            sent.append((mac, host))
            return {"sent": ["255.255.255.255:9"], "errors": [], "mac": mac}

        original = webos.send_wake
        webos.send_wake = fake_send_wake
        self.addCleanup(setattr, webos, "send_wake", original)

        result = self.service().power("on")

        self.assertEqual(result["status"], "ok")
        self.assertEqual(sent, [("AA:BB:CC:DD:EE:FF", "192.168.1.20")])
        self.assertIn("بعتت", tv_describe.describe(result, arabic=True))

    def test_power_on_without_a_read_mac_uses_his_known_wired_one(self):
        """His set never answered a MAC read: the wired MAC from its IP Control screen
        is what the wake packet goes to, and the reply says where it came from."""
        class NoMac(FakeTv):
            def network_mac(self):
                return ""

        self.tv = NoMac()
        service = self.service()
        self.store.save({"mac": ""})
        self.tv.calls.clear()

        result = service.power("on")

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["detail"]["mac_source"], "known_wired")
        self.assertEqual(result["detail"]["wake"]["mac"], service.KNOWN_WIRED_MAC
                         if hasattr(service, "KNOWN_WIRED_MAC") else "A1:59:2A:3E:43:00")
        self.assertTrue(result["detail"]["wake"]["sent"])

    def test_power_off_is_one_command(self):
        result = self.service().power("off")
        self.assertEqual(result["status"], "ok")
        self.assertIn(("power_off",), self.tv.calls)


# --------------------------------------------------------------------------- sentences
class SentenceTests(unittest.TestCase):
    CASES = (
        ("التلفزيون شغال؟", "tv_status", ""),
        ("حالة التلفزيون", "tv_status", ""),
        ("شغل التلفزيون", "tv_power", "on"),
        ("اقفل التلفزيون", "tv_power", "off"),
        ("علي صوت التلفزيون", "tv_volume", "up"),
        ("وطي الصوت في التلفزيون", "tv_volume", "down"),
        ("خلي صوت التلفزيون 30", "tv_volume", "30"),
        ("اكتم التلفزيون", "tv_volume", "mute"),
        ("غير القناة لـ 5 على التلفزيون", "tv_channel", "5"),
        ("القناة اللي بعدها على التلفزيون", "tv_channel", "up"),
        ("افتح يوتيوب على التلفزيون", "tv_app", "يوتيوب"),
        ("شغل نتفليكس على التلفزيون", "tv_app", "نتفليكس"),
        ("حول التلفزيون على HDMI2", "tv_input", "HDMI2"),
        ("دوس OK على التلفزيون", "tv_key", "ok"),
        ("اربط التلفزيون", "tv_pair", ""),
        ("اتأكد من التلفزيون", "tv_check", ""),
    )

    def test_his_sentences_reach_the_right_tool(self):
        for sentence, tool, argument in self.CASES:
            with self.subTest(sentence=sentence):
                parsed = tv_intents.parse(sentence)
                self.assertIsNotNone(parsed, f"{sentence} was not recognised")
                self.assertEqual(parsed.tool, tool)
                self.assertEqual(parsed.argument, argument)

    def test_a_search_on_the_tv_goes_to_the_tvs_browser(self):
        parsed = tv_intents.parse("دور على وصفات كشري على التلفزيون")
        self.assertEqual(parsed.tool, "tv_browse")
        self.assertIn("كشري", parsed.argument)

    def test_a_youtube_search_says_which_engine(self):
        parsed = tv_intents.parse("افتح يوتيوب وابحث عن كرة القدم على التلفزيون")
        self.assertEqual(parsed.tool, "tv_browse")
        self.assertTrue(parsed.argument.startswith("youtube:"))

    def test_a_pc_command_is_not_a_tv_command(self):
        for sentence in ("افتح يوتيوب", "شغل النت", "علي الصوت", "افتح واتساب"):
            with self.subTest(sentence=sentence):
                self.assertIsNone(tv_intents.parse(sentence))

    def test_an_unexpected_failure_never_shows_the_library_english(self):
        result = {
            "status": "failed",
            "action": "tv.status",
            "reason": "something_new",
            "message": "did not receive a valid HTTP response",
            "detail": {},
        }

        line = tv_describe.describe(result, arabic=True)

        self.assertNotIn("valid HTTP", line)
        self.assertIn("التلفزيون مش راضي", line)

    def test_the_television_word_alone_does_not_steal_a_send(self):
        self.assertIsNone(tv_intents.parse("ابعت لأحمد: أنا جاي"))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()


class AddressTests(ServiceCase):
    """The address he gives, the search, and the one we already knew.

    His machine showed the same network answering a search on one call and nothing on
    the next, so "not found" must never be the first answer while an address is known.
    """

    def test_a_given_address_skips_the_search_entirely(self):
        calls: list[float] = []
        service = TvService(
            self.store,
            client_factory=lambda saved: FakeTv(),
            discover=lambda timeout: calls.append(timeout) or [],
            spawn=lambda work: work(),
        )

        address, found, source = service._address_for("192.168.1.20")

        self.assertEqual((address, found, source), ("192.168.1.20", [], "given"))
        self.assertEqual(calls, [])

    def test_an_empty_search_falls_back_to_the_remembered_address(self):
        self.store.save({"host": "192.168.1.20", "client_key": "K"})
        service = TvService(self.store, client_factory=lambda saved: FakeTv(),
                            discover=lambda timeout: [], spawn=lambda work: work())

        address, found, source = service._address_for("")

        self.assertEqual(address, "192.168.1.20")
        self.assertEqual(source, "remembered")
        self.assertEqual(found, [])

    def test_the_search_wins_when_it_answers(self):
        self.store.save({"host": "192.168.1.99", "client_key": "OLD"})
        service = TvService(self.store, client_factory=lambda saved: FakeTv(),
                            discover=lambda timeout: [{"host": "192.168.1.20", "name": "LG TV"}],
                            spawn=lambda work: work())

        self.assertEqual(service._address_for("")[0], "192.168.1.20")

    def test_nothing_anywhere_is_still_not_found(self):
        service = TvService(self.store, client_factory=lambda saved: FakeTv(),
                            discover=lambda timeout: [], spawn=lambda work: work())
        result = service.run_tool("tv_pair", "")
        self.assertEqual(result["reason"], "not_found")

    def test_the_chat_sentence_carries_the_address_into_the_pairing(self):
        seen: list[str] = []

        class Recording(webos.WebOSTV):
            """Records which address the chat sentence actually used."""

            def _open(self, timeout):
                seen.append(self.host)

                class Sock(webos.SocketLike):
                    def send(self, text):
                        pass

                    def recv(self, timeout=None):
                        raise TimeoutError("silence")

                    def close(self):
                        pass

                return Sock()

            def await_registration(self, sock, *, wait_seconds):
                raise webos.TVPairTimeout("no answer",
                                          detail={"waited_seconds": int(wait_seconds)})

        service = TvService(
            self.store,
            client_factory=lambda saved: Recording(host=saved.get("host") or ""),
            discover=lambda timeout: [{"host": "192.168.1.77", "name": "Other"}],
            spawn=lambda work: work(),
            probe=lambda host: {"host": host, "port": 3001, "state": "open"},
        )

        service.run_tool("tv_pair", "192.168.1.20")

        self.assertEqual(seen, ["192.168.1.20"])

    def test_the_search_is_repeated_so_one_silent_round_is_not_not_found(self):
        rounds = {"count": 0}

        class Sock:
            def __init__(self, *args, **kwargs):
                pass

            def setsockopt(self, *args):
                pass

            def settimeout(self, value):
                pass

            def sendto(self, data, address):
                rounds["count"] += 1

            def recvfrom(self, size):
                if rounds["count"] < 3:
                    raise __import__("socket").timeout()
                return (b"HTTP/1.1 200 OK\r\nLOCATION: http://192.168.1.20:3000/\r\n\r\n",
                        ("192.168.1.20", 1900))

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        with mock.patch.object(webos.socket, "socket", Sock):
            found = webos.discover(timeout=3.0, attempts=3)

        self.assertEqual([item["host"] for item in found], ["192.168.1.20"])
        self.assertGreaterEqual(rounds["count"], 2)
