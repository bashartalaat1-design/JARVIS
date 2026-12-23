"""The television transport, taken from the pywebostv library and wrapped in our own reasons.

Why a library: our own hand-written upgrade request was answered by his 50UT80006LB
with an HTTP rejection rather than a WebSocket handshake, and a rejected handshake is
exactly the class of defect a known-good client removes. Everything here is the
library's: the upgrade request (sent without an ``Origin`` header, which some sets
refuse), the signed register manifest LG's own samples use, the second try on
``wss://host:3001`` with the television's self-signed certificate deliberately not
verified, and the pointer-input line protocol (``type:button``) that the remote-key
socket actually reads.

Nothing above this layer changed: :class:`jarvis.tv.webos.WebOSTV` keeps every ssap
URI it had, :class:`jarvis.tv.service.TvService` keeps its one-attempt pairing, and
the reply writer keeps its Arabic sentences. This module only replaces the socket
underneath, and turns every way the library can fail into one of our own reasons. The
library's own words are kept in ``detail`` for the diagnostic and never become a
sentence he reads.

The library is bundled in ``vendor/python`` (pywebostv 0.8.9 and ws4py 0.6.0, both
pure Python) and pinned in ``backend/requirements.txt``, so a build without it is a
build that fails loudly at import instead of quietly at the television.
"""
from __future__ import annotations

import base64
import errno
import inspect
import json
import logging
import os
import queue
import socket
import ssl
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterable

from jarvis.tv import webos

# The four ways a socket can fail, kept apart because they mean four different things
# to the person reading the reply. Windows numbers are the ones his machine produces:
# 10053 is "aborted by the software in your host machine" (a local filter), 10054 is
# "forcibly closed by the remote host" (the set), 10061 is refused, 10060 is timeout.
_ABORT_CODES = {10053, 10058, errno.ECONNABORTED}
_RESET_CODES = {10054, 10052, errno.ECONNRESET, errno.EPIPE}
_REFUSED_CODES = {10061, 10051, 10065, errno.ECONNREFUSED, errno.EHOSTUNREACH,
                  errno.ENETUNREACH}
_TIMEOUT_CODES = {10060, errno.ETIMEDOUT}


def classify_socket_error(exc: BaseException, *, url: str = "") -> webos.TVError:
    """One socket failure -> one of our four reasons, never a library sentence."""
    code = getattr(exc, "winerror", None) or getattr(exc, "errno", None) or 0
    detail = {"url": url, "code": code, "error": f"{exc.__class__.__name__}: {exc}"[:200]}
    if isinstance(exc, TimeoutError) or code in _TIMEOUT_CODES:
        return webos.TVTimeout("nothing answered in time", detail=detail)
    if code in _ABORT_CODES:
        return webos.TVLocalAbort(
            "a program on this laptop cut the connection after it opened", detail=detail)
    if code in _RESET_CODES:
        return webos.TVRemoteReset("the television closed the connection", detail=detail)
    if code in _REFUSED_CODES:
        return webos.TVRefused("nothing is listening on that port", detail=detail)
    return webos.TVOffline(
        f"nothing answered ({exc.__class__.__name__})", detail=detail)

# ws4py reports a closed connection by logging a traceback from its reader thread.
# Every failure that matters here already becomes one of our own reasons, so its
# log is quiet: a finished TV command should not print a traceback into his log.
logging.getLogger("ws4py").setLevel(logging.CRITICAL)

# Where the bundled copies live, relative to the project root.
VENDOR_PYTHON = Path("vendor") / "python"

# How long the first socket may take to come up, and how long the pointer socket may.
OPEN_TIMEOUT_SECONDS = 6.0
POINTER_TIMEOUT_SECONDS = 6.0

# The library's own path, for a developer who installed it into a virtualenv rather
# than using the bundled copy: JARVIS_TV_LIBRARY=venv prepends nothing, it just does
# not touch sys.path.
_MARKER = "__jarvis_closed__"


