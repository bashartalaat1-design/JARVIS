"""The television transport, tested against a real socket and a real handshake.

The point of this file is that nothing here is a stand-in for the library: a real
WebSocket server on loopback performs the upgrade, receives the register frame and
answers ssap requests, so the thing being checked is the same code that will run
against his 50UT80006LB. What a loopback server cannot prove is how that particular
set behaves; the report says so.
"""
from __future__ import annotations

import json
import socket
import sys
import threading
import time
import unittest
from pathlib import Path
from tempfile import mkdtemp

from jarvis.tv import describe as tv_describe
from jarvis.tv import library, webos
from jarvis.tv.service import TvService, TvStore

try:  # the loopback server needs the WebSocket library uvicorn installs
    from websockets.sync.server import serve

    HAVE_SERVER = True
except Exception:  # pragma: no cover - only on a machine without it
    HAVE_SERVER = False


def free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class FakeSet:
    """A television on loopback: it registers, answers ssap, and records the frames."""

    def __init__(self, *, client_key: str = "KEY-FROM-TEST-TV", port: int | None = None):
        self.port = int(port or free_port())
        self.client_key = client_key
        self.frames: list[dict] = []
        self.pointer_frames: list[str] = []
        self._server = serve(self._handle, "127.0.0.1", self.port)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        time.sleep(0.05)

    # -- the set's side of the protocol -----------------------------------
    def _handle(self, ws) -> None:
        for raw in ws:
            try:
                message = json.loads(raw)
            except (TypeError, ValueError):
                self.pointer_frames.append(str(raw))
                continue
            self.frames.append(message)
            kind = message.get("type")
            if kind == "register":
                ws.send(json.dumps({"type": "registered", "id": message.get("id"),
                                    "payload": {"client-key": self.client_key,
                                                "deviceName": "50UT80006LB"}}))
                continue
            uri = str(message.get("uri") or "")
            payload: dict = {"returnValue": True}
            if uri.endswith("getVolume"):
                payload.update({"volume": 12, "muted": False})
            elif uri.endswith("connectionmanager/getinfo"):
                payload["wiredInfo"] = json.dumps({"macAddress": "AA:BB:CC:DD:EE:FF"})
            elif uri.endswith("getPointerInputSocket"):
                payload["socketPath"] = f"ws://127.0.0.1:{self.pointer_port}/pointer"
            ws.send(json.dumps({"type": "response", "id": message.get("id"),
                                "payload": payload}))

    # -- the pointer socket, on its own port ------------------------------
    @property
    def pointer_port(self) -> int:
        if not hasattr(self, "_pointer_port"):
            self._pointer_port = free_port()
            self._pointer = serve(self._handle_pointer, "127.0.0.1", self._pointer_port)
            threading.Thread(target=self._pointer.serve_forever, daemon=True).start()
            time.sleep(0.05)
        return self._pointer_port

    def _handle_pointer(self, ws) -> None:
        for raw in ws:
            self.pointer_frames.append(str(raw))

    def stop(self) -> None:
        for name in ("_server", "_pointer"):
            server = getattr(self, name, None)
            if server is not None:
                try:
                    server.shutdown()
                except Exception:  # pragma: no cover
                    pass


