"""The LG webOS second-screen protocol, as much of it as the TV tools need.

Every command JARVIS sends the TV is a JSON message over one WebSocket on port
3000, and the first one is always ``register``: the TV answers it by putting a
"allow this device?" prompt on the screen for about thirty seconds. That prompt is
the whole reason this module exists as its own layer - a client that retries
quietly when nobody presses Accept would leave him staring at a chat that says
"connecting" while the TV has already forgotten the request.

So the rules here are:

* one register, one wait, one answer. A declined or expired prompt raises
  :class:`TVPairDeclined` / :class:`TVPairTimeout` with the seconds that passed,
  and the caller says so in words instead of trying again.
* the client key the TV hands back is the only thing that makes later commands
  work without a prompt, so it is returned to be stored, never invented.
* the transport is injectable (``transport=``), so the protocol above it is tested
  without a television: the tests speak the same JSON to a fake socket.

The URIs are the ones LG's own ``luna-send`` accepts on webOS 3.x through 6.x. A
TV that does not know one answers ``{"returnValue": false}`` or an error, which
:class:`WebOSTV.request` reports as :class:`TVCommandFailed` rather than pretending.
"""
from __future__ import annotations

import json
import socket
import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Iterable

# The prompt on the TV lasts about thirty seconds; we wait a little longer than the
# prompt so an Accept pressed at the last second still counts, and never re-send.
PAIR_WAIT_SECONDS = 32.0
DEFAULT_PORT = 3000
REQUEST_TIMEOUT_SECONDS = 8.0

# Every permission a control app can ask for, named the way LG's own samples do.
# A TV shows the same prompt either way; the list is what lets the granted key use
# the app, audio, channel and power URIs below without a second question.
PERMISSIONS = [
    "LAUNCH",
    "LAUNCH_WEBAPP",
    "APP_TO_APP",
    "CONTROL_AUDIO",
    "CONTROL_DISPLAY",
    "CONTROL_INPUT_JOYSTICK",
    "CONTROL_INPUT_MEDIA_PLAYBACK",
    "CONTROL_INPUT_MEDIA_RECORDING",
    "CONTROL_INPUT_TV",
    "CONTROL_INPUT_TEXT",
    "CONTROL_MOUSE_AND_KEYBOARD",
    "CONTROL_POWER",
    "READ_APP_STATUS",
    "READ_CURRENT_CHANNEL",
    "READ_INPUT_DEVICE_LIST",
    "READ_INSTALLED_APPS",
    "READ_LGE_SDX",
    "READ_NETWORK_STATE",
    "READ_POWER_STATE",
    "READ_RUNNING_APPS",
    "READ_SETTINGS",
    "READ_TV_CHANNEL_LIST",
    "READ_UPDATE_INFO",
    "UPDATE_FROM_REMOTE_APP",
    "WRITE_NOTIFICATION_ALERT",
    "WRITE_NOTIFICATION_TOAST",
    "CONTROL_TV_SCREEN",
    "CONTROL_TV_STANBY",
]

MANIFEST = {
    "manifestVersion": 1,
    "appVersion": "1.0",
    "signed": {
        "created": "20260101",
        "appId": "com.instinct.jarvis",
        "vendorId": "com.instinct",
        "localizedAppNames": {"": "JARVIS"},
        "localizedVendorNames": {"": "Instinct"},
        "permissions": PERMISSIONS,
        "serial": "2f9d6c1a7b3e4d5f8a9b0c1d2e3f4a5b",
    },
}