class TVRegisterRejected(webos.TVError):
    """The set answered the register with its own error frame and refused pairing.

    Recent firmware refuses the signed manifest with "403 Pairing rejected:
    blacklisted certificate detected" before any prompt appears, which looks exactly
    like a television that stays silent. The set's own words are kept in ``detail``
    and in the trace: that frame names the cause.
    """

    reason = "register_rejected"


class TVNoLibrary(webos.TVUnavailable):
    """The bundled transport is missing from this build.

    Subclasses :class:`jarvis.tv.webos.TVUnavailable` so every existing caller keeps
    its "nothing can be sent at all" branch, with a reason that names the real cause.
    """

    reason = "no_tv_library"


def vendor_dir() -> Path:
    """``<project root>/vendor/python``, whether or not it exists."""
    return Path(__file__).resolve().parents[3] / VENDOR_PYTHON


def _use_vendor_path() -> None:
    path = vendor_dir()
    if not path.is_dir():
        return
    entry = str(path)
    if entry not in sys.path:
        sys.path.insert(0, entry)


def _imports() -> dict[str, Any]:
    """The three library names this module needs, or :class:`TVNoLibrary`."""
    _use_vendor_path()
    try:
        from pywebostv.connection import (REGISTRATION_PAYLOAD, WebOSClient,
                                          WebOSWebSocketClient)
        from ws4py.exc import HandshakeError
    except Exception as exc:  # ImportError, or a broken bundled copy
        raise TVNoLibrary(
            "the bundled TV transport (pywebostv) is missing from vendor/python",
            detail={"error": f"{exc.__class__.__name__}: {exc}"[:200],
                    "vendor": str(vendor_dir())},
        ) from exc
    return {
        "registration_payload": REGISTRATION_PAYLOAD,
        "client": WebOSWebSocketClient,
        "webos_client": WebOSClient,
        "handshake_error": HandshakeError,
    }


def _params(cls: Any) -> set[str]:
    """The keyword names this class's constructor actually takes."""
    try:
        return set(inspect.signature(cls.__init__).parameters) - {"self"}
    except (TypeError, ValueError):  # pragma: no cover - a builtin or a C class
        return set()


def open_client(host: str, *, secure: bool = False, port: int = 0) -> Any:
    """Build the library's own client class, whatever signature this version has.

    The bundled copy takes ``(host, secure=False)`` and builds the URL itself; a
    different build may take a port, or nothing but the host. Only the keywords the
    installed class declares are passed, so a version difference cannot raise
    "unexpected keyword argument" on his machine - which is exactly what one did.
    """
    cls = _imports()["webos_client"]
    params = _params(cls)
    kwargs: dict[str, Any] = {}
    if "secure" in params:
        kwargs["secure"] = bool(secure)
    if "port" in params and port:
        kwargs["port"] = int(port)
    try:
        return cls(host, **kwargs)
    except TypeError:
        # A signature we could not read: the plain host is always accepted.
        return cls(host)


def versions() -> dict[str, Any]:
    """Exactly which transport build is in this tree, for the diagnostic.

    The signatures are the point: a version that takes different arguments is the
    first thing to check when a set goes quiet, because it decides how the socket and
    the port are built.
    """
    try:
        mods = _imports()
    except TVNoLibrary as exc:
        return {"available": False, "error": str(exc)[:160], "vendor": str(vendor_dir())}
    import pywebostv

    connection = sys.modules.get("pywebostv.connection")
    ws4py = sys.modules.get("ws4py")
    return {
        "available": True,
        "pywebostv": getattr(pywebostv, "__version__", "") or "0.8.9 (bundled)",
        "path": str(getattr(connection, "__file__", "")),
        "bundled": str(vendor_dir()),
        "client_params": sorted(_params(mods["webos_client"])),
        "socket_params": sorted(_params(mods["client"])),
        "ws4py": str(getattr(ws4py, "__version__", "") or ""),
        # True only when the copy in use is the one in this tree. A pip-installed
        # pywebostv that won the import is a different build with different
        # signatures, and that has to be visible rather than guessed at.
        "bundled_in_use": str(vendor_dir()) in str(getattr(connection, "__file__", "")),
    }


