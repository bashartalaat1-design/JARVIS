"""The TV protocol over a real WebSocket, not a fake socket.

``test_tv_webos`` proves the rules against a scripted socket. This file proves the
transport under them is real: it starts a small server on 127.0.0.1 that speaks the
same JSON a webOS television does, then lets the actual client - the one that runs on
his laptop, ``websockets.sync.client`` - connect to it, pair, and ask for a value.

Two things are checked that a fake cannot check: the register is the first frame on
the wire, and a television that never answers really does run out of time (the
client's own read timeout, not a stub raising one).

Skipped when the ``websockets`` package is absent, because then the real transport
cannot exist at all - and the service already reports that as ``no_websocket_client``.
"""
from __future__ import annotations

import json
import threading
import time
import unittest

try:  # pragma: no cover - the skip is the point when it is missing
    from websockets.sync.server import serve

    HAVE_WEBSOCKETS = True
except Exception:  # pragma: no cover
    serve = None
    HAVE_WEBSOCKETS = False

from jarvis.tv import webos


class FakeTelevision:
    """A webOS TV in about forty lines: hello, register, then answer requests."""

    def __init__(self, *, accept: bool = True, answer: bool = True, reply_to_register: bool = True,
                 key: str = "WIRE-KEY"):
        self.accept = accept
        self.answer = answer
        self.reply_to_register = reply_to_register
        self.key = key
        self.frames: list[dict] = []
        self.registers = 0

    def handle(self, connection):
        connection.send(json.dumps({"type": "hello", "payload": {"pairingType": "PROMPT"}}))
        for raw in connection:
            message = json.loads(raw)
            self.frames.append(message)
            if message.get("type") == "register":
                self.registers += 1
                if not self.accept:
                    connection.close()
                    return
                if not self.reply_to_register:
                    # A prompt on the screen that nobody presses: the connection
                    # stays open and nothing comes back.
                    continue
                connection.send(json.dumps({
                    "type": "registered",
                    "payload": {"client-key": self.key, "deviceName": "Living Room TV"},
                }))
                continue
            if not self.answer:
                continue  # a TV that took the request and never replied
            connection.send(json.dumps({
                "id": message.get("id"),
                "type": "response",
                "payload": {"returnValue": True, "volume": 23, "muted": False},
            }))


@unittest.skipUnless(HAVE_WEBSOCKETS, "websockets is not installed")
class RealTransportTests(unittest.TestCase):
    def start(self, television: FakeTelevision):
        server = serve(television.handle, "127.0.0.1", 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        port = server.socket.getsockname()[1]
        return port

    def test_pairing_over_a_real_socket_returns_the_tvs_key(self):
        television = FakeTelevision(key="WIRE-KEY")
        port = self.start(television)
        tv = webos.WebOSTV("127.0.0.1", port=port)

        registration = tv.pair(wait_seconds=5)

        self.assertEqual(registration.client_key, "WIRE-KEY")
        self.assertEqual(registration.device_name, "Living Room TV")
        self.assertEqual(television.frames[0]["type"], "register")
        self.assertEqual(television.frames[0]["payload"]["pairingType"], "PROMPT")

    def test_a_request_gets_its_answer_over_the_real_socket(self):
        television = FakeTelevision()
        port = self.start(television)
        tv = webos.WebOSTV("127.0.0.1", port=port, client_key="WIRE-KEY")

        answer = tv.volume()

        self.assertEqual(answer["volume"], 23)
        request = [frame for frame in television.frames if frame.get("type") == "request"][-1]
        self.assertEqual(request["uri"], "ssap://audio/getVolume")
        # The stored key went out on the register that preceded it.
        self.assertEqual(television.frames[0]["payload"].get("client-key"), "WIRE-KEY")

    def test_a_prompt_that_is_dismissed_on_the_tv_ends_at_once(self):
        television = FakeTelevision(accept=False)
        port = self.start(television)
        tv = webos.WebOSTV("127.0.0.1", port=port)

        started = time.monotonic()
        with self.assertRaises(webos.TVPairDeclined):
            tv.pair(wait_seconds=5)

        self.assertLess(time.monotonic() - started, 3.0)
        self.assertEqual(television.registers, 1)

    def test_a_prompt_nobody_answers_times_out_for_real(self):
        television = FakeTelevision(reply_to_register=False)
        port = self.start(television)
        tv = webos.WebOSTV("127.0.0.1", port=port)

        started = time.monotonic()
        with self.assertRaises(webos.TVPairTimeout) as raised:
            tv.pair(wait_seconds=2)

        self.assertGreaterEqual(time.monotonic() - started, 1.5)
        self.assertEqual(raised.exception.detail.get("waited_seconds"), 2)
        # One register on the wire, not a stream of them.
        self.assertEqual(television.registers, 1)

    def test_a_tv_that_takes_the_request_and_never_answers_fails_instead_of_hanging(self):
        television = FakeTelevision(answer=False)
        port = self.start(television)
        tv = webos.WebOSTV("127.0.0.1", port=port, client_key="K", request_timeout=1.0)

        with self.assertRaises(webos.TVCommandFailed):
            tv.set_volume(10)

    def test_a_closed_port_is_offline_not_a_crash(self):
        tv = webos.WebOSTV("127.0.0.1", port=1)
        with self.assertRaises(webos.TVOffline):
            tv.pair(wait_seconds=1)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