# The remote keys the pointer socket understands, and the Arabic he may say instead.
# A key outside this table is a refusal, so the model can name a key but not invent
# a message the TV would have to guess at.
KEYS: dict[str, str] = {
    "up": "UP",
    "down": "DOWN",
    "left": "LEFT",
    "right": "RIGHT",
    "ok": "ENTER",
    "enter": "ENTER",
    "select": "ENTER",
    "back": "BACK",
    "home": "HOME",
    "exit": "EXIT",
    "menu": "MENU",
    "info": "INFO",
    "guide": "GUIDE",
    "play": "PLAY",
    "pause": "PAUSE",
    "stop": "STOP",
    "rewind": "REWIND",
    "fastforward": "FASTFORWARD",
    "ff": "FASTFORWARD",
    "red": "RED",
    "green": "GREEN",
    "yellow": "YELLOW",
    "blue": "BLUE",
    "channelup": "CHANNELUP",
    "channeldown": "CHANNELDOWN",
    "volumeup": "VOLUMEUP",
    "volumedown": "VOLUMEDOWN",
    "mute": "MUTE",
    "0": "0",
    "1": "1",
    "2": "2",
    "3": "3",
    "4": "4",
    "5": "5",
    "6": "6",
    "7": "7",
    "8": "8",
    "9": "9",
}

# The Arabic and English words he uses for the same keys.
KEY_WORDS: dict[str, tuple[str, ...]] = {
    "up": ("فوق", "للفوق", "اعلى", "أعلى", "up"),
    "down": ("تحت", "للتحت", "اسفل", "أسفل", "down"),
    "left": ("شمال", "يسار", "left"),
    "right": ("يمين", "right"),
    "ok": ("اوك", "أوك", "اوكي", "موافق", "ok", "okay", "enter", "select"),
    "back": ("رجوع", "ارجع", "back", "return"),
    "home": ("الرئيسيه", "الرئيسية", "هوم", "home"),
    "exit": ("خروج", "اقفل القائمه", "exit"),
    "play": ("شغل", "تشغيل", "play"),
    "pause": ("ايقاف مؤقت", "وقف مؤقت", "pause"),
    "stop": ("وقف", "stop"),
    "rewind": ("ارجع لورا", "rewind"),
    "fastforward": ("قدم", "fastforward", "ff"),
    "red": ("احمر", "أحمر", "red"),
    "green": ("اخضر", "أخضر", "green"),
    "yellow": ("اصفر", "أصفر", "yellow"),
    "blue": ("ازرق", "أزرق", "blue"),
}


class TVError(Exception):
    """Anything the TV layer could not do, with a reason the reply writer reads."""

    reason = "tv_error"

    def __init__(self, message: str = "", *, detail: dict[str, Any] | None = None):
        super().__init__(message or self.reason)
        self.message = message or self.reason
        self.detail = dict(detail or {})


class TVOffline(TVError):
    """The TV did not answer at all: switched off, or not on this network."""

    reason = "offline"


class TVUnpaired(TVError):
    """The stored client key is missing or the TV refused it: pair again."""

    reason = "unpaired"


class TVPairDeclined(TVError):
    """Someone pressed "refuse" on the TV, or the prompt was dismissed."""

    reason = "pair_declined"


class TVPairTimeout(TVError):
    """The prompt expired before it was accepted. It lasts about thirty seconds."""

    reason = "pair_timeout"


class TVCommandFailed(TVError):
    """The TV answered, and said no: an unknown app, channel or URI."""

    reason = "command_failed"


class TVUnavailable(TVError):
    """The WebSocket client is not installed, so nothing can be sent at all."""

    reason = "no_websocket_client"


class TVRefused(TVOffline):
    """Nothing is listening on the control port: the set is off or elsewhere."""

    reason = "refused"


class TVTimeout(TVOffline):
    """The address never answered in time: no refusal, no reset, just silence."""

    reason = "timeout"


class TVLocalAbort(TVError):
    """Something on *this* laptop cut the connection after it was established.

    Windows reports it as WSAECONNABORTED, and the wording matters: "aborted by the
    software in your host machine" is not the television refusing anything. A VPN, a
    proxy client or an antivirus web filter is the usual cause, and the set cannot be
    blamed or fixed from here.
    """

    reason = "local_abort"