def available() -> bool:
    """Can this build speak to a television at all?"""
    try:
        _imports()
    except TVNoLibrary:
        return False
    return True


def registration_payload(client_key: str = "", *, signed: bool = False) -> dict[str, Any]:
    """The register payload, signed or unsigned, with our stored key when we have one.

    The signed manifest (the library's own, the one LG's samples use) is refused by
    recent firmware with "403 Pairing rejected: blacklisted certificate detected",
    before any prompt is shown. The unsigned form - ``signatures`` removed and the
    ``signed`` block's permissions merged into the top-level list, sorted - is what
    those sets accept, and what aiowebostv sends.

    The library keeps this dict at module level and writes the key into it; a copy is
    handed out here so one television's key cannot follow another's request.
    """
    source = _imports()["registration_payload"]
    payload = json.loads(json.dumps(source))  # a deep copy: nested manifest and all
    manifest = dict(payload.get("manifest") or {})
    if signed:
        payload["manifest"] = manifest
    else:
        manifest.pop("signatures", None)
        signed_block = manifest.get("signed") or {}
        permissions = list(manifest.get("permissions") or [])
        for permission in signed_block.get("permissions") or []:
            if permission not in permissions:
                permissions.append(permission)
        manifest["permissions"] = sorted(permissions)
        payload["manifest"] = manifest
    payload["pairingType"] = "PROMPT"
    payload["forcePairing"] = False
    if client_key:
        payload["client-key"] = client_key
    else:
        payload.pop("client-key", None)
    return payload


# --------------------------------------------------------------------------- trace
def _short_frame(text: str, limit: int = 1500) -> str:
    """The frame as it was on the wire, shortened only when it is very long."""
    body = str(text or "")
    return body if len(body) <= limit else body[:limit] + f"... ({len(body)} bytes)"


class WireTrace:
    """Every frame that crossed the television socket, in order, with its time.

    This exists because a set can accept the secure socket and then say nothing, and
    "nothing" is not a thing to guess about: the register frame we sent, every frame
    that came back (its type and its full JSON), and how long we waited are the facts
    that decide the next move. It is read by the diagnostic and never becomes a
    sentence by itself.
    """

    MAX_EVENTS = 40

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.started = time.monotonic()

    def add(self, kind: str, **data: Any) -> None:
        if len(self.events) >= self.MAX_EVENTS:
            return
        self.events.append({"t_ms": int((time.monotonic() - self.started) * 1000),
                            "kind": kind, **data})

    def elapsed_ms(self) -> int:
        return int((time.monotonic() - self.started) * 1000)

    def received(self) -> list[dict[str, Any]]:
        return [item for item in self.events if item.get("kind") == "recv"]

    def received_types(self) -> list[str]:
        return [str(item.get("type") or "") for item in self.received()]

    def prompt_seen(self) -> bool:
        for item in self.received():
            frame = item.get("frame") or ""
            if "PROMPT" in str(frame):
                return True
        return False

    def sent(self) -> list[dict[str, Any]]:
        return [item for item in self.events if item.get("kind") == "sent"]

    def summary(self) -> dict[str, Any]:
        return {
            "elapsed_ms": self.elapsed_ms(),
            "sent_frames": len(self.sent()),
            "received_frames": len(self.received()),
            "received_types": self.received_types(),
            "prompt_seen": self.prompt_seen(),
            "closed": any(item.get("kind") == "closed" for item in self.events),
        }


