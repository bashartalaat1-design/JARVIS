"""The television as a set of named capabilities, in the shape every tool returns.

One service object owns three things: where the TV is (``data/tv.json``, written the
first time he pairs and never edited by hand), the client key the TV handed back,
and the one protocol client in :mod:`jarvis.tv.webos`. Everything above this layer -
chat, the panel routes, the reply writer - sees only the result shape the rest of
JARVIS uses: ``status`` / ``action`` / ``reason`` / ``message`` / ``detail``.

Two behaviours here are deliberate and tested:

* **Pairing is one attempt.** The TV puts a prompt on screen for about thirty
  seconds. :meth:`TvService.pair` sends one register and waits once; a prompt that
  was not accepted comes back as ``pair_timeout`` with the seconds it waited, and
  the reply tells him to accept on the TV now and ask again. Nothing loops.
* **Power on is wake-on-LAN.** A TV in standby does not answer on port 3000 at all,
  so ``turn on`` cannot be a socket command: the service sends the magic packet to
  the MAC it read from the TV when it paired, then reports what it sent.
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from jarvis.core.config import settings
from jarvis.tv import library, webos

# The four apps he asked about by name, so "افتح يوتيوب على التلفزيون" never depends
# on how the TV spells its own app list. Every other name is matched against the
# list the TV actually reports, and an unknown name is a refusal with the close
# matches - never a guess at an app id.
KNOWN_APPS: dict[str, str] = {
    "youtube": "youtube.leanback.v4",
    "يوتيوب": "youtube.leanback.v4",
    "netflix": "netflix",
    "نتفليكس": "netflix",
    "browser": "com.webos.app.browser",
    "المتصفح": "com.webos.app.browser",
    "متصفح": "com.webos.app.browser",
    "prime": "amazon",
    "prime video": "amazon",
    "amazon": "amazon",
    "شاهد": "com.os.kgroup.shahid",
    "shahid": "com.os.kgroup.shahid",
    "spotify": "spotify-beejay",
    "music": "com.webos.app.music",
    "الموسيقى": "com.webos.app.music",
    "photos": "com.webos.app.photovideo",
    "الصور": "com.webos.app.photovideo",
    "settings": "com.webos.app.settings",
    "الاعدادات": "com.webos.app.settings",
    "الإعدادات": "com.webos.app.settings",
}

# His set's wired MAC, read from the television's own IP Control screen
# (model [LG] webOS TV UT80006LB, wired A1:59:2A:3E:43:00). It is only the fallback for
# wake-on-LAN: whatever the set reports when it is paired is used first, because that
# is read from the television itself.
KNOWN_WIRED_MAC = "A1:59:2A:3E:43:00"

SEARCH_ENGINES = {
    "google": "https://www.google.com/search?q={query}",
    "youtube": "https://www.youtube.com/results?search_query={query}",
}


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _result(status: str, action: str, *, reason: str = "", message: str = "",
            detail: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "status": status,
        "action": action,
        "reason": reason,
        "message": message,
        "detail": dict(detail or {}),
    }


def _fold(text: str) -> str:
    return " ".join(str(text or "").strip().lower().split())


class TvStore:
    """Where the paired TV is remembered: one small JSON file in the data folder.

    He never edits this. It is written by the pair step and read by every command,
    so the address and the key are one fact in one place.
    """

    def __init__(self, path: Path | None = None):
        self.path = Path(path or (settings.data_dir / "tv.json"))

    def load(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return raw if isinstance(raw, dict) else {}

    def save(self, data: dict[str, Any]) -> dict[str, Any]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        merged = {**self.load(), **data}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:  # pragma: no cover - Windows ignores this on some filesystems
            pass
        return merged

    def clear(self) -> None:
        try:
            self.path.unlink()
        except OSError:
            pass


class TvService:
    """Every television capability, one method each, one result shape.

    ``client_factory`` builds the protocol client from the stored settings; a test
    passes one that returns a fake-transport :class:`jarvis.tv.webos.WebOSTV`.
    """

    PAIR_WAIT_SECONDS = webos.PAIR_WAIT_SECONDS

    def __init__(
        self,
        store: TvStore | None = None,
        *,
        audit: Any = None,
        client_factory: Callable[[dict[str, Any]], webos.WebOSTV] | None = None,
        discover: Callable[[float], list[dict[str, str]]] | None = None,
        spawn: Callable[[Callable[[], None]], Any] | None = None,
        probe: Callable[[str], dict[str, Any]] | None = None,
        handshake: Callable[[str], list[dict[str, Any]]] | None = None,
    ):
        self.store = store or TvStore()
        self.audit = audit
        self._factory = client_factory or self._default_client
        self._discover = discover or webos.discover
        self._probe = probe or webos.probe_port
        # The upgrade probe: what each control port actually answers. Only the real
        # probe is used unless a test hands over its own, so a fake probe never opens
        # a socket to a made-up address.
        if handshake is not None:
            self._handshake = handshake
        elif probe is None:
            self._handshake = library.probe_handshake
        else:
            self._handshake = lambda _host: []
        self._lock = threading.Lock()
        # A pairing attempt runs on its own thread so the chat reply is the sentence
        # that tells him to press Allow, not thirty seconds of silence followed by
        # one. ``spawn`` is injectable so a test can run the attempt inline.
        self._spawn = spawn or (lambda work: threading.Thread(target=work, daemon=True).start())
        self._attempt: dict[str, Any] = {"state": "idle"}

    # -- the chat tools ---------------------------------------------------
    def run_tool(self, tool: str, argument: str = "", text: str = "") -> dict[str, Any]:
        """One chat tool by name, on this service. The shape every other service has."""
        return run_tool(self, tool, argument, text)

    # -- plumbing ---------------------------------------------------------
    def _record(self, event: str, detail: dict[str, Any]) -> None:
        if self.audit is not None:
            try:
                self.audit.record(event, detail)
            except Exception:  # pragma: no cover - an audit row never fails a command
                pass

    @staticmethod
    def _default_client(saved: dict[str, Any]) -> webos.WebOSTV:
        # The socket, the upgrade request and the register frame come from the
        # pywebostv library bundled in vendor/python; everything above it is ours.
        return library.client(
            str(saved.get("host") or ""),
            str(saved.get("client_key") or ""),
            port=int(saved.get("port") or webos.DEFAULT_PORT),
            register_mode=str(saved.get("register_mode") or ""),
        )

    def _client(self) -> webos.WebOSTV:
        saved = self.store.load()
        if not saved.get("host"):
            raise webos.TVUnpaired("no TV is paired yet", detail={"reason": "not_paired"})
        return self._factory(saved)

    def saved(self) -> dict[str, Any]:
        return self.store.load()

    def is_paired(self) -> bool:
        saved = self.store.load()
        return bool(saved.get("host") and saved.get("client_key"))

    # -- discovery and pairing -------------------------------------------
    def find(self, timeout: float = 3.0) -> dict[str, Any]:
        """Look for a TV on the network, so he never types an address."""
        try:
            found = self._discover(timeout)
        except OSError as exc:
            return _result("failed", "tv.status", reason="discovery_failed", message=str(exc)[:200])
        saved = self.store.load()
        return _result(
            "ok" if found else "failed",
            "tv.status",
            reason="" if found else "not_found",
            detail={"found": found, "count": len(found), "paired_host": saved.get("host", "")},
        )

    def pair(self, host: str = "", *, wait_seconds: float | None = None) -> dict[str, Any]:
        """One pairing attempt, and the truth about how it ended.

        ``host`` empty means "find it first": discovery runs, and the first TV it
        sees is the one that gets the prompt. If nothing answers, that is the
        answer - a TV that is off cannot show a prompt.
        """
        wait = self.PAIR_WAIT_SECONDS if wait_seconds is None else float(wait_seconds)
        address, discovered, source = self._address_for(host)
        if not address:
            return _result(
                "failed",
                "tv.pair",
                reason="not_found",
                message="No TV answered on the network. Switch the TV on and try again.",
                detail={"found": discovered, "address_source": source},
            )

        client = self._factory({"host": address, "client_key": "", "port": webos.DEFAULT_PORT})
        probe = self._probe(address)
        with self._lock:
            self._record("tv_pair_started", {"host": address, "wait_seconds": int(wait),
                                             "probe": probe.get("state", "")})
            try:
                registration = client.pair(wait_seconds=wait)
            except webos.TVUnpaired as exc:
                # The TV knows the address but not a key: it still needs the prompt.
                return _result("failed", "tv.pair", reason=exc.reason, message=str(exc))
            except webos.TVPairTimeout as exc:
                trace = getattr(client, "trace", None)
                summary = trace.summary() if trace is not None else {}
                # Silence and an unanswered prompt are two different facts, and only
                # one of them can be said: no frame back at all means the set took the
                # connection and said nothing, which is what he has to be told.
                # Silence is only claimed when the socket was actually recorded: a
                # client with no trace gives no evidence either way.
                silent = trace is not None and not summary.get("received_frames")
                self._record("tv_pair_timeout", {"host": address, "wait_seconds": int(wait),
                                                 "silent": silent,
                                                 "frames": summary.get("received_frames", 0)})
                return _result(
                    "failed",
                    "tv.pair",
                    reason="pair_silent" if silent else "pair_timeout",
                    message=str(exc)[:200],
                    detail={"host": address, "waited_seconds": int(wait),
                            "summary": summary,
                            "trace": list(getattr(trace, "events", []) if trace else [])},
                )
            except webos.TVPairDeclined as exc:
                trace = getattr(client, "trace", None)
                self._record("tv_pair_declined", {"host": address})
                return _result(
                    "failed", "tv.pair", reason="pair_declined",
                    message="The TV was refused on the screen (or the prompt was dismissed).",
                    detail={"host": address,
                            "summary": trace.summary() if trace else {},
                            "trace": list(trace.events if trace else [])},
                )
            except webos.TVOffline as exc:
                # Refused, silent, aborted by a filter on this laptop, or reset by the
                # set: four different things, so the reason is the one the socket gave.
                return _result(
                    "failed", "tv.pair", reason=exc.reason or "offline",
                    message=str(exc)[:200],
                    detail={"host": address, "probe": probe, "register_sent": False,
                            **exc.detail},
                )
            except webos.TVUnavailable as exc:
                return _result("failed", "tv.pair", reason="no_websocket_client", message=str(exc))
            except webos.TVError as exc:
                return _result("failed", "tv.pair", reason=exc.reason, message=str(exc)[:200])

            mac = ""
            try:
                mac = client.network_mac()
            except webos.TVError:
                # The key is what matters; the MAC only makes "turn on" possible, and
                # it can be read again on the next successful connection.
                mac = ""
            saved = self.store.save(
                {
                    "host": address,
                    # The port that actually carried the register: 3001 (wss) on his
                    # set, 3000 on an older one.
                    "port": int(getattr(client, "mode", ("wss", webos.DEFAULT_PORT))[1]),
                    "client_key": registration.client_key,
                    "mac": mac,
                    "name": registration.device_name or "LG webOS TV",
                    # Which manifest the set accepted, so the next connection does not
                    # have to rediscover it.
                    "register_mode": str((registration.detail or {}).get("register_mode")
                                         or ""),
                    "paired_at": _now(),
                }
            )
            self._record(
                "tv_paired",
                {"host": address, "name": saved.get("name", ""), "mac_known": bool(mac)},
            )
            return _result(
                "ok",
                "tv.pair",
                detail={
                    "host": address,
                    "name": saved.get("name", ""),
                    "mac": mac,
                    "client_key_saved": True,
                },
            )

    def _address_for(self, host: str) -> tuple[str, list[dict[str, str]], str]:
        """Which television to talk to, and where that address came from.

        Three sources, in order: the address he gave, the search, and the one this
        installation paired with before. The last one matters because SSDP is not
        reliable - the same network answered on one call and not the next - and a set
        that answered a minute ago is a far better candidate than "not found".
        """
        given = _fold(host)
        if given:
            return given, [], "given"
        try:
            found = self._discover(4.0)
        except OSError:
            found = []
        for item in found:
            address = str(item.get("host") or "")
            if address:
                return address, found, "search"
        remembered = str(self.store.load().get("host") or "")
        if remembered:
            return remembered, found, "remembered"
        return "", found, "none"

    # -- one attempt, started from chat and reported when it ends ---------
    def start_pairing(self, host: str = "", *, wait_seconds: float | None = None) -> dict[str, Any]:
        """Open the socket and send the register, then wait in the background.

        The order matters and is the whole point of this method: the reply that
        follows is built from what happened here. If the address cannot be reached,
        or the register cannot be written, nothing is on the TV and the result says
        so, with what the network search saw. Only after the register really left on
        a live socket does the attempt become ``waiting``, which is the only state
        the reply is allowed to describe as "the prompt is on your screen".
        """
        wait = self.PAIR_WAIT_SECONDS if wait_seconds is None else float(wait_seconds)
        with self._lock:
            if self._attempt.get("state") == "waiting":
                return dict(self._attempt)

        address, found, source = self._address_for(host)
        if not address:
            return _result(
                "failed", "tv.pair", reason="not_found",
                message="No TV answered the search on this network.",
                detail={"found": found, "probe": {"state": "no_address"},
                        "address_source": source},
            )

        client = self._factory({"host": address, "client_key": "", "port": webos.DEFAULT_PORT})
        session = webos.PairingSession(client, connect_timeout=6.0)
        try:
            session.open()
        except webos.TVOffline as exc:
            probe = self._probe(address)
            self._record("tv_pair_unreachable", {"host": address, "probe": probe.get("state", "")})
            with self._lock:
                self._attempt = {"state": "offline", "host": address, "started_at": _now(),
                                 "result": {}}
            return _result(
                "failed", "tv.pair", reason=exc.reason or "offline",
                message=str(exc)[:200],
                detail={"host": address, "probe": probe, "found": found,
                        "register_sent": False, **exc.detail},
            )
        except webos.TVUnavailable as exc:
            session.close()
            return _result("failed", "tv.pair", reason="no_websocket_client", message=str(exc))
        except webos.TVError as exc:
            session.close()
            return _result("failed", "tv.pair", reason=exc.reason, message=str(exc)[:200])

        with self._lock:
            self._attempt = {
                "state": "waiting",
                "host": address,
                "started_at": _now(),
                "register_sent": True,
                "result": {},
            }
            attempt = dict(self._attempt)

        def work() -> None:
            try:
                registration = session.wait(wait_seconds=wait)
            except webos.TVPairTimeout as exc:
                summary = client.trace.summary() if hasattr(client, "trace") else {}
                silent = hasattr(client, "trace") and not summary.get("received_frames")
                events = list(client.trace.events) if hasattr(client, "trace") else []
                outcome = {"state": "pair_silent" if silent else "pair_timeout",
                           "reason": "pair_silent" if silent else "pair_timeout",
                           "message": str(exc)[:200], "waited_seconds": int(wait),
                           "summary": summary, "trace": events}
            except webos.TVPairDeclined as exc:
                summary = client.trace.summary() if hasattr(client, "trace") else {}
                events = list(client.trace.events) if hasattr(client, "trace") else []
                outcome = {"state": "pair_declined", "reason": "pair_declined",
                           "message": str(exc)[:200],
                           "summary": summary, "trace": events}
            except webos.TVError as exc:
                outcome = {"state": exc.reason or "failed", "reason": exc.reason,
                           "message": str(exc)[:200]}
            else:
                mac = ""
                try:
                    mac = client.network_mac()
                except webos.TVError:
                    mac = ""
                self.store.save({
                    "host": address,
                    "port": int(getattr(client, "mode", ("wss", webos.DEFAULT_PORT))[1]),
                    "client_key": registration.client_key,
                    "mac": mac,
                    "name": registration.device_name or "LG webOS TV",
                    "register_mode": str((registration.detail or {}).get("register_mode")
                                         or ""),
                    "paired_at": _now(),
                })
                self._record("tv_paired", {"host": address, "mac_known": bool(mac)})
                outcome = {"state": "paired", "reason": "", "name": registration.device_name,
                           "mac_known": bool(mac)}
            finally:
                session.close()
            with self._lock:
                self._attempt = {
                    **outcome,
                    "host": address,
                    "started_at": attempt.get("started_at", ""),
                    "finished_at": _now(),
                    "register_sent": True,
                }

        self._spawn(work)
        return attempt

    def pair_and_report(self, host: str = "", *, wait_seconds: float | None = None,
                        patience: float = 34.0) -> dict[str, Any]:
        """One attempt, waited out, for the chat.

        The panel cannot hold a request open for thirty seconds, but a chat reply is a
        single message and it is the only place the outcome can be said. So chat starts
        the attempt the same way and then waits for it, and the reply carries how it
        ended and what crossed the socket - which is the part that was missing when he
        pasted the same sentence four times.
        """
        wait = self.PAIR_WAIT_SECONDS if wait_seconds is None else float(wait_seconds)
        started = self.start_pairing(host, wait_seconds=wait)
        if "status" in started:
            return started
        deadline = time.monotonic() + min(float(patience), wait + 4.0)
        while time.monotonic() < deadline:
            state = self.pairing_state()
            if str(state.get("state") or "") not in {"waiting", "idle"}:
                return self._attempt_result(state)
            time.sleep(0.2)
        state = self.pairing_state()
        return _result(
            "failed", "tv.pair", reason="pair_waiting",
            message="still waiting for the TV",
            detail={**state, "still_waiting": True},
        )

    @staticmethod
    def _attempt_result(state: dict[str, Any]) -> dict[str, Any]:
        """The finished attempt in the shape every tool result has."""
        reason = str(state.get("reason") or "")
        status = "ok" if str(state.get("state") or "") == "paired" else "failed"
        return _result(status, "tv.pair", reason=reason,
                       message=str(state.get("message") or ""), detail=dict(state))

    def pairing_state(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._attempt)

    def forget(self) -> dict[str, Any]:
        self.store.clear()
        self._record("tv_forgotten", {})
        return _result("ok", "tv.pair", detail={"forgotten": True})

    # -- the diagnostic ---------------------------------------------------
    def check(self) -> dict[str, Any]:
        """What the search saw, whether the TV answers on its port, and its state.

        This is the sentence to run with him when pairing does not work: it reports
        each step it actually took, in the order it took them, and never claims a
        prompt exists. Read-only apart from one TCP connect per address.
        """
        try:
            found = self._discover(3.0)
        except OSError as exc:
            return _result("failed", "tv.check", reason="discovery_failed",
                           message=str(exc)[:200], detail={"found": []})
        saved = self.store.load()
        saved_host = str(saved.get("host") or "")
        addresses = [item.get("host", "") for item in found if item.get("host")]
        if saved_host and saved_host not in addresses:
            addresses.append(saved_host)
        probes = [self._probe(address) for address in addresses[:4]]
        reachable = [item for item in probes if item.get("state") == "open"]
        # What each control port answers to a WebSocket upgrade: the readable form of
        # "something is there" that names what answered instead of guessing.
        handshake: list[dict[str, Any]] = []
        for address in [item.get("host", "") for item in reachable][:2]:
            try:
                handshake.extend(self._handshake(address))
            except Exception as exc:  # a diagnostic never fails the command
                handshake.append({"host": address, "port": 0, "state": "probe_failed",
                                  "error": exc.__class__.__name__})
        readings: dict[str, Any] = {}
        if reachable and saved.get("client_key"):
            try:
                readings = self._client().status()
            except webos.TVError as exc:
                readings = {"error": exc.reason, "message": str(exc)[:120]}
        attempt = self.pairing_state()
        return _result(
            "ok",
            "tv.check",
            detail={
                "found": found,
                "pairing_state": attempt.get("state", "idle"),
                "library": library.versions(),
                "trace": attempt.get("trace") or [],
                "summary": attempt.get("summary") or {},
                "count": len(found),
                "saved_host": saved_host,
                "paired": bool(saved_host and saved.get("client_key")),
                "probes": probes,
                "handshake": handshake,
                "reachable": [item.get("host") for item in reachable],
                "readings": readings,
            },
        )

    # -- readings ---------------------------------------------------------
    def status(self) -> dict[str, Any]:
        try:
            client = self._client()
        except webos.TVUnpaired:
            attempt = self.pairing_state()
            if attempt.get("state") == "waiting":
                return _result(
                    "ok", "tv.status",
                    detail={"paired": False, "pairing_state": "waiting",
                            "host": attempt.get("host", "")},
                )
            return _result(
                "refused", "tv.status", reason="not_paired",
                message="No TV is paired yet.", detail={"paired": False},
            )
        try:
            detail = client.status()
        except webos.TVUnpaired:
            return _result(
                "failed", "tv.status", reason="unpaired",
                message="The TV does not recognise the saved key any more; pair again.",
                detail={"paired": True},
            )
        except (webos.TVLocalAbort, webos.TVRemoteReset) as exc:
            return _result("failed", "tv.status", reason=exc.reason,
                           message=str(exc)[:200], detail={"paired": True, **exc.detail})
        except webos.TVOffline:
            return _result(
                "ok", "tv.status",
                detail={"power_state": "off", "paired": True, "host": client.host,
                        "volume": None, "channel": "", "app_id": "", "input_id": "",
                        "pairing_state": self.pairing_state().get("state", "idle")},
            )
        except webos.TVError as exc:
            return _result("failed", "tv.status", reason=exc.reason, message=str(exc)[:200])
        detail["paired"] = True
        detail["pairing_state"] = self.pairing_state().get("state", "idle")
        return _result("ok", "tv.status", detail=detail)

    # -- power ------------------------------------------------------------
    def power(self, action: str) -> dict[str, Any]:
        """``off`` is one ssap call; ``on`` is the wake packet the standby TV listens for."""
        wanted = _fold(action) or "toggle"
        if wanted in {"on", "شغل", "افتح", "wake"}:
            return self._power_on()
        if wanted in {"off", "اقفل", "اطفي", "اطفئ", "قفل", "sleep"}:
            return self._power_off()
        if wanted in {"toggle", "اقلب"}:
            status = self.status()
            state = str((status.get("detail") or {}).get("power_state") or "").lower()
            if state in {"active", ""} and status.get("status") == "ok" and state:
                return self._power_off()
            return self._power_on()
        return _result("refused", "tv.power", reason="unknown_action",
                       message="Say on or off.", detail={"action": action})

    def _power_off(self) -> dict[str, Any]:
        try:
            self._client().power_off()
        except webos.TVOffline:
            return _result("ok", "tv.power", detail={"power_state": "off", "already": True})
        except webos.TVUnpaired:
            return _result("failed", "tv.power", reason="unpaired",
                           message="The TV does not recognise the saved key; pair again.")
        except webos.TVError as exc:
            return _result("failed", "tv.power", reason=exc.reason, message=str(exc)[:200])
        self._record("tv_power_off", {})
        return _result("ok", "tv.power", detail={"power_state": "off"})

    def _power_on(self) -> dict[str, Any]:
        saved = self.store.load()
        mac = str(saved.get("mac") or "")
        source = "paired" if mac else ""
        if not mac:
            # The key exists but the MAC was never read. One request fixes that, and
            # only when the TV is actually awake to answer it.
            try:
                mac = self._client().network_mac()
            except webos.TVError:
                mac = ""
            if mac:
                source = "read_from_tv"
                self.store.save({"mac": mac})
        if not mac:
            # The set never answered a MAC read. Its wired MAC is known from its own
            # IP Control screen, and a wake packet does not need the set to be awake.
            mac = KNOWN_WIRED_MAC
            source = "known_wired"
        if not mac:
            return _result(
                "failed",
                "tv.power",
                reason="no_mac",
                message="The TV's MAC address is not known yet, so the wake packet cannot be sent.",
                detail={"host": saved.get("host", "")},
            )
        sent = webos.send_wake(mac, host=str(saved.get("host") or ""))
        self._record("tv_power_on", {"mac": mac, "sent": len(sent.get("sent") or [])})
        return _result("ok", "tv.power",
                       detail={"power_state": "waking", "wake": sent, "mac_source": source})

    # -- sound ------------------------------------------------------------
    def volume(self, value: str) -> dict[str, Any]:
        text = _fold(value)
        if not text:
            return self._reading_volume()
        if text in {"up", "علي", "على", "زود", "ارفع", "+"}:
            return self._volume_step("up")
        if text in {"down", "وطي", "قلل", "نزل", "-"}:
            return self._volume_step("down")
        if text in {"mute", "اكتم", "كتم", "اسكت"}:
            return self._set_mute(True)
        if text in {"unmute", "شيل الكتم", "الغاء الكتم"}:
            return self._set_mute(False)
        if text.isdigit():
            return self._set_volume(int(text))
        return _result("refused", "tv.volume", reason="unknown_value",
                       message="Say a number, up, down, mute or unmute.",
                       detail={"value": value})

    def _reading_volume(self) -> dict[str, Any]:
        try:
            answer = self._client().volume()
        except webos.TVError as exc:
            return self._error("tv.volume", exc)
        return _result("ok", "tv.volume", detail={
            "volume": answer.get("volume"), "muted": answer.get("muted")})

    def _set_volume(self, level: int) -> dict[str, Any]:
        level = max(0, min(100, int(level)))
        try:
            self._client().set_volume(level)
        except webos.TVError as exc:
            return self._error("tv.volume", exc)
        self._record("tv_volume", {"level": level})
        return _result("ok", "tv.volume", detail={"volume": max(0, min(100, level))})

    def _volume_step(self, direction: str) -> dict[str, Any]:
        try:
            self._client().volume_step(direction)
        except webos.TVError as exc:
            return self._error("tv.volume", exc)
        return _result("ok", "tv.volume", detail={"step": direction})

    def _set_mute(self, muted: bool) -> dict[str, Any]:
        try:
            self._client().set_mute(muted)
        except webos.TVError as exc:
            return self._error("tv.volume", exc)
        return _result("ok", "tv.volume", detail={"muted": muted})

    # -- channels ---------------------------------------------------------
    def channel(self, value: str) -> dict[str, Any]:
        text = " ".join(str(value or "").split())
        folded = text.lower()
        if not text:
            return self._current_channel()
        if folded in {"up", "بعدها", "اللي بعدها", "زود", "طلوع"}:
            return self._channel_step("up")
        if folded in {"down", "قبلها", "اللي قبلها", "وطي", "نزول"}:
            return self._channel_step("down")
        if text.isdigit():
            return self._open_channel_number(text)
        return self._channel_by_name(text)

    def _current_channel(self) -> dict[str, Any]:
        try:
            answer = self._client().current_channel()
        except webos.TVError as exc:
            return self._error("tv.channel", exc)
        return _result("ok", "tv.channel", detail={
            "channel": str(answer.get("channelNumber") or ""),
            "channel_name": str(answer.get("channelName") or ""),
        })

    def _open_channel_number(self, number: str) -> dict[str, Any]:
        try:
            self._client().open_channel_number(number)
        except webos.TVError as exc:
            return self._error("tv.channel", exc)
        self._record("tv_channel", {"number": number})
        return _result("ok", "tv.channel", detail={"channel": number})

    def _channel_step(self, direction: str) -> dict[str, Any]:
        try:
            self._client().channel_step(direction)
        except webos.TVError as exc:
            return self._error("tv.channel", exc)
        return _result("ok", "tv.channel", detail={"step": direction})

    def _channel_by_name(self, name: str) -> dict[str, Any]:
        """A channel by its name, matched against the list the TV reports."""
        try:
            channels = self._client().channel_list()
        except webos.TVError as exc:
            return self._error("tv.channel", exc)
        wanted = _fold(name)
        best: dict[str, Any] | None = None
        close: list[str] = []
        for item in channels:
            title = _fold(str(item.get("channelName") or ""))
            if not title:
                continue
            if title == wanted:
                best = item
                break
            if wanted in title or title in wanted:
                best = best or item
            elif any(word and word in title for word in wanted.split()):
                close.append(str(item.get("channelName") or ""))
        if best is None:
            return _result(
                "failed", "tv.channel", reason="not_found",
                message=f"No channel called \"{name}\" in the TV's own list.",
                detail={"close": close[:6]},
            )
        number = str(best.get("channelNumber") or "")
        if not number:
            return _result("failed", "tv.channel", reason="no_number",
                           message="That channel has no number in the TV's list.")
        try:
            self._client().open_channel_number(number)
        except webos.TVError as exc:
            return self._error("tv.channel", exc)
        return _result("ok", "tv.channel", detail={
            "channel": number, "channel_name": str(best.get("channelName") or "")})

    # -- apps -------------------------------------------------------------
    def open_app(self, name: str) -> dict[str, Any]:
        """Open an app by the name he says, matched against the TV's own app list."""
        wanted = _fold(name)
        if not wanted:
            return _result("refused", "tv.app", reason="invalid_argument",
                           message="Which app?")
        try:
            apps = self._client().app_list()
        except webos.TVError as exc:
            return self._error("tv.app", exc)

        chosen: dict[str, Any] | None = None
        for item in apps:
            if _fold(str(item.get("title") or "")) == wanted:
                chosen = item
                break
        if chosen is None:
            for item in apps:
                title = _fold(str(item.get("title") or ""))
                if title and (wanted in title or title in wanted):
                    chosen = item
                    break
        if chosen is None:
            known = KNOWN_APPS.get(wanted, "")
            if known:
                for item in apps:
                    if str(item.get("id") or "") == known:
                        chosen = item
                        break
        if chosen is None:
            titles = [str(item.get("title") or "") for item in apps if item.get("title")]
            close = [title for title in titles if any(part in _fold(title) for part in wanted.split())][:6]
            if not close:
                # Nothing looked like it: name a few of the apps the TV does have, so
                # the next sentence he says can be one of them.
                close = titles[:6]
            return _result(
                "failed", "tv.app", reason="not_found",
                message=f"No app called \"{name}\" on the TV.",
                detail={"close": close, "count": len(titles)},
            )
        app_id = str(chosen.get("id") or "")
        if not app_id:
            return _result("failed", "tv.app", reason="no_id", message="That app has no id.")
        try:
            self._client().launch_app(app_id)
        except webos.TVError as exc:
            return self._error("tv.app", exc)
        self._record("tv_app", {"app_id": app_id})
        return _result("ok", "tv.app", detail={
            "app_id": app_id, "title": str(chosen.get("title") or name)})

    # -- inputs -----------------------------------------------------------
    def input(self, name: str) -> dict[str, Any]:
        wanted = _fold(name)
        if not wanted:
            return _result("refused", "tv.input", reason="invalid_argument",
                           message="Which input? HDMI1, HDMI2, TV...")
        try:
            devices = self._client().input_list()
        except webos.TVError as exc:
            return self._error("tv.input", exc)
        target: dict[str, Any] | None = None
        for item in devices:
            if _fold(str(item.get("id") or "")) == wanted or _fold(str(item.get("label") or "")) == wanted:
                target = item
                break
        if target is None:
            for item in devices:
                label = _fold(str(item.get("label") or ""))
                identifier = _fold(str(item.get("id") or ""))
                if wanted in label or wanted in identifier or label.replace(" ", "") == wanted.replace(" ", ""):
                    target = item
                    break
        if target is None:
            return _result(
                "failed", "tv.input", reason="not_found",
                message=f"No input called \"{name}\".",
                detail={"inputs": [str(item.get("label") or item.get("id") or "") for item in devices]},
            )
        input_id = str(target.get("id") or "")
        try:
            self._client().switch_input(input_id)
        except webos.TVError as exc:
            return self._error("tv.input", exc)
        self._record("tv_input", {"input_id": input_id})
        return _result("ok", "tv.input", detail={
            "input_id": input_id, "label": str(target.get("label") or name)})

    # -- keys -------------------------------------------------------------
    def key(self, name: str) -> dict[str, Any]:
        key_name = webos.normalise_key(name)
        if not key_name:
            return _result(
                "refused", "tv.key", reason="unknown_key",
                message=f"\"{name}\" is not a key I know on the remote.",
                detail={"keys": sorted(set(webos.KEYS))},
            )
        try:
            self._client().press_key(key_name)
        except webos.TVError as exc:
            return self._error("tv.key", exc)
        self._record("tv_key", {"key": key_name})
        return _result("ok", "tv.key", detail={"key": key_name})

    # -- browse -----------------------------------------------------------
    def browse(self, query: str, engine: str = "google") -> dict[str, Any]:
        """Open the TV's own browser on a Google or YouTube search for ``query``."""
        text = " ".join(str(query or "").split())
        if not text:
            return _result("refused", "tv.browse", reason="invalid_argument",
                           message="Search for what?")
        chosen = _fold(engine) or "google"
        if chosen in {"youtube", "يوتيوب"}:
            chosen = "youtube"
        else:
            chosen = "google"
        from urllib.parse import quote

        # %20 rather than "+": a TV browser is not a desktop browser, and a plus in
        # the query is one of the things that produced "did not receive a valid HTTP
        # response" on this model.
        url = SEARCH_ENGINES[chosen].format(query=quote(text, safe=""))
        try:
            answer = self._client().open_url(url)
        except webos.TVError as exc:
            result = self._error("tv.browse", exc)
            detail = dict(result.get("detail") or {})
            detail.update({"engine": chosen, "url": url, "query": text})
            result["detail"] = detail
            return result
        via = str(answer.get("via") or "")
        self._record("tv_browse", {"engine": chosen, "chars": len(text), "via": via})
        return _result("ok", "tv.browse", detail={
            "engine": chosen, "url": url, "query": text, "via": via})

    # -- errors -----------------------------------------------------------
    def _error(self, action: str, exc: webos.TVError) -> dict[str, Any]:
        if isinstance(exc, webos.TVOffline):
            return _result(
                "failed", action, reason="offline",
                message="The TV is not answering: it is off or off the network.",
            )
        if isinstance(exc, webos.TVUnpaired):
            return _result(
                "failed", action, reason="unpaired",
                message="The TV does not recognise the saved key; pair again.",
            )
        if isinstance(exc, webos.TVUnavailable):
            return _result("failed", action, reason="no_websocket_client", message=str(exc))
        return _result("failed", action, reason=exc.reason, message=str(exc)[:200])