class TVRemoteReset(TVError):
    """The set itself closed the connection: it is there, and it refused control."""

    reason = "remote_reset"


class TVNotWebSocket(TVError):
    """Something answered on the port, but not the way a television does.

    Usually a proxy in front of the request (a laptop-wide HTTP proxy sends the
    handshake to itself, not to the TV), a different device on that address, or a
    TV whose control port speaks something other than the second-screen protocol.
    The library's own words are kept in ``detail["raw"]`` for the diagnostic and
    never reach the chat.
    """

    reason = "not_websocket"


# --------------------------------------------------------------------------- transport
class SocketLike:
    """The three calls this module needs from a WebSocket."""

    def send(self, text: str) -> None:  # pragma: no cover - protocol
        raise NotImplementedError

    def recv(self, timeout: float | None = None) -> str:  # pragma: no cover - protocol
        raise NotImplementedError

    def close(self) -> None:  # pragma: no cover - protocol
        raise NotImplementedError


class _WebsocketsSocket(SocketLike):
    """A real socket, from the ``websockets`` package uvicorn already installs."""

    def __init__(self, url: str, *, open_timeout: float):
        try:
            from websockets.sync.client import connect
        except ImportError as exc:  # pragma: no cover - depends on the machine
            raise TVUnavailable(
                "websockets is not installed; run: pip install websockets",
            ) from exc
        options: dict[str, Any] = {
            "open_timeout": open_timeout,
            "close_timeout": 1,
            "max_size": None,
        }
        # A television is on the local network. The WebSocket client honours
        # HTTP_PROXY / HTTPS_PROXY from the environment, and a laptop-wide proxy
        # then answers the handshake itself: that is one of the ways the library's
        # "did not receive a valid HTTP response" reaches a request meant for the
        # TV. The proxy is switched off here, for this connection only.
        try:
            import inspect

            if "proxy" in inspect.signature(connect).parameters:
                options["proxy"] = None
        except (TypeError, ValueError):  # pragma: no cover - an unusual build
            pass
        self._conn = connect(url, **options)

    def send(self, text: str) -> None:
        self._conn.send(text)

    def recv(self, timeout: float | None = None) -> str:
        return self._conn.recv(timeout=timeout)

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:  # pragma: no cover - a dead socket closes itself
            pass


Transport = Callable[[str, float], SocketLike]


def default_transport(url: str, open_timeout: float) -> SocketLike:
    return _WebsocketsSocket(url, open_timeout=open_timeout)


@dataclass(frozen=True)
class Registration:
    """What the TV said to a register: its key, and the name it gave itself."""

    client_key: str
    device_name: str = ""
    detail: dict[str, Any] | None = None


def _is_closed(exc: BaseException) -> bool:
    """True for the socket-closed family, without importing the WebSocket library."""
    if isinstance(exc, OSError):
        return True
    name = exc.__class__.__name__
    return "ConnectionClosed" in name or name in {"ConnectionClosedOK", "ConnectionClosedError"}


def _message(kind: str, payload: dict[str, Any] | None = None, *, uri: str = "", msg_id: str = "") -> str:
    body: dict[str, Any] = {"id": msg_id or f"jarvis_{uuid.uuid4().hex[:12]}", "type": kind}
    if uri:
        body["uri"] = uri
    body["payload"] = payload or {}
    return json.dumps(body, ensure_ascii=False)


def normalise_key(word: str) -> str:
    """His word for a key -> the name the pointer socket wants, or ""."""
    folded = " ".join(str(word or "").strip().lower().split())
    if not folded:
        return ""
    if folded in KEYS:
        return KEYS[folded]
    compact = folded.replace(" ", "")
    if compact in KEYS:
        return KEYS[compact]
    for canonical, words in KEY_WORDS.items():
        if folded in words or compact in words:
            return KEYS.get(canonical, "")
    return ""