# --------------------------------------------------------------------------- socket
def _client_class() -> type:
    """A ws4py client that hands every frame to a queue and remembers the answer line.

    The library's own client is threaded: a reader thread owns the socket, so a frame
    arrives as a callback, not as a return value. The protocol layer above wants
    ``recv``, so the frames land in a queue here, and a closed socket becomes a
    sentinel rather than silence - which is what lets a declined prompt be told apart
    from a prompt nobody touched.
    """

    base = _imports()["client"]

    class _InboxClient(base):  # type: ignore[misc, valid-type]
        def __init__(self, url: str, *, timeout: float = OPEN_TIMEOUT_SECONDS,
                     ssl_options: dict[str, Any] | None = None):
            self.inbox: queue.Queue[str] = queue.Queue()
            self.closed_event = threading.Event()
            # The line the television answered the upgrade with. Empty when it
            # upgraded properly, and the readable form of "what answered" when not.
            self.response_line = ""
            super().__init__(url, ssl_options=ssl_options or {})
            if self.sock is not None:
                self.sock.settimeout(timeout)

        # The library strips ``Origin``; this records why the handshake was refused.
        def process_response_line(self, response_line: Any) -> Any:
            try:
                self.response_line = (
                    response_line.decode("utf-8", "replace")
                    if isinstance(response_line, (bytes, bytearray))
                    else str(response_line)
                ).strip()
            except Exception:  # pragma: no cover - never fail on a diagnostic
                self.response_line = ""
            return super().process_response_line(response_line)

        def handshake_ok(self) -> None:
            # The socket was created with a connect timeout. The reader thread blocks
            # in recv for as long as the connection lives, so the timeout goes before
            # the thread starts, never after.
            try:
                if self.sock is not None:
                    self.sock.settimeout(None)
            except OSError:  # pragma: no cover - a socket already closed
                pass
            super().handshake_ok()

        def received_message(self, message: Any) -> None:
            try:
                self.inbox.put(str(message))
            except Exception:  # pragma: no cover - a queue never refuses a put
                pass

        def run(self) -> None:
            # ws4py's reader loop is its own thread. When the connection is closed
            # underneath it, its next read hits a socket that is already gone; that
            # shutdown noise is swallowed here so a finished command does not print a
            # traceback into the log. Anything else still surfaces.
            try:
                super().run()
            except (AttributeError, OSError, ValueError):
                pass

        def closed(self, code: Any = None, reason: Any = None) -> None:
            self.closed_event.set()
            try:
                super().closed(code, reason)
            except Exception:  # pragma: no cover - ws4py's own bookkeeping
                pass
            self.inbox.put(_MARKER)

    return _InboxClient