TV_TOOLS: tuple[str, ...] = (
    "tv_status", "tv_power", "tv_volume", "tv_channel", "tv_app",
    "tv_input", "tv_key", "tv_browse", "tv_pair", "tv_check",
)


def tv_tool_names() -> Iterable[str]:
    return TV_TOOLS


def run_tool(service: "TvService", tool: str, argument: str = "", text: str = "") -> dict[str, Any]:
    """One chat tool, run against the service. The only place a name meets a method."""
    value = " ".join(str(argument or "").split())
    words = str(text or "")
    if tool == "tv_status":
        return service.status()
    if tool == "tv_power":
        return service.power(value)
    if tool == "tv_volume":
        return service.volume(value)
    if tool == "tv_channel":
        return service.channel(value)
    if tool == "tv_app":
        return service.open_app(value or words)
    if tool == "tv_input":
        return service.input(value)
    if tool == "tv_key":
        return service.key(value)
    if tool == "tv_browse":
        engine, query = split_browse(value or words)
        return service.browse(query, engine)
    if tool == "tv_check":
        return service.check()
    if tool == "tv_pair":
        if value.lower() in {"forget", "امسح", "الغي"}:
            return service.forget()
        # The chat waits for the attempt: the reply has to carry how it ended and what
        # crossed the socket, not a promise that a prompt is coming.
        return service.pair_and_report(
            "" if value.lower() in {"", "auto", "search", "دور"} else value)
    if tool == "__tv_pair_legacy":
        return _result(
            "ok",
            "tv.pair",
            detail={
                "waiting": started.get("state") == "waiting",
                "prompt_shown": bool(started.get("register_sent")),
                "register_sent": bool(started.get("register_sent")),
                "host": started.get("host", ""),
                "state": started.get("state", ""),
                "started": True,
            },
        )
    return _result("refused", tool, reason="unknown_tool", message="That TV tool does not exist.")


def split_browse(value: str) -> tuple[str, str]:
    """"youtube: cats" -> ("youtube", "cats"); "cats" -> ("google", "cats")."""
    text = " ".join(str(value or "").split())
    if ":" in text:
        head, _, tail = text.partition(":")
        engine = head.strip().lower()
        if engine in SEARCH_ENGINES or engine in {"يوتيوب", "youtube"}:
            return ("youtube" if engine in {"يوتيوب", "youtube"} else engine), tail.strip()
    return "google", text