class WebOSTV:
    """One television, addressed by IP, with a client key it gave us once.

    ``transport`` is swapped in the tests; ``clock`` lets a test move time forward
    without sleeping. Neither is needed in normal use.
    """

    def __init__(
        self,
        host: str,
        client_key: str = "",
        *,
        port: int = DEFAULT_PORT,
        transport: Transport | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        request_timeout: float = REQUEST_TIMEOUT_SECONDS,
    ):
        self.host = (host or "").strip()
        self.client_key = client_key or ""
        self.port = int(port or DEFAULT_PORT)
        self._transport = transport or default_transport
        self._clock = clock
        self._sleep = sleep
        self.request_timeout = request_timeout

    @property
    def url(self) -> str:
        return f"ws://{self.host}:{self.port}"

    # -- connection -------------------------------------------------------
    def _open(self, timeout: float) -> SocketLike:
        try:
            return self._transport(self.url, timeout)
        except TVError:
            raise
        except OSError as exc:
            raise TVOffline(
                f"{self.host}:{self.port} did not answer ({exc.__class__.__name__})",
                detail={"host": self.host, "port": self.port},
            ) from exc
        except Exception as exc:  # websockets raises its own handshake errors
            name = exc.__class__.__name__
            if "InvalidStatus" in name:
                raise TVOffline(f"handshake refused by {self.host}") from exc
            # Anything else that came back from the address is "not a TV": the
            # library's text is kept for the diagnostic and never becomes the reply.
            raise TVNotWebSocket(
                "something answered on the port, but not as a webOS TV",
                detail={"raw": str(exc)[:200], "host": self.host},
            ) from exc

    def send_register(self, sock: SocketLike) -> None:
        """Write the one register frame. After this returns, the TV has been asked.

        This is the boundary the reply is built on: before it, nothing has reached
        the television and no prompt can be on its screen; after it, the request is
        on a live socket and the prompt is the TV's to show.
        """
        payload: dict[str, Any] = {
            "forcePairing": False,
            "pairingType": "PROMPT",
            "manifest": MANIFEST,
        }
        if self.client_key:
            payload["client-key"] = self.client_key
        sock.send(_message("register", payload))

    def _register(self, sock: SocketLike, *, wait_seconds: float) -> Registration:
        """Send register once and read the answer until the wait runs out.

        Nothing is re-sent. A timeout here is the prompt expiring on the TV, and
        that is a fact the caller has to tell him, not a reason to try again.
        """
        self.send_register(sock)
        return self.await_registration(sock, wait_seconds=wait_seconds)

    def await_registration(self, sock: SocketLike, *, wait_seconds: float) -> Registration:
        """Read the answer to a register that was already sent."""
        deadline = self._clock() + max(1.0, wait_seconds)
        last_error = ""
        while self._clock() < deadline:
            remaining = max(0.2, deadline - self._clock())
            try:
                raw = sock.recv(timeout=remaining)
            except TimeoutError:
                break
            except Exception as exc:
                # A television that closes the socket - because the prompt was
                # declined, or because it expired - raises the WebSocket library's
                # own close exception, which is not an OSError. Both mean the same
                # thing here: the prompt is gone, and it is not coming back.
                if _is_closed(exc):
                    last_error = str(exc)[:160] or "the TV closed the connection"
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
                    raise TVError("the TV registered but sent no client key")
                return Registration(
                    client_key=key,
                    device_name=str(data.get("deviceName") or ""),
                    detail={"device_name": data.get("deviceName", "")},
                )
            if kind == "error":
                error = str(message.get("error") or "")
                if "401" in error:
                    raise TVUnpaired("the TV refused the stored key", detail={"error": error})
                raise TVCommandFailed(error or "the TV refused the register", detail={"error": error})
            if kind in {"hello", "response", "request"}:
                # A hello or a stray response is not the answer we are waiting for.
                continue
        if self.client_key and not last_error:
            raise TVUnpaired("the TV closed the connection without confirming the key")
        if last_error:
            raise TVPairDeclined(last_error)
        raise TVPairTimeout(
            f"no answer in {int(wait_seconds)}s",
            detail={"waited_seconds": int(wait_seconds), "host": self.host},
        )

    # -- pairing ----------------------------------------------------------
    def pair(self, *, wait_seconds: float = PAIR_WAIT_SECONDS) -> Registration:
        """One pairing attempt: the TV shows its prompt, and we wait for the answer.

        The caller stores ``client_key`` on success. On failure this raises
        :class:`TVPairTimeout` or :class:`TVPairDeclined` and the caller tells him
        the prompt was on the screen and what to do about it; it never retries.
        """
        if not self.host:
            raise TVError("no TV address", detail={"reason": "no_host"})
        session = PairingSession(self, connect_timeout=min(6.0, wait_seconds))
        try:
            session.open()
            return session.wait(wait_seconds=wait_seconds)
        finally:
            session.close()

    # -- one request ------------------------------------------------------
    def request(
        self,
        uri: str,
        payload: dict[str, Any] | None = None,
        *,
        session: "TVSession | None" = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """One ``ssap://`` request. Uses ``session`` when given, else its own."""
        if session is not None:
            return session.request(uri, payload, timeout=timeout)
        with TVSession(self) as own:
            return own.request(uri, payload, timeout=timeout)

    # -- the commands the tools call --------------------------------------
    def status(self) -> dict[str, Any]:
        """Power, the app in front, the channel, the volume and the input, in one go.

        Each reading is asked for on its own: a TV that does not know one URI still
        answers the rest, and the reply can say which part it could not read.
        """
        readings: dict[str, Any] = {}
        missing: list[str] = []
        with TVSession(self) as session:
            for name, uri in (
                ("power", "ssap://com.webos.service.tvpower/power/getPowerState"),
                ("app", "ssap://com.webos.applicationManager/getForegroundAppInfo"),
                ("channel", "ssap://tv/getCurrentChannel"),
                ("volume", "ssap://audio/getVolume"),
                ("input", "ssap://tv/getCurrentExternalInputId"),
            ):
                try:
                    readings[name] = session.request(uri)
                except TVCommandFailed:
                    missing.append(name)
        detail = {
            "power_state": str(readings.get("power", {}).get("state") or ""),
            "app_id": str(readings.get("app", {}).get("appId") or ""),
            "channel": str(readings.get("channel", {}).get("channelNumber") or ""),
            "channel_name": str(readings.get("channel", {}).get("channelName") or ""),
            "volume": readings.get("volume", {}).get("volume"),
            "muted": readings.get("volume", {}).get("muted"),
            "input_id": str(readings.get("input", {}).get("currentInputId") or ""),
            "unread": missing,
            "host": self.host,
        }
        return detail

    def power_off(self) -> dict[str, Any]:
        return self.request("ssap://system/turnOff")

    def volume(self) -> dict[str, Any]:
        return self.request("ssap://audio/getVolume")

    def set_volume(self, level: int) -> dict[str, Any]:
        return self.request("ssap://audio/setVolume", {"volume": max(0, min(100, int(level)))})

    def volume_step(self, direction: str) -> dict[str, Any]:
        uri = "ssap://audio/volumeUp" if direction == "up" else "ssap://audio/volumeDown"
        return self.request(uri)

    def set_mute(self, muted: bool) -> dict[str, Any]:
        return self.request("ssap://audio/setMute", {"mute": bool(muted)})

    def current_channel(self) -> dict[str, Any]:
        return self.request("ssap://tv/getCurrentChannel")

    def channel_list(self) -> list[dict[str, Any]]:
        answer = self.request("ssap://tv/getChannelList")
        channels = answer.get("channelList") or []
        return [item for item in channels if isinstance(item, dict)]

    def open_channel_number(self, number: str) -> dict[str, Any]:
        return self.request("ssap://tv/openChannel", {"channelNumber": str(number)})

    def channel_step(self, direction: str) -> dict[str, Any]:
        uri = "ssap://tv/channelUp" if direction == "up" else "ssap://tv/channelDown"
        return self.request(uri)

    def app_list(self) -> list[dict[str, Any]]:
        answer = self.request("ssap://com.webos.applicationManager/listApps")
        apps = answer.get("apps") or []
        return [item for item in apps if isinstance(item, dict)]

    def launch_app(self, app_id: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.request(
            "ssap://system.launcher/launch", {"id": app_id, "params": params or {}}
        )

    def input_list(self) -> list[dict[str, Any]]:
        answer = self.request("ssap://tv/getExternalInputList")
        devices = answer.get("devices") or []
        return [item for item in devices if isinstance(item, dict)]

    def switch_input(self, input_id: str) -> dict[str, Any]:
        return self.request("ssap://tv/switchInput", {"inputId": input_id})

    # The browser app's own id: a URL handed to it directly cannot be routed to some
    # other handler by the launcher.
    BROWSER_APP = "com.webos.app.browser"

    def open_url(self, target: str) -> dict[str, Any]:
        """Open a page in the TV's own browser, in the first shape that the TV takes.

        The first hands the URL to the browser app itself (``params.target``); the
        second asks the launcher to open it. A TV that answers the first with an
        error gets the second, and the answer says which one it took, so a failure
        names the shape that failed instead of "browse does not work".
        """
        errors: list[str] = []
        try:
            self.request(
                "ssap://system.launcher/launch",
                {"id": self.BROWSER_APP, "params": {"target": target}},
            )
            return {"returnValue": True, "target": target, "via": "browser_app"}
        except TVUnpaired:
            raise
        except TVCommandFailed as exc:
            errors.append(f"browser_app: {exc.message[:120]}")
        try:
            self.request("ssap://system.launcher/open", {"target": target})
            return {"returnValue": True, "target": target, "via": "launcher_open"}
        except TVUnpaired:
            raise
        except TVCommandFailed as exc:
            errors.append(f"launcher_open: {exc.message[:120]}")
        raise TVCommandFailed(
            "the TV refused both ways of opening the address",
            detail={"errors": errors, "target": target},
        )

    def press_key(self, key: str) -> dict[str, Any]:
        """One remote-control key, over the pointer socket the TV hands out."""
        answer = self.request("ssap://com.webos.service.networkinput/getPointerInputSocket")
        path = str(answer.get("socketPath") or "")
        if not path:
            raise TVCommandFailed("the TV did not hand out a pointer socket")
        pointer = self._open_socket_path(path)
        try:
            pointer.send(json.dumps({"type": "button", "name": key}))
        finally:
            pointer.close()
        return {"returnValue": True, "key": key}

    def _open_socket_path(self, path: str) -> SocketLike:
        try:
            return self._transport(path, 6.0)
        except TVError:
            raise
        except Exception as exc:  # pragma: no cover - the TV's own socket path
            raise TVError(f"the pointer socket refused the connection: {exc}") from exc

    def network_mac(self) -> str:
        """The TV's MAC, for the wake-on-LAN packet that turns it back on."""
        answer = self.request("ssap://com.webos.service.connectionmanager/getinfo")
        for key in ("wiredInfo", "wifiInfo", "wired", "wifi"):
            block = answer.get(key)
            if isinstance(block, str):
                try:
                    block = json.loads(block)
                except (TypeError, ValueError):
                    block = None
            if isinstance(block, dict):
                mac = str(block.get("macAddress") or "").strip()
                if mac:
                    return mac
        return ""


class PairingSession:
    """One pairing attempt, in two halves the caller can report on separately.

    ``open`` connects and writes the register: if that fails, nothing reached the
    television and there is no prompt to look for. ``wait`` then reads the answer
    while the prompt is on the screen. Keeping them apart is what lets the reply say
    "the TV did not answer at all" instead of "press Allow" when the socket never
    came up.
    """

    def __init__(self, tv: WebOSTV, *, connect_timeout: float = 6.0):
        self.tv = tv
        self.connect_timeout = connect_timeout
        self.sock: SocketLike | None = None
        self.register_sent = False

    def open(self) -> None:
        """Connect and send the register. Raises :class:`TVOffline` if unreachable."""
        self.sock = self.tv._open(timeout=self.connect_timeout)
        try:
            self.tv.send_register(self.sock)
        except Exception as exc:
            self.close()
            raise TVError(f"the register could not be written: {exc}") from exc
        self.register_sent = True

    def wait(self, *, wait_seconds: float = PAIR_WAIT_SECONDS) -> Registration:
        if self.sock is None or not self.register_sent:
            raise TVError("the pairing session was never opened")
        return self.tv.await_registration(self.sock, wait_seconds=wait_seconds)

    def close(self) -> None:
        if self.sock is not None:
            self.sock.close()
            self.sock = None


def probe_port(host: str, port: int = DEFAULT_PORT, *, timeout: float = 2.0) -> dict[str, Any]:
    """Is anything listening on the TV's control port?

    The one fact that separates "the TV is off or on another network" from "the TV
    is there and something else went wrong". No protocol, no prompt: one TCP
    connect and its outcome.
    """
    address = str(host or "").strip()
    if not address:
        return {"host": "", "port": int(port), "state": "no_address"}
    try:
        with socket.create_connection((address, int(port)), timeout=timeout):
            return {"host": address, "port": int(port), "state": "open"}
    except socket.timeout:
        return {"host": address, "port": int(port), "state": "timeout"}
    except OSError as exc:
        return {"host": address, "port": int(port), "state": "refused",
                "error": exc.__class__.__name__}


class TVSession:
    """A registered connection held open for a few requests, then closed."""

    def __init__(self, tv: WebOSTV):
        self.tv = tv
        self._sock: SocketLike | None = None

    def __enter__(self) -> "TVSession":
        self._sock = self.tv._open(timeout=6.0)
        self.tv._register(self._sock, wait_seconds=self.tv.request_timeout)
        return self

    def __exit__(self, *_exc: object) -> None:
        if self._sock is not None:
            self._sock.close()
            self._sock = None

    def request(
        self,
        uri: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        if self._sock is None:
            raise TVError("the TV connection is closed")
        msg_id = f"jarvis_{uuid.uuid4().hex[:12]}"
        self._sock.send(_message("request", payload or {}, uri=uri, msg_id=msg_id))
        deadline = self.tv._clock() + float(timeout or self.tv.request_timeout)
        while self.tv._clock() < deadline:
            remaining = max(0.2, deadline - self.tv._clock())
            try:
                raw = self._sock.recv(timeout=remaining)
            except TimeoutError:
                break
            except Exception as exc:
                if _is_closed(exc):
                    raise TVCommandFailed(
                        "the TV closed the connection", detail={"uri": uri}
                    ) from exc
                raise
            if not raw:
                break
            try:
                message = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if str(message.get("id") or "") not in {"", msg_id}:
                continue
            kind = str(message.get("type") or "")
            if kind == "error":
                error = str(message.get("error") or "")
                if "401" in error:
                    raise TVUnpaired("the TV refused the stored key", detail={"error": error})
                raise TVCommandFailed(error or "the TV refused the request", detail={"uri": uri})
            if kind == "response":
                data = message.get("payload") or {}
                if isinstance(data, dict) and data.get("returnValue") is False:
                    raise TVCommandFailed(
                        "the TV answered returnValue false",
                        detail={"uri": uri, "payload": data},
                    )
                return dict(data) if isinstance(data, dict) else {}
        raise TVCommandFailed("the TV did not answer in time", detail={"uri": uri})


# --------------------------------------------------------------------------- wake-on-LAN
def magic_packet(mac: str) -> bytes:
    """The 102-byte packet that wakes a TV from standby."""
    cleaned = "".join(ch for ch in str(mac or "") if ch in "0123456789abcdefABCDEF")
    if len(cleaned) != 12:
        raise ValueError("a MAC address has twelve hex digits")
    raw = bytes.fromhex(cleaned)
    return b"\xff" * 6 + raw * 16


def send_wake(mac: str, *, host: str = "", broadcast: str = "255.255.255.255",
              ports: Iterable[int] = (9, 7)) -> dict[str, Any]:
    """Send the wake packet to the broadcast address and, when known, to the TV.

    A TV in standby keeps its network card listening for exactly this packet, so a
    broadcast is enough; sending it to the address as well costs nothing and covers
    a router that drops directed broadcasts.
    """
    packet = magic_packet(mac)
    sent: list[str] = []
    errors: list[str] = []
    targets = [broadcast] + ([host] if host else [])
    for target in targets:
        for port in ports:
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                    sock.sendto(packet, (target, int(port)))
                sent.append(f"{target}:{port}")
            except OSError as exc:
                errors.append(f"{target}:{port} {exc.__class__.__name__}")
    return {"sent": sent, "errors": errors, "mac": mac}


# --------------------------------------------------------------------------- discovery
SSDP_ADDRESS = ("239.255.255.250", 1900)
SSDP_TARGETS = (
    "urn:lge-com:service:webos-second-screen:1",
    "urn:schemas-upnp-org:device:MediaRenderer:1",
)


def discover(timeout: float = 3.0, *, targets: Iterable[str] = SSDP_TARGETS,
             attempts: int = 3) -> list[dict[str, str]]:
    """Find webOS TVs on the local network with an SSDP search.

    No configuration file, no typing an IP: the panel and the chat both call this,
    and the address it finds is the one that gets paired.

    One M-SEARCH is not enough: a set answers when it feels like it, and the same
    network gave a hit on one call and nothing on the next. So the search is repeated
    (``attempts`` times, a fresh socket each round) and everything found is collected,
    which turns "not found" into a fact rather than a coin flip. An empty list after
    all rounds means the TV really did not answer.
    """
    found: dict[str, dict[str, str]] = {}
    rounds = max(1, int(attempts))
    window = max(0.6, float(timeout) / rounds)
    for _round in range(rounds):
        if found:
            break
        deadline = time.monotonic() + window
        for target in targets:
            request = (
                "M-SEARCH * HTTP/1.1\r\n"
                f"HOST: {SSDP_ADDRESS[0]}:{SSDP_ADDRESS[1]}\r\n"
                'MAN: "ssdp:discover"\r\n'
                "MX: 2\r\n"
                f"ST: {target}\r\n\r\n"
            )
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    sock.settimeout(0.6)
                    sock.sendto(request.encode(), SSDP_ADDRESS)
                    while time.monotonic() < deadline:
                        try:
                            data, address = sock.recvfrom(4096)
                        except socket.timeout:
                            break
                        except OSError:
                            break
                        text = data.decode("utf-8", "replace")
                        location = _header(text, "LOCATION")
                        host = _host_from_location(location) or address[0]
                        if not host or host in found:
                            continue
                        found[host] = {
                            "host": host,
                            "name": _header(text, "SERVER") or _header(text, "WAKEUP") or "LG webOS TV",
                            "location": location,
                            "target": target,
                        }
            except OSError:
                continue
    return list(found.values())


def _header(text: str, name: str) -> str:
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        if key.strip().upper() == name.upper():
            return value.strip()
    return ""


def _host_from_location(location: str) -> str:
    if not location:
        return ""
    try:
        from urllib.parse import urlparse

        return urlparse(location).hostname or ""
    except ValueError:
        return ""