class LibrarySocket(webos.SocketLike):
    """One WebSocket from the library, in the three calls the protocol layer uses."""

    def __init__(self, url: str, *, timeout: float = OPEN_TIMEOUT_SECONDS,
                 secure: bool | None = None, trace: "WireTrace | None" = None):
        self.url = url
        self.trace = trace or WireTrace()
        is_secure = url.startswith("wss://") if secure is None else bool(secure)
        self.secure = is_secure
        # A television cannot hold a public certificate, so its self-signed one is not
        # verified - LG's own client does the same. ws4py applies exactly that when
        # ``ssl_options`` does not name ``cert_reqs``: it builds the context with
        # check_hostname off and verify_mode CERT_NONE. Passing cert_reqs here would
        # *skip* that adjustment and leave verification on, which is why it is empty.
        options: dict[str, Any] = {}
        cls = _client_class()
        self._client = cls(url, timeout=timeout, ssl_options=options)
        self.connected = False

    # -- the three calls --------------------------------------------------
    def connect(self) -> None:
        """Upgrade the socket, or raise one of our own reasons for why not."""
        handshake_error = _imports()["handshake_error"]
        try:
            self._client.connect()
        except handshake_error as exc:
            self._client.close_connection()
            raise webos.TVNotWebSocket(
                "the address answered, but not with a WebSocket upgrade",
                detail={
                    "url": self.url,
                    "first_line": self._client.response_line,
                    "raw": str(exc)[:200],
                },
            ) from exc
        except OSError as exc:
            # socket.timeout is an OSError too, and classify_socket_error keeps the
            # four meanings apart: aborted locally, reset by the set, refused, timeout.
            self._client.close_connection()
            raise classify_socket_error(exc, url=self.url) from exc
        except Exception as exc:
            self._client.close_connection()
            raise webos.TVNotWebSocket(
                "the connection failed in a way a television does not",
                detail={"url": self.url, "first_line": self._client.response_line,
                        "raw": f"{exc.__class__.__name__}: {exc}"[:200]},
            ) from exc
        self.connected = True

    def send(self, text: str) -> None:
        try:
            self._client.send(text)
            self.trace.add("sent", bytes=len(str(text or "")), url=self.url,
                           frame=_short_frame(text))
        except Exception as exc:
            raise webos.TVError(
                "the frame could not be written",
                detail={"error": f"{exc.__class__.__name__}: {exc}"[:200]},
            ) from exc

    def recv(self, timeout: float | None = None) -> str:
        try:
            item = self._client.inbox.get(timeout=timeout)
        except queue.Empty:
            if self._client.closed_event.is_set():
                # The television hung up: a declined prompt, a refused key, or a set
                # that went to standby mid-request. Not a timeout.
                self.trace.add("closed", url=self.url)
                raise ConnectionResetError("the television closed the connection")
            raise TimeoutError("no frame arrived in time")
        if item == _MARKER:
            self.trace.add("closed", url=self.url)
            raise ConnectionResetError("the television closed the connection")
        kind = ""
        try:
            kind = str(json.loads(item).get("type") or "")
        except (TypeError, ValueError):
            kind = ""
        self.trace.add("recv", bytes=len(item), type=kind, url=self.url,
                       frame=_short_frame(item))
        return item

    def close(self) -> None:
        self.connected = False
        try:
            # The polite close frame first, so the set sees a clean disconnect and
            # does not treat the next command as a second client.
            self._client.close()
        except Exception:  # pragma: no cover - a dead socket closes itself
            pass
        try:
            if not self._client.terminated:
                self._client.close_connection()
        except Exception:  # pragma: no cover
            pass