class PlainHttpPort:
    """A port that answers the upgrade with an HTTP error, like his TV did."""

    def __init__(self, answer: bytes = b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n"):
        self.answer = answer
        self.port = free_port()
        self._sock = socket.socket()
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", self.port))
        self._sock.listen(5)
        self._stop = False
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while not self._stop:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            try:
                conn.recv(2048)
                conn.sendall(self.answer)
            except OSError:  # pragma: no cover
                pass
            finally:
                conn.close()

    def stop(self) -> None:
        self._stop = True
        try:
            self._sock.close()
        except OSError:  # pragma: no cover
            pass


class VendorTests(unittest.TestCase):
    def test_the_bundled_transport_is_in_the_tree_and_imports(self):
        self.assertTrue(library.vendor_dir().is_dir())
        self.assertTrue(library.available())
        self.assertIn("vendor", str(library.vendor_dir()))

    def test_the_register_frame_is_the_library_manifest_and_our_key(self):
        payload = library.registration_payload("MY-KEY")
        self.assertEqual(payload["client-key"], "MY-KEY")
        self.assertEqual(payload["pairingType"], "PROMPT")
        self.assertIn("manifest", payload)
        # LG's own manifest, not one we invented.
        self.assertEqual(payload["manifest"]["signed"]["appId"], "com.lge.test")
        self.assertNotIn("client-key", library.registration_payload(""))

    def test_a_build_without_the_transport_names_it(self):
        """A tree with no vendor/python must fail with our reason, not an ImportError."""
        vendor = str(library.vendor_dir())
        saved_path = list(sys.path)
        saved_modules = {name: sys.modules.pop(name)
                         for name in list(sys.modules)
                         if name == "pywebostv" or name.startswith(("pywebostv.", "ws4py"))}
        original_use = library._use_vendor_path
        library._use_vendor_path = lambda: None
        sys.path[:] = [item for item in sys.path if vendor not in item]
        try:
            with self.assertRaises(library.TVNoLibrary) as caught:
                library.client("127.0.0.1")
            self.assertEqual(caught.exception.reason, "no_tv_library")
            self.assertIn("vendor/python", str(caught.exception))
        finally:
            library._use_vendor_path = original_use
            sys.path[:] = saved_path
            sys.modules.update(saved_modules)


@unittest.skipUnless(HAVE_SERVER, "the WebSocket server is not installed")
class RealSocketTests(unittest.TestCase):
    def setUp(self):
        self.tv = FakeSet()
        self.addCleanup(self.tv.stop)

    def test_pairing_against_a_real_handshake_saves_the_key_it_was_given(self):
        client = library.client("127.0.0.1", "", port=self.tv.port, secure=False)

        registration = client.pair(wait_seconds=5)

        self.assertEqual(registration.client_key, "KEY-FROM-TEST-TV")
        self.assertEqual(registration.device_name, "50UT80006LB")
        self.assertEqual(self.tv.frames[0]["type"], "register")
        self.assertEqual(self.tv.frames[0]["payload"]["manifest"]["signed"]["appId"],
                         "com.lge.test")

    def test_a_request_after_pairing_carries_the_stored_key(self):
        client = library.client("127.0.0.1", "MY-KEY", port=self.tv.port, secure=False)

        answer = client.request("ssap://audio/getVolume")

        self.assertEqual(answer["volume"], 12)
        registers = [item for item in self.tv.frames if item.get("type") == "register"]
        self.assertTrue(registers)
        self.assertEqual(registers[-1]["payload"]["client-key"], "MY-KEY")

    def test_the_mac_is_read_from_the_set_for_the_wake_packet(self):
        client = library.client("127.0.0.1", "K", port=self.tv.port, secure=False)
        self.assertEqual(client.network_mac(), "AA:BB:CC:DD:EE:FF")

    def test_a_remote_key_is_the_line_frame_the_set_reads(self):
        client = library.client("127.0.0.1", "K", port=self.tv.port, secure=False)

        answer = client.press_key("ENTER")

        self.assertTrue(answer["returnValue"])
        deadline = time.time() + 2
        while not self.tv.pointer_frames and time.time() < deadline:
            time.sleep(0.02)
        self.assertEqual(self.tv.pointer_frames, ["type:button\nname:ENTER\n\n"])


class RefusedHandshakeTests(unittest.TestCase):
    def test_an_http_answer_is_our_own_reason_with_the_line_the_set_sent(self):
        plain = PlainHttpPort()
        self.addCleanup(plain.stop)

        client = library.client("127.0.0.1", "", port=plain.port, secure=False)
        with self.assertRaises(webos.TVNotWebSocket) as caught:
            client.pair(wait_seconds=2)

        self.assertEqual(caught.exception.reason, "not_websocket")
        self.assertEqual(caught.exception.detail["first_line"], "HTTP/1.1 400 Bad Request")

    def test_the_probe_keeps_the_first_bytes_of_what_answered(self):
        plain = PlainHttpPort()
        self.addCleanup(plain.stop)

        readings = library.probe_handshake("127.0.0.1", ports=(plain.port,), timeout=1.0)

        self.assertEqual(len(readings), 1)
        self.assertEqual(readings[0]["state"], "open")
        self.assertEqual(readings[0]["first_line"], "HTTP/1.1 400 Bad Request")
        self.assertFalse(readings[0]["is_websocket"])
        self.assertIn("400", readings[0]["bytes"])

    def test_a_closed_port_is_reported_as_refused_not_as_a_tv(self):
        port = free_port()
        readings = library.probe_handshake("127.0.0.1", ports=(port,), timeout=1.0)
        self.assertEqual(readings[0]["state"], "refused")
        self.assertEqual(readings[0]["first_line"], "")


class FallbackTests(unittest.TestCase):
    def test_the_secure_port_is_tried_first(self):
        """His 50UT80006LB answers 101 on 3001 and resets 3000: 3001 goes first."""
        tv = library.LibraryTV("192.168.1.20", "")
        self.assertEqual(tv._modes(), [("wss", 3001), ("ws", 3000)])

    def test_the_diagnostic_reports_the_secure_port_first(self):
        import inspect

        params = inspect.signature(library.probe_handshake).parameters
        self.assertEqual(params["ports"].default, (3001, 3000))

    def test_a_reset_on_3000_does_not_stop_3001_from_being_tried(self):
        attempts: list[str] = []

        class Fake(library.LibrarySocket):
            def __init__(self, url, *, timeout=6.0, secure=None, trace=None):
                super().__init__(url, timeout=timeout, secure=secure, trace=trace)
                attempts.append(url)

            def connect(self):
                if ":3000" in self.url:
                    raise webos.TVRemoteReset("the set closed it",
                                              detail={"url": self.url, "code": 10054})
                raise webos.TVNotWebSocket("not a websocket",
                                           detail={"first_line": "HTTP/1.1 400 Bad Request",
                                                   "url": self.url})

        original = library.LibrarySocket
        library.LibrarySocket = Fake
        try:
            tv = library.LibraryTV("192.168.1.20", "")
            with self.assertRaises(webos.TVNotWebSocket) as caught:
                tv._open(1.0)
        finally:
            library.LibrarySocket = original

        self.assertEqual(attempts, ["wss://192.168.1.20:3001/", "ws://192.168.1.20:3000/"])
        self.assertEqual(caught.exception.detail["first_line"], "HTTP/1.1 400 Bad Request")
        self.assertEqual(len(caught.exception.detail["attempts"]), 2)


class ServiceWiringTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(mkdtemp(prefix="jarvis-tvlib-"))
        self.store = TvStore(self.root / "tv.json")

    def test_the_service_builds_the_library_client_not_our_old_socket(self):
        client = TvService._default_client({"host": "192.168.1.20", "client_key": "K"})
        self.assertIsInstance(client, library.LibraryTV)
        self.assertEqual(client.host, "192.168.1.20")
        self.assertEqual(client.client_key, "K")

    def test_the_check_says_what_each_port_answered(self):
        service = TvService(
            self.store,
            client_factory=lambda saved: webos.WebOSTV("192.168.1.20"),
            discover=lambda timeout: [{"host": "192.168.1.20", "name": "LG TV"}],
            probe=lambda host: {"host": host, "port": 3000, "state": "open"},
            handshake=lambda host: [
                {"host": host, "port": 3000, "state": "open",
                 "first_line": "HTTP/1.1 400 Bad Request", "is_websocket": False},
                {"host": host, "port": 3001, "state": "refused", "first_line": ""},
            ],
        )

        result = service.run_tool("tv_check", "")
        line = tv_describe.describe(result, arabic=True)

        self.assertEqual(result["detail"]["handshake"][0]["first_line"],
                         "HTTP/1.1 400 Bad Request")
        self.assertIn("400 Bad Request", line)
        self.assertIn("مش WebSocket", line)
        self.assertIn("بورت 3001", line)

    def test_a_fake_probe_never_opens_a_real_socket(self):
        service = TvService(
            self.store,
            client_factory=lambda saved: webos.WebOSTV("192.168.1.20"),
            discover=lambda timeout: [{"host": "192.168.1.20", "name": "LG TV"}],
            probe=lambda host: {"host": host, "port": 3000, "state": "open"},
        )

        result = service.run_tool("tv_check", "")

        self.assertEqual(result["detail"]["handshake"], [])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()


class FailureClassificationTests(unittest.TestCase):
    """Four socket failures, four reasons, four sentences. His machine produced the
    local abort: TCP opened and a program on the laptop cut it after the request."""

    def error(self, *, winerror: int = 0, errno_value: int = 0, timeout: bool = False):
        exc = socket.timeout("timed out") if timeout else OSError(winerror or errno_value, "boom")
        if winerror:
            exc.winerror = winerror
        exc.errno = errno_value or winerror or None
        return exc

    def test_a_local_abort_is_not_the_television(self):
        kind = library.classify_socket_error(self.error(winerror=10053), url="ws://192.168.1.20:3000/")
        self.assertEqual(kind.reason, "local_abort")
        self.assertEqual(kind.detail["code"], 10053)
        line = tv_describe.describe({"status": "failed", "action": "tv.pair",
                                     "reason": kind.reason, "detail": kind.detail}, arabic=True)
        self.assertIn("اللابتوب", line)
        self.assertIn("VPN", line)
        self.assertIn("10053", line)
        self.assertNotIn("مقفول", line)

    def test_a_remote_reset_is_the_set_refusing_control(self):
        kind = library.classify_socket_error(self.error(winerror=10054))
        self.assertEqual(kind.reason, "remote_reset")
        line = tv_describe.describe({"status": "failed", "action": "tv.pair",
                                     "reason": kind.reason, "detail": kind.detail}, arabic=True)
        self.assertIn("قطع", line)
        self.assertIn("التحكم في IP", line)

    def test_refused_and_timeout_are_their_own_reasons(self):
        refused = library.classify_socket_error(self.error(winerror=10061))
        self.assertEqual(refused.reason, "refused")
        self.assertIsInstance(refused, webos.TVOffline)

        timed = library.classify_socket_error(self.error(timeout=True))
        self.assertEqual(timed.reason, "timeout")
        self.assertIsInstance(timed, webos.TVOffline)

        lines = {
            name: tv_describe.describe({"status": "failed", "action": "tv.pair",
                                        "reason": name, "detail": {}}, arabic=True)
            for name in ("refused", "timeout", "local_abort", "remote_reset")
        }
        self.assertEqual(len(set(lines.values())), 4)

    def test_the_probe_reports_a_local_abort_as_such(self):
        """A port that accepts and then aborts reads as the laptop, not the TV."""
        aborted = OSError(10053, "An established connection was aborted by the software "
                                 "in your host machine")
        aborted.winerror = 10053

        class Aborting(library.LibrarySocket):
            def connect(self):
                raise library.classify_socket_error(aborted)

        original = library.LibrarySocket
        library.LibrarySocket = Aborting
        try:
            tv = library.LibraryTV("192.168.1.20", "")
            with self.assertRaises(webos.TVLocalAbort):
                tv._open(1.0)
        finally:
            library.LibrarySocket = original


class SecureSocketTests(unittest.TestCase):
    def test_a_secure_socket_does_not_verify_the_televisions_certificate(self):
        """A set cannot hold a public certificate, and ws4py turns verification off
        only when ssl_options does not name cert_reqs - so it must stay empty."""
        sock = library.LibrarySocket("wss://192.168.1.20:3001/", timeout=1.0)
        self.assertTrue(sock.secure)
        self.assertEqual(sock._client.ssl_options, {})

    def test_a_plain_socket_is_not_secure(self):
        sock = library.LibrarySocket("ws://192.168.1.20:3000/", timeout=1.0)
        self.assertFalse(sock.secure)


class FrameTraceTests(unittest.TestCase):
    """The record the parent asked for: what we sent, what came back, how long."""

    def test_a_trace_records_both_directions_with_the_frame_itself(self):
        trace = library.WireTrace()
        trace.add("register", bytes=1620, pairing_type="PROMPT", has_client_key=False,
                  manifest_app="com.lge.test", frame='{"type":"register"}')
        trace.add("recv", bytes=42, type="response", frame='{"type":"response"}')

        summary = trace.summary()

        self.assertEqual(summary["received_frames"], 1)
        self.assertEqual(summary["received_types"], ["response"])
        self.assertFalse(summary["prompt_seen"])
        self.assertFalse(summary["closed"])

    def test_the_register_event_keeps_the_three_things_worth_checking(self):
        import queue
        import threading

        class Answering:
            def __init__(self):
                self.inbox = queue.Queue()
                self.closed_event = threading.Event()

            def send(self, text):
                self.inbox.put('{"type":"registered","payload":{"client-key":"K"}}')

        tv = library.LibraryTV("192.168.1.20", "")
        sock = library.LibrarySocket("wss://192.168.1.20:3001/", timeout=1.0,
                                     trace=tv.trace)
        sock._client = Answering()
        sock.connected = True

        tv.send_register(sock)
        sock.recv(timeout=1.0)

        events = tv.trace.events
        register = [item for item in events if item["kind"] == "register"][0]
        self.assertEqual(register["pairing_type"], "PROMPT")
        # The manifest we send is the unsigned one: no signatures, merged permissions.
        self.assertFalse(register["manifest_signed"])
        self.assertGreater(register["permissions"], 40)
        self.assertFalse(register["has_client_key"])
        self.assertIn('"type": "register"', register["frame"])
        self.assertEqual([item["type"] for item in events if item["kind"] == "recv"],
                         ["registered"])


class SilentSetTests(unittest.TestCase):
    """His set accepted the secure socket and answered nothing. That is silence."""

    def service(self, *, frames: list[dict] | None = None):
        trace = library.WireTrace()
        trace.add("upgrade", url="wss://192.168.1.20:3001/")
        trace.add("register", bytes=1620, pairing_type="PROMPT", has_client_key=False,
                  manifest_app="com.lge.test", frame='{"type":"register"}')
        for frame in frames or []:
            trace.add("recv", bytes=len(frame.get("frame", "")), type=frame.get("type", ""),
                      frame=frame.get("frame", ""))

        class Silent(webos.WebOSTV):
            """A set that takes the socket, gets the register, and answers nothing."""

            def __init__(self):
                super().__init__("192.168.1.20", "")
                self.trace = trace
                self.register_mode = "unsigned"

            def _open(self, timeout):
                class Sock(webos.SocketLike):
                    def send(self, text):
                        pass

                    def recv(self, timeout=None):
                        raise TimeoutError("silence")

                    def close(self):
                        pass

                return Sock()

            def send_register(self, sock):
                library.LibraryTV.send_register(self, sock)

            def await_registration(self, sock, *, wait_seconds):
                raise webos.TVPairTimeout("no answer in 32s",
                                          detail={"waited_seconds": int(wait_seconds)})

            def network_mac(self):
                return ""

        client = Silent()
        root = Path(mkdtemp(prefix="jarvis-silent-"))
        return TvService(TvStore(root / "tv.json"), client_factory=lambda saved: client,
                         discover=lambda timeout: [{"host": "192.168.1.20", "name": "LG TV"}],
                         probe=lambda host: {"host": host, "port": 3001, "state": "open"},
                         handshake=lambda host: [],
                         spawn=lambda work: work()), trace

    def outcome(self, service) -> dict:
        """The finished attempt, in the shape the reply writer reads."""
        state = service.pairing_state()
        return {"status": "failed", "action": "tv.pair", "reason": state.get("reason", ""),
                "detail": {**state}}

    def test_silence_is_its_own_reason_and_never_claims_a_prompt(self):
        service, _ = self.service()
        service.run_tool("tv_pair", "192.168.1.20")
        result = self.outcome(service)
        line = tv_describe.describe(result, arabic=True)

        self.assertEqual(result["reason"], "pair_silent")
        self.assertEqual(result["detail"]["summary"]["received_frames"], 0)
        self.assertTrue(result["detail"]["trace"])
        self.assertIn("مردّش خالص", line)
        self.assertNotIn("Allow", line)

    def test_frames_that_came_back_are_named_in_the_reply(self):
        service, _ = self.service(frames=[{"type": "response",
                                           "frame": '{"type":"response","payload":{}}'}])
        service.run_tool("tv_pair", "192.168.1.20")
        result = self.outcome(service)
        line = tv_describe.describe(result, arabic=True)

        self.assertEqual(result["reason"], "pair_timeout")
        self.assertIn("response", line)

    def test_the_check_carries_the_last_attempts_frames(self):
        service, _ = self.service()
        service.run_tool("tv_pair", "192.168.1.20")

        result = service.run_tool("tv_check", "")
        line = tv_describe.describe(result, arabic=True)

        self.assertEqual(result["detail"]["pairing_state"], "pair_silent")
        self.assertTrue(result["detail"]["trace"])
        self.assertIn("register", line)
        self.assertIn("com.lge.test", line)


class LibraryVersionTests(unittest.TestCase):
    """The bundled class takes (host, secure) and no port - verified, not assumed."""

    def test_the_bundled_client_takes_exactly_host_and_secure(self):
        info = library.versions()
        self.assertTrue(info["available"])
        self.assertTrue(info["bundled_in_use"])
        self.assertIn("vendor", info["path"])
        self.assertEqual(info["client_params"], ["host", "secure"])
        self.assertNotIn("port", info["client_params"])

    def test_the_port_is_ours_not_the_librarys(self):
        """We build the URL, so the port cannot be silently dropped by the library."""
        tv = library.LibraryTV("192.168.1.20", "K")
        self.assertEqual(tv._url("wss", "192.168.1.20", 3001), "wss://192.168.1.20:3001/")
        self.assertEqual(tv._modes()[0], ("wss", 3001))

    def test_open_client_passes_only_the_keywords_the_class_declares(self):
        class HostOnly:
            def __init__(self, host):
                self.host = host

        class WithPort:
            def __init__(self, host, port=0):
                self.host, self.port = host, port

        class WithSecure:
            def __init__(self, host, secure=False):
                self.host, self.secure = host, secure

        original = library._imports
        try:
            for cls, check in (
                (HostOnly, lambda obj: obj.host == "192.168.1.20"),
                (WithPort, lambda obj: obj.port == 3001),
                (WithSecure, lambda obj: obj.secure is True),
            ):
                library._imports = lambda cls=cls: {"webos_client": cls}
                built = library.open_client("192.168.1.20", secure=True, port=3001)
                self.assertTrue(check(built), cls.__name__)
        finally:
            library._imports = original

    def test_a_strict_class_never_raises_on_our_arguments(self):
        class Strict:
            def __init__(self, host, secure=False):
                if secure not in (True, False):
                    raise TypeError("bad secure")
                self.host = host

        original = library._imports
        library._imports = lambda: {"webos_client": Strict}
        try:
            # port=3001 is not in the signature: it must be dropped, not passed on.
            built = library.open_client("192.168.1.20", secure=True, port=3001)
            self.assertEqual(built.host, "192.168.1.20")
        finally:
            library._imports = original


class ChatReplyCarriesTheRecordTests(unittest.TestCase):
    def test_the_chat_reply_itself_has_the_frames_and_the_summary(self):
        trace = library.WireTrace()
        trace.add("register", bytes=1620, pairing_type="PROMPT", has_client_key=False,
                  manifest_app="com.lge.test", frame='{"type":"register"}')

        class Silent(webos.WebOSTV):
            def __init__(self):
                super().__init__("192.168.1.20", "")
                self.trace = trace
                self.register_mode = "unsigned"

            def _open(self, timeout):
                class Sock(webos.SocketLike):
                    def send(self, text):
                        pass

                    def recv(self, timeout=None):
                        raise TimeoutError("silence")

                    def close(self):
                        pass

                return Sock()

            def await_registration(self, sock, *, wait_seconds):
                raise webos.TVPairTimeout("no answer", detail={"waited_seconds": 32})

        root = Path(mkdtemp(prefix="jarvis-chat-trace-"))
        service = TvService(TvStore(root / "tv.json"),
                            client_factory=lambda saved: Silent(),
                            discover=lambda timeout: [],
                            spawn=lambda work: work(),
                            probe=lambda host: {"host": host, "port": 3001, "state": "open"})

        result = service.run_tool("tv_pair", "192.168.1.20")
        line = tv_describe.describe(result, arabic=True)

        self.assertEqual(result["reason"], "pair_silent")
        self.assertEqual(result["detail"]["summary"]["received_frames"], 0)
        self.assertTrue(result["detail"]["trace"])
        self.assertIn("سجل الـsocket", line)
        self.assertIn("0 frame", line)


class ManifestTests(unittest.TestCase):
    """Recent firmware refuses the signed manifest with a 403 before any prompt."""

    def test_the_unsigned_manifest_has_no_signatures_and_merged_permissions(self):
        signed = library.registration_payload("", signed=True)
        unsigned = library.registration_payload("", signed=False)

        self.assertIn("signatures", signed["manifest"])
        self.assertNotIn("signatures", unsigned["manifest"])
        merged = set(signed["manifest"]["permissions"]) | set(
            signed["manifest"]["signed"]["permissions"])
        self.assertEqual(set(unsigned["manifest"]["permissions"]), merged)
        self.assertEqual(unsigned["manifest"]["permissions"],
                         sorted(unsigned["manifest"]["permissions"]))
        self.assertEqual(unsigned["manifest"]["signed"]["appId"], "com.lge.test")
        self.assertEqual(unsigned["pairingType"], "PROMPT")

    def test_unsigned_is_the_default(self):
        self.assertNotIn("signatures", library.registration_payload()["manifest"])
        self.assertEqual(library.LibraryTV("192.168.1.20", "").register_mode, "unsigned")

    def test_the_remembered_mode_is_used(self):
        tv = library.LibraryTV("192.168.1.20", "", register_mode="signed")
        self.assertEqual(tv.register_mode, "signed")


class ErrorFrameTests(unittest.TestCase):
    """The set's refusal frame is read, kept, and answered with the other manifest."""

    def socket(self, replies):
        import queue

        class Sock(webos.SocketLike):
            def __init__(self):
                self.inbox = queue.Queue()
                self.sent = []
                for item in replies:
                    self.inbox.put(item)

            def send(self, text):
                self.sent.append(text)

            def recv(self, timeout=None):
                try:
                    return self.inbox.get_nowait()
                except queue.Empty:
                    raise TimeoutError("silence")

            def close(self):
                pass

        return Sock()

    def test_a_403_is_read_and_the_other_manifest_is_sent_on_the_same_socket(self):
        tv = library.LibraryTV("192.168.1.20", "")
        sock = self.socket([
            json.dumps({"type": "error", "id": "register_0",
                        "error": "403 Pairing rejected: blacklisted certificate detected"}),
            json.dumps({"type": "registered",
                        "payload": {"client-key": "KEY-1", "deviceName": "50UT80006LB"}}),
        ])

        tv.send_register(sock)
        registration = tv.await_registration(sock, wait_seconds=5)

        self.assertEqual(registration.client_key, "KEY-1")
        self.assertEqual(registration.detail["register_mode"], "signed")
        self.assertEqual(len(sock.sent), 2)
        first = json.loads(sock.sent[0])["payload"]["manifest"]
        second = json.loads(sock.sent[1])["payload"]["manifest"]
        self.assertNotIn("signatures", first)
        self.assertIn("signatures", second)
        kinds = [item["kind"] for item in tv.trace.events]
        self.assertIn("error_frame", kinds)
        self.assertIn("register_retry", kinds)
        error = [item for item in tv.trace.events if item["kind"] == "error_frame"][0]
        self.assertIn("blacklisted certificate", error["error"])

    def test_a_second_refusal_is_reported_with_the_sets_own_words(self):
        tv = library.LibraryTV("192.168.1.20", "")
        refusal = json.dumps({"type": "error", "error": "403 Pairing rejected"})
        sock = self.socket([refusal, refusal])

        tv.send_register(sock)
        with self.assertRaises(library.TVRegisterRejected) as caught:
            tv.await_registration(sock, wait_seconds=2)

        self.assertEqual(caught.exception.reason, "register_rejected")
        self.assertIn("403 Pairing rejected", caught.exception.detail["error"])
        line = tv_describe.describe({"status": "failed", "action": "tv.pair",
                                     "reason": "register_rejected",
                                     "detail": caught.exception.detail}, arabic=True)
        self.assertIn("403 Pairing rejected", line)
        self.assertIn("blacklisted", line)

    def test_no_hello_is_sent_before_the_register(self):
        """A hello gets the socket closed with 1008 on webOS 23 and later."""
        tv = library.LibraryTV("192.168.1.20", "")
        sock = self.socket([])
        tv.send_register(sock)
        self.assertEqual(json.loads(sock.sent[0])["type"], "register")