# --------------------------------------------------------------------------- client
class LibraryTV(webos.WebOSTV):
    """The same television, with the library holding the socket.

    Every ssap URI, every reading and every command is inherited unchanged; only the
    three transport calls and the remote-key frame are replaced. ``secure=None`` tries
    ``ws://host:3000`` first and ``wss://host:3001`` second, which is the pair of
    ports a webOS set listens on.
    """

    def __init__(
        self,
        host: str,
        client_key: str = "",
        *,
        port: int = webos.DEFAULT_PORT,
        secure: bool | None = None,
        open_timeout: float = OPEN_TIMEOUT_SECONDS,
        register_mode: str = "",
        **kwargs: Any,
    ):
        super().__init__(host, client_key, port=port, **kwargs)
        # Which manifest this installation last got through with: "unsigned" by
        # default, because recent firmware refuses the signed one outright. The other
        # mode is tried once on the same socket when the set answers with an error.
        self.register_mode = (register_mode if register_mode in {"signed", "unsigned"}
                              else "unsigned")
        self.secure = secure
        self.open_timeout = float(open_timeout)
        # The mode that last worked, so a working television is not tried twice on
        # every command: ("wss", 3001) or ("ws", 3000).
        self.mode: tuple[str, int] = ("ws", port) if secure is False else ("wss", 3001)
        self.last_handshake: list[dict[str, Any]] = []
        # The frames of the most recent attempt, for the diagnostic.
        self.trace = WireTrace()

    # -- the two addresses ------------------------------------------------
    def _modes(self) -> list[tuple[str, int]]:
        if self.secure is True:
            return [("wss", 3001)]
        if self.secure is False:
            return [("ws", self.port)]
        # His 50UT80006LB accepts only the secure socket: a plain request to port 3000
        # is reset, while wss on 3001 answers 101 and upgrades. So 3001 goes first, and
        # 3000 is the fallback for an older set - a reset on 3000 must never stop the
        # attempt before 3001 has been tried.
        if getattr(self, "_worked", False):
            return [self.mode]
        return [("wss", 3001), ("ws", self.port)]

    @staticmethod
    def _url(scheme: str, host: str, port: int, path: str = "/") -> str:
        return f"{scheme}://{host}:{int(port)}{path}"

    def _open(self, timeout: float) -> webos.SocketLike:
        failures: list[webos.TVError] = []
        for scheme, port in self._modes():
            url = self._url(scheme, self.host, port)
            sock = LibrarySocket(url, timeout=timeout, secure=(scheme == "wss"),
                                 trace=self.trace)
            self.trace.add("upgrade", url=url, scheme=scheme, port=port)
            try:
                sock.connect()
            except webos.TVError as exc:
                exc.detail.setdefault("scheme", scheme)
                exc.detail.setdefault("port", port)
                self.trace.add("upgrade_failed", url=url, reason=exc.reason,
                               first_line=str(exc.detail.get("first_line") or "")[:120])
                failures.append(exc)
                continue
            self.mode = (scheme, port)
            self._worked = True
            self.last_handshake = [{"scheme": scheme, "port": port, "state": "open"}]
            return sock
        # Something answered but not as a television is the more useful fact: it means
        # the address and the port are right and the protocol is not. Otherwise the
        # first failure stands, which is the plain port being unreachable.
        # What is worth telling him, in order: something answered but not as a
        # television, then a local filter cutting the socket, then the set resetting
        # it, then the plain port being refused or silent.
        for kind in (webos.TVNotWebSocket, webos.TVLocalAbort, webos.TVRemoteReset,
                     webos.TVRefused, webos.TVTimeout):
            for exc in failures:
                if isinstance(exc, kind):
                    exc.detail.setdefault("attempts", [
                        {"port": item.detail.get("port"),
                         "first_line": item.detail.get("first_line", ""),
                         "reason": item.reason}
                        for item in failures
                    ])
                    raise exc
        if failures:
            first = failures[0]
            first.detail.setdefault("attempts", [
                {"port": item.detail.get("port"), "reason": item.reason} for item in failures
            ])
            raise first
        raise webos.TVOffline("no television address", detail={"host": self.host})

    # -- the register frame ----------------------------------------------
    def send_register(self, sock: webos.SocketLike, *, mode: str = "") -> str:
        """Write one register frame and say which manifest went. After it, the TV was asked.

        This is the boundary the reply is built on: before it, nothing reached the
        television; after it, the request is on a live socket and the prompt is the
        set's to show. The mode is ``unsigned`` (default) or ``signed``.
        """
        chosen = mode if mode in {"signed", "unsigned"} else self.register_mode
        payload = registration_payload(self.client_key, signed=(chosen == "signed"))
        frame = {"type": "register", "id": f"jarvis_{uuid.uuid4().hex[:12]}",
                 "payload": payload}
        body = json.dumps(frame, ensure_ascii=False)
        # The exact frame, kept: whether the manifest is the library's own, whether
        # pairingType is PROMPT, and whether a client-key went with it are the three
        # things worth checking when a set stays silent.
        self.trace.add("register", bytes=len(body), payload_keys=sorted(payload),
                       pairing_type=str(payload.get("pairingType") or ""),
                       has_client_key=bool(payload.get("client-key")),
                       manifest_signed=(chosen == "signed"),
                       permissions=len((payload.get("manifest") or {}).get("permissions") or []),
                       frame=_short_frame(body))
        sock.send(body)
        self._sent_mode = chosen
        return chosen

    # -- reading the answer, including the set's own refusal --------------
    def await_registration(self, sock: webos.SocketLike, *,
                           wait_seconds: float) -> webos.Registration:
        """Read the answer to a register, and act on the set's error frame.

        A refusal is information, not silence: recent firmware answers the signed
        manifest with ``{"type":"error","error":"403 Pairing rejected: blacklisted
        certificate detected"}`` and shows no prompt at all. That frame is kept in the
        trace, and the other manifest is sent once on the same socket - signed if we
        tried unsigned, unsigned if we tried signed - then the one that worked is
        remembered for next time.
        """
        mode = str(getattr(self, "_sent_mode", self.register_mode))
        deadline = self._clock() + max(1.0, wait_seconds)
        retried = False
        while self._clock() < deadline:
            remaining = max(0.2, deadline - self._clock())
            try:
                raw = sock.recv(timeout=remaining)
            except TimeoutError:
                break
            except Exception as exc:
                if webos._is_closed(exc):
                    break
                raise
            if not raw:
                break
            try:
                message = json.loads(raw)
            except (TypeError, ValueError):
                continue
            kind = str(message.get("type") or "")
            if kind == "registered":
                data = message.get("payload") or {}
                key = str(data.get("client-key") or self.client_key or "")
                if not key:
                    raise webos.TVError("the TV registered but sent no client key")
                self.register_mode = mode
                self.trace.add("registered", mode=mode,
                               device_name=str(data.get("deviceName") or ""))
                return webos.Registration(
                    client_key=key,
                    device_name=str(data.get("deviceName") or ""),
                    detail={"device_name": data.get("deviceName", ""),
                            "register_mode": mode},
                )
            if kind == "error":
                error = str(message.get("error") or message.get("payload") or "")
                self.trace.add("error_frame", mode=mode, error=error[:300],
                               frame=_short_frame(raw))
                if not retried:
                    other = "signed" if mode == "unsigned" else "unsigned"
                    retried = True
                    mode = self.send_register(sock, mode=other)
                    self.trace.add("register_retry", mode=mode, because=error[:120])
                    deadline = self._clock() + max(1.0, wait_seconds)
                    continue
                raise TVRegisterRejected(
                    error or "the television refused the register",
                    detail={"error": error[:300], "tried": [mode]},
                )
            if kind in {"hello", "response", "request"}:
                continue
        raise webos.TVPairTimeout(
            f"no answer in {int(wait_seconds)}s",
            detail={"waited_seconds": int(wait_seconds), "host": self.host,
                    "register_mode": mode},
        )

    # -- the pointer socket, for remote keys ------------------------------
    def _open_socket_path(self, path: str) -> webos.SocketLike:
        """The pointer socket the set hands out for key presses.

        It is a WebSocket on the same television, so it comes up the same way, and it
        reads the library's line protocol rather than a JSON frame.
        """
        target = str(path or "").strip()
        if not target:
            raise webos.TVCommandFailed("the television did not hand out a pointer socket")
        secure = target.startswith("wss://")
        sock = LibrarySocket(target, timeout=POINTER_TIMEOUT_SECONDS, secure=secure)
        try:
            sock.connect()
        except webos.TVError as exc:
            raise webos.TVCommandFailed(
                "the pointer socket refused the connection",
                detail={"error": exc.reason, "url": target},
            ) from exc
        return sock

    def press_key(self, key: str) -> dict[str, Any]:
        """One remote-control key, in the frame the set actually reads."""
        answer = self.request("ssap://com.webos.service.networkinput/getPointerInputSocket")
        pointer = self._open_socket_path(str(answer.get("socketPath") or ""))
        try:
            pointer.send(f"type:button\nname:{key}\n\n")
        finally:
            pointer.close()
        return {"returnValue": True, "key": key}


def client(host: str, client_key: str = "", *, port: int = webos.DEFAULT_PORT,
           secure: bool | None = None, register_mode: str = "") -> LibraryTV:
    """A television client, or :class:`TVNoLibrary` when the build has no transport."""
    _imports()
    return LibraryTV(host, client_key, port=port, secure=secure,
                     register_mode=register_mode)


# --------------------------------------------------------------------------- diagnostic
def _upgrade_request(host: str, port: int) -> bytes:
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    return (
        f"GET / HTTP/1.1\r\n"
        f"Host: {host}:{int(port)}\r\n"
        f"Upgrade: websocket\r\n"
        f"Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        f"Sec-WebSocket-Version: 13\r\n"
        f"\r\n"
    ).encode("ascii")


def probe_handshake(host: str, *, ports: Iterable[int] = (3001, 3000),
                    timeout: float = 2.0) -> list[dict[str, Any]]:
    """Ask each port for a WebSocket upgrade and keep what it answers.

    This is the diagnostic that names what answered instead of guessing: the first
    line of the reply (``HTTP/1.1 101 Switching Protocols`` for a set that is ready,
    ``HTTP/1.1 400 Bad Request`` or a proxy's page for something that is not), and
    the first bytes of it, shortened. No key is sent, no prompt appears, and nothing
    is registered: one request per port, read-only. 3001 (wss) is reported first,
    because that is the port a recent set answers on.
    """
    address = str(host or "").strip()
    if not address:
        return []
    readings: list[dict[str, Any]] = []
    for port in ports:
        entry: dict[str, Any] = {"host": address, "port": int(port), "state": "",
                                 "first_line": "", "bytes": "", "is_websocket": False}
        raw = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        raw.settimeout(timeout)
        try:
            raw.connect((address, int(port)))
        except OSError as exc:
            # The same four reasons the client uses, so the diagnostic and the reply
            # agree: refused, timeout, aborted here, reset by the set.
            kind = classify_socket_error(exc, url=f"{address}:{port}")
            entry["state"] = {"refused": "refused", "timeout": "timeout",
                              "local_abort": "local_abort",
                              "remote_reset": "remote_reset"}.get(kind.reason, "refused")
            entry["error"] = f"{exc.__class__.__name__}: {exc}"[:160]
            entry["code"] = getattr(exc, "winerror", None) or getattr(exc, "errno", None) or 0
            readings.append(entry)
            continue
        conn: Any = raw
        if int(port) == 3001:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
            try:
                conn = context.wrap_socket(raw, server_hostname=address)
            except (ssl.SSLError, OSError) as exc:
                entry["state"] = "tls_failed"
                entry["error"] = exc.__class__.__name__
                try:
                    raw.close()
                except OSError:
                    pass
                readings.append(entry)
                continue
        entry["state"] = "open"
        try:
            conn.sendall(_upgrade_request(address, int(port)))
            answer = b""
            while b"\r\n\r\n" not in answer and len(answer) < 512:
                chunk = conn.recv(256)
                if not chunk:
                    break
                answer += chunk
        except socket.timeout:
            entry["state"] = "open_no_answer"
        except ConnectionResetError as exc:
            # The port opened and then reset the request: a plain port that will not
            # speak WebSocket, which is exactly what his set does on 3000.
            entry["state"] = "open_reset"
            entry["error"] = exc.__class__.__name__
        except OSError as exc:
            entry["state"] = "open"
            entry["error"] = exc.__class__.__name__
        finally:
            try:
                conn.close()
            except OSError:  # pragma: no cover
                pass
        if answer:
            text = answer.decode("utf-8", "replace")
            first_line = text.splitlines()[0].strip() if text.splitlines() else ""
            entry["first_line"] = first_line[:120]
            entry["bytes"] = " ".join(text.split())[:160]
            entry["is_websocket"] = "101" in first_line.split(" ")[:2] or "101 Switching" in first_line
        readings.append(entry)
    return readings
