"""The phone as named capabilities, in the result shape the rest of JARVIS reads.

One service owns the ADB client, the remembered wireless address, and the words he
uses for an app. Everything above it - chat, the panel routes, the reply writer -
sees ``status`` / ``action`` / ``reason`` / ``message`` / ``detail`` and nothing else.

Three rules the code holds to:

* **Nothing is claimed that was not run.** A capability returns ``ok`` only after
  the phone answered; a failure names which of the four walls it hit (no adb, no
  phone, unauthorized, offline) because each one needs a different thing from him.
* **An app name is resolved against the phone.** The installed package list is what
  decides; a small table of common names is only a hint, and a name that matches
  nothing is a refusal with the close matches, never a guess at a package.
* **The pairing code is one live step.** It is typed into the panel or said in chat
  while the phone shows it, and the call has its own short timeout, because the
  code expires in seconds.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from jarvis.android import actions as phone_actions
from jarvis.android import adb, app_index, browse
from jarvis.core.config import settings

# Common apps, as a hint only: every package here is checked against what the phone
# actually reports before it is launched, and a phone without it says so.
COMMON_PACKAGES: dict[str, tuple[str, ...]] = {
    "whatsapp": ("com.whatsapp", "com.whatsapp.w4b"),
    "واتساب": ("com.whatsapp", "com.whatsapp.w4b"),
    "واتس": ("com.whatsapp", "com.whatsapp.w4b"),
    "youtube": ("com.google.android.youtube",),
    "يوتيوب": ("com.google.android.youtube",),
    "instagram": ("com.instagram.android",),
    "انستجرام": ("com.instagram.android",),
    "انستقرام": ("com.instagram.android",),
    "facebook": ("com.facebook.katana",),
    "فيسبوك": ("com.facebook.katana",),
    "messenger": ("com.facebook.orca",),
    "telegram": ("org.telegram.messenger",),
    "تليجرام": ("org.telegram.messenger",),
    "chrome": ("com.android.chrome",),
    "كروم": ("com.android.chrome",),
    "gmail": ("com.google.android.gm",),
    "جيميل": ("com.google.android.gm",),
    "maps": ("com.google.android.apps.maps",),
    "خرايط": ("com.google.android.apps.maps",),
    "camera": ("com.google.android.GoogleCamera", "com.android.camera2", "com.android.camera"),
    "كاميرا": ("com.google.android.GoogleCamera", "com.android.camera2", "com.android.camera"),
    "settings": ("com.android.settings",),
    "الاعدادات": ("com.android.settings",),
    "الإعدادات": ("com.android.settings",),
    "phone": ("com.google.android.dialer", "com.android.dialer"),
    "تليفون": ("com.google.android.dialer", "com.android.dialer"),
    "messages": ("com.google.android.apps.messaging",),
    "رسايل": ("com.google.android.apps.messaging",),
    "spotify": ("com.spotify.music",),
    "tiktok": ("com.zhiliaoapp.musically", "com.ss.android.ugc.trill"),
    "تيك توك": ("com.zhiliaoapp.musically",),
    "netflix": ("com.netflix.mediaclient",),
    "نتفليكس": ("com.netflix.mediaclient",),
    "x": ("com.twitter.android",),
    "twitter": ("com.twitter.android",),
    "تويتر": ("com.twitter.android",),
    "drive": ("com.google.android.apps.docs",),
    "درايف": ("com.google.android.apps.docs",),
    "photos": ("com.google.android.apps.photos",),
    "الصور": ("com.google.android.apps.photos",),
    "clock": ("com.google.android.deskclock",),
    "الساعه": ("com.google.android.deskclock",),
    "calendar": ("com.google.android.calendar",),
    "التقويم": ("com.google.android.calendar",),
    "calculator": ("com.google.android.calculator",),
    "الاله الحاسبه": ("com.google.android.calculator",),
    "play store": ("com.android.vending",),
    "بلاي ستور": ("com.android.vending",),
    "files": ("com.google.android.documentsui",),
    "الملفات": ("com.google.android.documentsui",),
    "vlc": ("org.videolan.vlc",),
    "shahid": ("com.os.kgroup.shahid",),
    "شاهد": ("com.os.kgroup.shahid",),
    "anghami": ("com.anghami",),
    "انغامي": ("com.anghami",),
    "truecaller": ("com.truecaller",),
}

MEDIA_KEYS = {
    "play": "play",
    "pause": "pause",
    "resume": "play",
    "next": "next",
    "previous": "previous",
    "prev": "previous",
    "stop": "stop",
    "playpause": "playpause",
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



# The phone app JARVIS keeps awake and out of Doze. It is the companion app that
# holds the wireless debugging connection, so it is the one that must not be killed
# while the screen is off. Overridable without touching the code.
PHONE_APP_PACKAGE = os.environ.get("JARVIS_PHONE_PACKAGE", "com.omniadb.host").strip() or "com.omniadb.host"
MAX_SCREEN_TIMEOUT_MS = 30 * 60 * 1000


class _Shell:
    """The fields app_index and browse read off an adb answer."""

    __slots__ = ("ok", "stdout", "stderr", "reason", "detail")

    def __init__(self, ok: bool, stdout: str = "", stderr: str = "",
                 reason: str = "", detail: str = "") -> None:
        self.ok = ok
        self.stdout = stdout
        self.stderr = stderr
        self.reason = reason
        self.detail = detail


class _PhoneShell:
    """``AdbClient`` in the ``.shell(serial, *args)`` shape the two new modules speak.

    They were written against their own client, so this is the only place that
    translates: one named serial, an exception turned into a result, and binary
    output for a screenshot.
    """

    def __init__(self, client: adb.AdbClient) -> None:
        self.client = client

    def shell(self, serial: str, *args: str, timeout: float | None = None) -> _Shell:
        if serial:
            self.client.serial = serial
        try:
            return _Shell(True, self.client._shell(list(args), timeout=timeout), "")
        except adb.AdbError as exc:
            return _Shell(False, "", exc.message, reason=exc.reason, detail=exc.message)

    def exec_out(self, serial: str, *args: str, timeout: float | None = None):
        if serial:
            self.client.serial = serial
        prefix = ["-s", serial] if serial else []
        try:
            code, data, err = self.client.run(
                [*prefix, "exec-out", *args], timeout=timeout or 30.0, binary=True
            )
        except adb.AdbError as exc:
            return b"", _Shell(False, "", exc.message, reason=exc.reason, detail=exc.message)
        if code != 0 or not isinstance(data, (bytes, bytearray)):
            text = str(err or "screencap failed")
            return b"", _Shell(False, "", text, reason="screencap_failed", detail=text)
        return bytes(data), _Shell(True)


class PhoneStore:
    """The wireless address he paired once, so the next run connects itself."""

    def __init__(self, path: Path | None = None):
        self.path = Path(path or (settings.data_dir / "phone.json"))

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
        except OSError:  # pragma: no cover
            pass
        return merged


class PhoneService:
    """Every phone capability, one method each.

    ``client_factory`` builds the ADB client; a test passes one whose runner is a
    fake, so no adb process is ever started.
    """

    def __init__(
        self,
        store: PhoneStore | None = None,
        *,
        audit: Any = None,
        client_factory: Callable[[], adb.AdbClient] | None = None,
    ):
        self.store = store or PhoneStore()
        self.audit = audit
        self._factory = client_factory or self._default_client
        self.recorder = phone_actions.Recorder()

    def _record(self, event: str, detail: dict[str, Any]) -> None:
        if self.audit is not None:
            try:
                self.audit.record(event, detail)
            except Exception:  # pragma: no cover
                pass

    @staticmethod
    def _default_client() -> adb.AdbClient:
        return adb.AdbClient()

    def client(self) -> adb.AdbClient:
        """A client pointed at the remembered address, reconnecting it if needed."""
        client = self._factory()
        saved = self.store.load()
        address = str(saved.get("address") or "")
        if address and not client.serial:
            client.serial = address
        return client

    # -- the chat tools ---------------------------------------------------
    def run_tool(self, tool: str, argument: str = "", text: str = "") -> dict[str, Any]:
        """One chat tool by name, on this service. The shape every other service has."""
        return run_tool(self, tool, argument, text)

    # -- status -----------------------------------------------------------
    def status(self) -> dict[str, Any]:
        client = self._factory()
        state = client.state()
        saved = self.store.load()
        if state.get("state") == "no_device" and saved.get("host"):
            # The address is remembered but this adb server has no connection: try
            # the same ports a fresh connect would, and report what happened.
            candidates = self.connect_ports(str(saved.get("host") or ""), client,
                                            str(saved.get("connect_port") or ""))
            attempt = client.connect_verified(str(saved.get("host") or ""), candidates)
            state = client.state()
            state["reconnected"] = bool(attempt.get("connected"))
            if attempt.get("connected"):
                self.store.save({"address": attempt.get("address", ""),
                                 "connect_port": int(attempt.get("port") or 0),
                                 "needs_connect_port": False})
            else:
                state["needs_connect_port"] = True
                state["tried_ports"] = [item.get("port") for item in attempt.get("tried") or []]
        detail = {
            **state,
            "paired_address": saved.get("address", ""),
            "device_name": saved.get("model", ""),
        }
        if state.get("state") == "connected":
            return _result("ok", "android.status", detail=detail)
        return _result("failed", "android.status", reason=str(state.get("state") or "no_device"),
                       detail=detail)

    # -- pairing ----------------------------------------------------------
    def connect_ports(self, host: str, client: adb.AdbClient, wanted: str = "") -> list[int]:
        """The ports to try, in the order most likely to work.

        His explicit number first, then what the phone advertises over mDNS (the
        "IP address & Port" value), then the legacy 5555. The pairing port is never
        one of them: it is a different listener, and connecting to it cannot work.
        """
        ports: list[int] = []
        if str(wanted or "").strip().isdigit():
            ports.append(int(str(wanted).strip()))
        try:
            for port in client.mdns_connect_ports(host):
                if port not in ports:
                    ports.append(port)
        except adb.AdbError:
            pass
        if 5555 not in ports:
            ports.append(5555)
        return ports

    def pair(self, host: str, port: str | int, code: str, connect_port: str = "") -> dict[str, Any]:
        client = self._factory()
        try:
            paired = client.pair(host, int(str(port).strip() or 0), code)
        except adb.AdbMissing as exc:
            return _result("failed", "android.pair", reason="no_binary", message=str(exc))
        except adb.CommandFailed as exc:
            reason = str((exc.detail or {}).get("reason") or "pair_failed")
            self._record("phone_pair_failed", {"reason": reason})
            return _result(
                "failed", "android.pair", reason=reason,
                message=exc.message,
                detail={"host": host, "port": str(port)},
            )
        except adb.AdbError as exc:
            return _result("failed", "android.pair", reason=exc.reason, message=str(exc)[:200])

        # Pairing creates the trust. The connection is a separate step on a different
        # port, and it is only believed when the device list shows it.
        candidates = self.connect_ports(host, client, connect_port)
        attempt = client.connect_verified(host, candidates)
        address = str(attempt.get("address") or "")
        model = str((attempt.get("device") or {}).get("model") or "")
        self.store.save({
            "host": host,
            "address": address,
            "connect_port": int(attempt.get("port") or 0),
            "model": model,
            "paired_at": _now(),
            "needs_connect_port": not attempt.get("connected"),
        })
        self._record("phone_paired", {"host": host, "connected": bool(attempt.get("connected")),
                                      "ports_tried": len(candidates)})
        if not attempt.get("connected"):
            return _result(
                "failed", "android.pair", reason="pair_ok_no_connect",
                detail={"host": host, "tried": attempt.get("tried") or [],
                        "mdns_ports": client.mdns_connect_ports(host)},
            )
        return _result("ok", "android.pair", detail={
            "address": address,
            "connected": True,
            "connect_port": int(attempt.get("port") or 0),
            "model": model,
            "pair_output": paired.get("output", ""),
        })

    def connect(self, port: str = "", host: str = "") -> dict[str, Any]:
        """Connect to the phone over wireless, with the port it is listening on.

        Called with the port he read off the phone, or with nothing to let the app
        try what the phone advertises. Either way the device list decides.
        """
        saved = self.store.load()
        target = " ".join(str(host or "").split()) or str(saved.get("host") or "")
        if not target:
            return _result("failed", "android.connect", reason="not_paired",
                           detail={"paired": False})
        client = self._factory()
        candidates = self.connect_ports(target, client, port or str(saved.get("connect_port") or ""))
        attempt = client.connect_verified(target, candidates)
        if not attempt.get("connected"):
            return _result(
                "failed", "android.connect", reason="pair_ok_no_connect",
                detail={"host": target, "tried": attempt.get("tried") or [],
                        "mdns_ports": client.mdns_connect_ports(target)},
            )
        model = str((attempt.get("device") or {}).get("model") or "")
        self.store.save({"host": target, "address": attempt.get("address", ""),
                         "connect_port": int(attempt.get("port") or 0), "model": model,
                         "needs_connect_port": False})
        self._record("phone_connected", {"port": int(attempt.get("port") or 0)})
        return _result("ok", "android.connect", detail={
            "address": attempt.get("address", ""),
            "connect_port": int(attempt.get("port") or 0),
            "model": model,
            "device": attempt.get("device") or {},
        })

    def forget(self) -> dict[str, Any]:
        try:
            self.store.path.unlink()
        except OSError:
            pass
        return _result("ok", "android.pair", detail={"forgotten": True})

    # -- apps -------------------------------------------------------------
    def open_app(self, name: str) -> dict[str, Any]:
        """Open an app by the name he says, through the catalog built from his phone."""
        wanted = str(name or "").strip()
        if not wanted:
            return _result("refused", "android.app", reason="invalid_argument",
                           message="أفتح أنهي تطبيق؟")
        client = self._ready()
        if isinstance(client, dict):
            return client
        try:
            packages = client.installed_packages()
        except adb.AdbError as exc:
            return self._error("android.app", exc)

        resolution = app_index.resolve(wanted, packages)
        if resolution.status != "ok":
            installed: list[str] = []
            try:
                installed = client.third_party_packages()
            except adb.AdbError:
                installed = []
            sentence = app_index.describe(resolution, installed)
            return _result(
                "failed", "android.app", reason=resolution.status,
                message=sentence,
                detail={
                    **resolution.public(),
                    "close": [app_index.label_for(item) for item in installed[:6]],
                    "installed": len(installed),
                    "sentence": sentence,
                },
            )

        launched = app_index.launch(_PhoneShell(client), client.serial, resolution.package)
        if not launched.ok:
            return _result(
                "failed", "android.app", reason="not_launchable",
                message=f"{resolution.label} ({resolution.package}) متسطب بس مش عارف أفتحه: {launched.detail}".strip(),
                detail={"package": resolution.package, "how": launched.method},
            )
        self._record("phone_app", {"package": resolution.package, "how": launched.method,
                                   "named": resolution.how})
        return _result("ok", "android.app", detail={
            "package": resolution.package,
            "name": resolution.label,
            "how": launched.method,
            "component": launched.component,
            "named": resolution.how,
        })

    @staticmethod
    def _package_for(name: str, packages: list[str]) -> str | None:
        """The catalog the open path uses, so «اقفل واتساب» resolves the same way."""
        resolution = app_index.resolve(name, packages)
        return resolution.package if resolution.status == "ok" else None

    @staticmethod
    def _resolve_package(wanted: str, packages: list[str]) -> str | None:
        """The one package to launch, from the phone's own list."""
        if wanted in packages:
            return wanted
        if "." in wanted and any(item == wanted for item in packages):
            return wanted
        for candidate in COMMON_PACKAGES.get(wanted, ()):
            if candidate in packages:
                return candidate
        compact = wanted.replace(" ", "")
        for item in packages:
            if item.lower() == compact or item.lower().endswith("." + compact):
                return item
        matches = [item for item in packages if compact and compact in item.lower().replace(".", "")]
        if len(matches) == 1:
            return matches[0]
        if matches:
            # The shortest match is the app itself rather than a companion package.
            return sorted(matches, key=len)[0]
        return None

    # -- input ------------------------------------------------------------
    def input(self, argument: str, text: str = "") -> dict[str, Any]:
        """One input gesture, named in the argument: tap, swipe, type, or a key."""
        raw = " ".join(str(argument or "").split())
        if not raw and text:
            raw = "type " + text
        if not raw:
            return _result("refused", "android.input", reason="invalid_argument",
                           message="Say what to do: tap, swipe, type, back, home, lock, play...")
        parts = raw.split(" ", 1)
        verb = parts[0].lower()
        rest = parts[1].strip() if len(parts) > 1 else ""

        client = self._ready()
        if isinstance(client, dict):
            return client

        if verb in {"tap", "click", "دوس", "اضغط"}:
            point = _numbers(rest)
            if len(point) < 2:
                return _result("refused", "android.input", reason="invalid_argument",
                               message="A tap needs x and y.", detail={"argument": raw})
            try:
                client.tap(point[0], point[1])
            except adb.AdbError as exc:
                return self._error("android.input", exc)
            self._record("phone_tap", {"x": point[0], "y": point[1]})
            return _result("ok", "android.input", detail={"gesture": "tap", "x": point[0], "y": point[1]})

        if verb in {"swipe", "اسحب"}:
            point = _numbers(rest)
            if len(point) < 4:
                return _result("refused", "android.input", reason="invalid_argument",
                               message="A swipe needs x1, y1, x2, y2.", detail={"argument": raw})
            duration = point[4] if len(point) > 4 else 300
            try:
                client.swipe(point[0], point[1], point[2], point[3], duration)
            except adb.AdbError as exc:
                return self._error("android.input", exc)
            self._record("phone_swipe", {"points": point[:4]})
            return _result("ok", "android.input", detail={
                "gesture": "swipe", "points": point[:4], "duration_ms": duration})

        if verb in {"type", "اكتب", "text"}:
            words = rest or text
            if not words:
                return _result("refused", "android.input", reason="invalid_argument",
                               message="What should I type?")
            try:
                client.type_text(words)
            except adb.AdbError as exc:
                return self._error("android.input", exc)
            self._record("phone_type", {"chars": len(words)})
            return _result("ok", "android.input", detail={"gesture": "type", "chars": len(words)})

        if verb in {"key", "زرار", "press"}:
            name = adb.normalise_key(rest)
            if not name:
                return _result("refused", "android.input", reason="unknown_key",
                               message=f"\"{rest}\" is not a key I know.",
                               detail={"keys": sorted(adb.KEY_EVENTS)})
            try:
                client.key(name)
            except adb.AdbError as exc:
                return self._error("android.input", exc)
            return _result("ok", "android.input", detail={"gesture": "key", "key": name})

        if verb in {"media", "ميديا"}:
            wanted = MEDIA_KEYS.get(_fold(rest), "")
            if not wanted:
                return _result("refused", "android.input", reason="unknown_key",
                               message="play, pause, next, previous or stop.")
            try:
                client.key(wanted)
            except adb.AdbError as exc:
                return self._error("android.input", exc)
            return _result("ok", "android.input", detail={"gesture": "media", "key": wanted})

        # A bare key name: "back", "home", "lock", "شغل".
        name = adb.normalise_key(raw)
        if name:
            try:
                client.key(name)
            except adb.AdbError as exc:
                return self._error("android.input", exc)
            return _result("ok", "android.input", detail={"gesture": "key", "key": name})

        return _result("refused", "android.input", reason="invalid_argument",
                       message=f"I do not know the gesture \"{verb}\".",
                       detail={"argument": raw})

    # -- screenshot -------------------------------------------------------
    def screenshot(self) -> dict[str, Any]:
        client = self._ready()
        if isinstance(client, dict):
            return client
        directory = Path(settings.data_dir) / "screenshots"
        try:
            path = client.screenshot(directory)
        except adb.AdbError as exc:
            return self._error("android.screenshot", exc)
        self._record("phone_screenshot", {"bytes": path.stat().st_size if path.exists() else 0})
        return _result("ok", "android.screenshot", detail={
            "path": str(path), "name": path.name,
            "bytes": path.stat().st_size if path.exists() else 0,
        })

    # -- apps -------------------------------------------------------------
    def app_manage(self, argument: str, text: str = "") -> dict[str, Any]:
        """Open, force-stop, install, uninstall or count the apps.

        Installing and uninstalling change the phone, so this tool is confirm tier
        in the boundary and the method is only reached after his yes.
        """
        raw = " ".join(str(argument or "").split())
        if not raw:
            return _result("refused", "android.app_manage", reason="invalid_argument",
                           message="open, stop, install, uninstall or list")
        verb, _, rest = raw.partition(" ")
        verb = verb.lower()
        client = self._ready()
        if isinstance(client, dict):
            return client
        try:
            if verb in {"list", "apps", "التطبيقات"}:
                return _result("ok", "android.app_manage",
                               detail=phone_actions.list_third_party(client))
            if verb in {"open", "افتح", "شغل"}:
                return self.open_app(rest or text)
            if verb in {"stop", "اقفل", "force-stop", "forcestop"}:
                package = self._package_for(rest, client.installed_packages())
                if not package:
                    return _result("failed", "android.app_manage", reason="not_found",
                                   message=f"No app called {rest} on the phone.")
                answer = phone_actions.force_stop(client, package)
                self._record("phone_force_stop", {"package": package})
                return _result("ok", "android.app_manage", detail={"action": "stop", **answer})
            if verb in {"install", "نصب", "سطب"}:
                answer = phone_actions.install_apk(client, rest or text)
                self._record("phone_install", {"name": answer.get("name", "")})
                return _result("ok", "android.app_manage", detail={"action": "install", **answer})
            if verb in {"uninstall", "امسح", "شيل"}:
                wanted = _fold(rest)
                installed = client.installed_packages()
                package = self._package_for(rest, installed) or (
                    wanted if wanted in installed else None
                )
                if not package:
                    return _result("failed", "android.app_manage", reason="not_found",
                                   message=f"No app called {rest} on the phone.")
                answer = phone_actions.uninstall(client, package)
                self._record("phone_uninstall", {"package": package})
                return _result("ok", "android.app_manage",
                               detail={"action": "uninstall", **answer})
        except phone_actions.Blocked as exc:
            return _result("failed", "android.app_manage", reason=exc.reason,
                           detail={"blocked_ar": exc.why_ar, "blocked_en": exc.why_en})
        except phone_actions.CapabilityFailed as exc:
            return _result("failed", "android.app_manage", reason=exc.reason,
                           message=exc.message, detail={"how": exc.how})
        except adb.AdbError as exc:
            return self._error("android.app_manage", exc)
        return _result("refused", "android.app_manage", reason="invalid_argument",
                       message=f"I do not know the app action {verb}.",
                       detail={"actions": ["open", "stop", "install", "uninstall", "list"]})

    # -- settings ---------------------------------------------------------
    def settings(self, argument: str) -> dict[str, Any]:
        """Brightness, volume, ringer, the radios, and opening a settings screen."""
        raw = " ".join(str(argument or "").split())
        if not raw:
            return _result("refused", "android.settings", reason="invalid_argument",
                           message="brightness 120, volume music 8, ringer vibrate, wifi on, open wifi")
        parts = raw.split()
        verb = parts[0].lower()
        rest = parts[1:]
        client = self._ready()
        if isinstance(client, dict):
            return client
        try:
            if verb in {"brightness", "السطوع", "نور"}:
                answer = phone_actions.set_brightness(client, " ".join(rest))
            elif verb in {"volume", "الصوت", "صوت"}:
                stream = rest[0] if rest else "music"
                level = rest[1] if len(rest) > 1 else ""
                if len(rest) == 1 and rest[0].isdigit():
                    stream, level = "music", rest[0]
                answer = phone_actions.set_volume(client, stream, level)
            elif verb in {"ringer", "رنين", "نمط"}:
                answer = phone_actions.set_ringer(client, " ".join(rest))
            elif verb in {"wifi", "bluetooth", "bt", "airplane", "الواي", "البلوتوث", "الطيران"}:
                answer = phone_actions.toggle_radio(client, verb, " ".join(rest) or "on")
            elif verb in {"open", "افتح", "شاشه", "شاشة"}:
                answer = phone_actions.open_settings_screen(client, " ".join(rest))
            else:
                return _result("refused", "android.settings", reason="invalid_argument",
                               message=f"I do not know the setting {verb}.",
                               detail={"settings": ["brightness", "volume", "ringer", "wifi",
                                                    "bluetooth", "airplane", "open"]})
        except phone_actions.Blocked as exc:
            return _result("failed", "android.settings", reason=exc.reason,
                           detail={"blocked_ar": exc.why_ar, "blocked_en": exc.why_en})
        except phone_actions.CapabilityFailed as exc:
            return _result("failed", "android.settings", reason=exc.reason,
                           message=exc.message, detail={"how": exc.how})
        except adb.AdbError as exc:
            return self._error("android.settings", exc)
        self._record("phone_setting", {"what": verb})
        return _result("ok", "android.settings", detail={"action": verb, **answer})

    # -- browser, dial, whatsapp ------------------------------------------
    def browser(self, target: str) -> dict[str, Any]:
        """Open a link, or run a search, in the phone's browser - and show it.

        A search is a URL: nothing is typed into a search box, so Arabic and RTL
        cannot break it, and the reply can name the address that was opened.
        """
        client = self._ready()
        if isinstance(client, dict):
            return client
        text = " ".join(str(target or "").split())
        if not text:
            return _result("refused", "android.browser", reason="invalid_argument",
                           message="أدور على إيه؟")
        directory = Path(settings.data_dir) / "screenshots"
        try:
            if browse.is_openable(text):
                opened = browse.open_url(_PhoneShell(client), client.serial, text)
                report = browse.SearchReport(query=text, kind="web", url=text, opened=opened)
            else:
                report = browse.search_and_show(
                    _PhoneShell(client), client.serial, text, kind="web", folder=directory
                )
        except adb.AdbError as exc:
            return self._error("android.browser", exc)
        if not report.opened.ok:
            return _result("failed", "android.browser", reason="open_failed",
                           message=browse.describe(report), detail=report.public())
        self._record("phone_browser", {"chars": len(text), "url": report.url})
        shot = report.shot
        return _result("ok", "android.browser", detail={
            "query": "" if text.startswith("http") else text,
            "url": report.url,
            "handler": report.opened.handler,
            "screenshot": shot.path if shot and shot.ok else "",
            "width": shot.width if shot else 0,
            "height": shot.height if shot else 0,
            "sentence": browse.describe(report),
        })

    # -- battery, screen and Doze -----------------------------------------
    def stay_awake(self, argument: str = "") -> dict[str, Any]:
        """Keep the phone awake and reachable: stayon, Doze whitelist, screen timeout.

        He asked to change the battery settings and was answered with the battery
        level, because the only phone tool that existed could read. This one writes.
        """
        client = self._ready()
        if isinstance(client, dict):
            return client
        mode = " ".join(str(argument or "").split()).lower()
        off = mode in {"off", "false", "اقفل", "اوقف"}
        steps: list[dict[str, Any]] = []

        commands: list[tuple[str, list[str]]] = [
            ("stayon", ["svc", "power", "stayon", "false" if off else "true"]),
        ]
        if not off:
            commands.append(
                ("doze", ["dumpsys", "deviceidle", "whitelist", f"+{PHONE_APP_PACKAGE}"])
            )
            commands.append(
                ("screen_timeout",
                 ["settings", "put", "system", "screen_off_timeout", str(MAX_SCREEN_TIMEOUT_MS)])
            )
        for name, args in commands:
            try:
                client._shell(args, timeout=15.0)
                steps.append({"step": name, "ok": True})
            except adb.AdbError as exc:
                steps.append({"step": name, "ok": False, "reason": exc.reason,
                              "detail": exc.message[:160]})

        minutes: int | None = None
        try:
            text = client._shell(["settings", "get", "system", "screen_off_timeout"], timeout=10.0)
            digits = "".join(ch for ch in text if ch.isdigit())
            if digits:
                minutes = round(int(digits) / 60000)
        except adb.AdbError:
            minutes = None

        ok = all(step["ok"] for step in steps)
        self._record("phone_stay_awake", {"ok": ok, "off": off})
        return _result("ok" if ok else "failed", "android.stay_awake", detail={
            "steps": steps,
            "off": off,
            "package": "" if off else PHONE_APP_PACKAGE,
            "screen_timeout_minutes": minutes,
        })

    def doze_whitelist(self, argument: str = "") -> dict[str, Any]:
        """Take one app out of Doze, so it keeps working with the screen off."""
        client = self._ready()
        if isinstance(client, dict):
            return client
        words = " ".join(str(argument or "").split())
        remove = words.lower() in {"off", "remove", "شيل", "الغي"}
        package = words if words and not remove else PHONE_APP_PACKAGE
        if not re.match(r"^[A-Za-z][A-Za-z0-9_.]*$", package or ""):
            return _result("refused", "android.doze_whitelist", reason="invalid_argument",
                           message="اسم الباكدج مش صح.")
        sign = "-" if remove else "+"
        try:
            client._shell(["dumpsys", "deviceidle", "whitelist", f"{sign}{package}"], timeout=15.0)
        except adb.AdbError as exc:
            return self._error("android.doze_whitelist", exc)
        self._record("phone_doze", {"package": package, "remove": remove})
        return _result("ok", "android.doze_whitelist", detail={
            "package": package, "whitelisted": not remove})

    def screen_timeout(self, argument: str = "") -> dict[str, Any]:
        """The screen-off timeout, in minutes, clamped to what Android will take."""
        client = self._ready()
        if isinstance(client, dict):
            return client
        numbers = [int(item) for item in re.findall(r"\d+", str(argument or ""))]
        if not numbers:
            return _result("refused", "android.screen_timeout", reason="invalid_argument",
                           message="كام دقيقة؟")
        minutes = max(1, min(30, numbers[0]))
        try:
            client._shell(
                ["settings", "put", "system", "screen_off_timeout", str(minutes * 60000)],
                timeout=15.0,
            )
        except adb.AdbError as exc:
            return self._error("android.screen_timeout", exc)
        self._record("phone_screen_timeout", {"minutes": minutes})
        return _result("ok", "android.screen_timeout", detail={"minutes": minutes})

    # -- search and links --------------------------------------------------
    def search(self, argument: str = "") -> dict[str, Any]:
        """Search on the phone by opening the URL, then show the page."""
        client = self._ready()
        if isinstance(client, dict):
            return client
        raw = " ".join(str(argument or "").split())
        kind = "web"
        lowered = raw.lower()
        for candidate in browse.SEARCH_KINDS:
            if lowered.startswith(candidate + " "):
                kind = candidate
                raw = raw[len(candidate):].strip()
                break
        if not raw:
            return _result("refused", "android.search", reason="invalid_argument",
                           message="أدور على إيه؟")
        directory = Path(settings.data_dir) / "screenshots"
        try:
            report = browse.search_and_show(
                _PhoneShell(client), client.serial, raw, kind=kind, folder=directory
            )
        except adb.AdbError as exc:
            return self._error("android.search", exc)
        if not report.opened.ok:
            return _result("failed", "android.search", reason="open_failed",
                           message=browse.describe(report), detail=report.public())
        shot = report.shot
        self._record("phone_search", {"kind": kind, "url": report.url})
        return _result("ok", "android.search", detail={
            "query": raw,
            "kind": kind,
            "url": report.url,
            "handler": report.opened.handler,
            "screenshot": shot.path if shot and shot.ok else "",
            "width": shot.width if shot else 0,
            "height": shot.height if shot else 0,
            "sentence": browse.describe(report),
        })

    def open_url(self, argument: str = "") -> dict[str, Any]:
        """Open one link on the phone and say which app took it."""
        client = self._ready()
        if isinstance(client, dict):
            return client
        url = " ".join(str(argument or "").split())
        if not browse.is_openable(url):
            return _result("refused", "android.open_url", reason="invalid_argument",
                           message="الرابط لازم يبدأ بـhttp أو https.")
        try:
            opened = browse.open_url(_PhoneShell(client), client.serial, url)
        except adb.AdbError as exc:
            return self._error("android.open_url", exc)
        if not opened.ok:
            return _result("failed", "android.open_url", reason="open_failed",
                           message=opened.detail or "الرابط مااتفتحش.",
                           detail=opened.public())
        self._record("phone_open_url", {"url": url})
        return _result("ok", "android.open_url", detail={
            "url": url, "handler": opened.handler})

    def dial(self, number: str) -> dict[str, Any]:
        client = self._ready()
        if isinstance(client, dict):
            return client
        try:
            answer = phone_actions.dial(client, number)
        except phone_actions.CapabilityFailed as exc:
            return _result("failed", "android.dial", reason=exc.reason, message=exc.message)
        except adb.AdbError as exc:
            return self._error("android.dial", exc)
        self._record("phone_dial", {"digits": len(answer.get("number", ""))})
        return _result("ok", "android.dial", detail=answer)

    def whatsapp(self, target: str, text: str = "") -> dict[str, Any]:
        client = self._ready()
        if isinstance(client, dict):
            return client
        try:
            answer = phone_actions.whatsapp_chat(client, target, text)
        except phone_actions.CapabilityFailed as exc:
            return _result("failed", "android.whatsapp", reason=exc.reason, message=exc.message)
        except adb.AdbError as exc:
            return self._error("android.whatsapp", exc)
        self._record("phone_whatsapp_open", {"chars": len(str(text or ""))})
        return _result("ok", "android.whatsapp", detail=answer)

    # -- files, recording, clipboard --------------------------------------
    def files(self, argument: str) -> dict[str, Any]:
        raw = " ".join(str(argument or "").split())
        parts = raw.split(" ", 1)
        verb = parts[0].lower() if parts else ""
        rest = parts[1].strip() if len(parts) > 1 else ""
        client = self._ready()
        if isinstance(client, dict):
            return client
        try:
            if verb in {"push", "ابعت"}:
                source, _, remote = rest.partition(" ")
                answer = phone_actions.push_file(client, source, remote.strip())
                action = "push"
            elif verb in {"pull", "نزل"}:
                answer = phone_actions.pull_file(client, rest)
                action = "pull"
            elif verb in {"list", "ls", "الملفات"}:
                answer = phone_actions.list_files(client, rest or "/sdcard/Download")
                action = "list"
            else:
                return _result("refused", "android.files", reason="invalid_argument",
                               message="push <file>, pull <phone path>, list [folder]",
                               detail={"actions": ["push", "pull", "list"]})
        except phone_actions.CapabilityFailed as exc:
            return _result("failed", "android.files", reason=exc.reason, message=exc.message)
        except adb.AdbError as exc:
            return self._error("android.files", exc)
        self._record("phone_files", {"action": action})
        return _result("ok", "android.files", detail={"action": action, **answer})

    def record(self, argument: str) -> dict[str, Any]:
        raw = _fold(argument) or "start"
        client = self._ready()
        if isinstance(client, dict):
            return client
        try:
            if raw.startswith("stop") or raw.startswith("وقف"):
                answer = self.recorder.stop(client)
                self._record("phone_record_stop", {"name": answer.get("name", "")})
                return _result("ok", "android.record", detail={"action": "stop", **answer})
            seconds = 0
            for part in raw.split():
                if part.isdigit():
                    seconds = int(part)
            answer = self.recorder.start(client, seconds or 180)
            self._record("phone_record_start", {"seconds": answer.get("seconds", 0)})
            return _result("ok", "android.record", detail={"action": "start", **answer})
        except phone_actions.CapabilityFailed as exc:
            return _result("failed", "android.record", reason=exc.reason, message=exc.message)
        except adb.AdbError as exc:
            return self._error("android.record", exc)

    def clipboard(self, argument: str, text: str = "") -> dict[str, Any]:
        raw = " ".join(str(argument or "").split())
        verb, _, rest = raw.partition(" ")
        verb = verb.lower() or "read"
        client = self._ready()
        if isinstance(client, dict):
            return client
        try:
            if verb in {"read", "اقرا"}:
                answer = phone_actions.clipboard_read(client)
            else:
                answer = phone_actions.clipboard_write(client, rest or text)
                answer["action"] = "write"
        except phone_actions.Blocked as exc:
            return _result("failed", "android.clipboard", reason=exc.reason,
                           detail={"blocked_ar": exc.why_ar, "blocked_en": exc.why_en})
        except phone_actions.CapabilityFailed as exc:
            return _result("failed", "android.clipboard", reason=exc.reason, message=exc.message)
        except adb.AdbError as exc:
            return self._error("android.clipboard", exc)
        return _result("ok", "android.clipboard", detail=answer)

    # -- readings ---------------------------------------------------------
    def read(self, what: str) -> dict[str, Any]:
        wanted = _fold(what) or "battery"
        client = self._ready()
        if isinstance(client, dict):
            return client
        if wanted in {"battery", "البطاريه", "البطارية", "الشحن", "charge"}:
            try:
                battery = client.battery()
            except adb.AdbError as exc:
                return self._error("android.read", exc)
            return _result("ok", "android.read", detail={"reading": "battery", **battery})
        if wanted in {"notifications", "الاشعارات", "الإشعارات", "اشعارات"}:
            try:
                items = client.notifications()
            except adb.AdbError as exc:
                return self._error("android.read", exc)
            return _result("ok", "android.read", detail={
                "reading": "notifications", "notifications": items, "count": len(items)})
        if wanted in {"storage", "المساحه", "المساحة", "disk"}:
            try:
                answer = phone_actions.storage(client)
            except phone_actions.CapabilityFailed as exc:
                return _result("failed", "android.read", reason=exc.reason, message=exc.message)
            except adb.AdbError as exc:
                return self._error("android.read", exc)
            return _result("ok", "android.read", detail={"reading": "storage", **answer})
        if wanted in {"battery_detail", "battery full", "البطاريه بالتفصيل"}:
            try:
                answer = phone_actions.battery_detail(client)
            except adb.AdbError as exc:
                return self._error("android.read", exc)
            return _result("ok", "android.read", detail={"reading": "battery", **answer})
        if wanted in {"screen", "الشاشه", "الشاشة", "size", "resolution"}:
            try:
                size = client.screen_size()
            except adb.AdbError as exc:
                return self._error("android.read", exc)
            return _result("ok", "android.read", detail={
                "reading": "screen", "width": size[0], "height": size[1]})
        return _result("refused", "android.read", reason="unknown_reading",
                       message="battery, notifications or screen.",
                       detail={"readings": ["battery", "notifications", "screen"]})

    # -- plumbing ---------------------------------------------------------
    def _ready(self) -> adb.AdbClient | dict[str, Any]:
        """A client with one ready phone, or the result to return instead."""
        client = self._factory()
        try:
            client.pick()
        except adb.AdbMissing as exc:
            return _result("failed", "android.status", reason="no_binary", message=str(exc))
        except adb.Unauthorized as exc:
            return _result("failed", "android.status", reason="unauthorized", message=str(exc))
        except adb.NoDevice as exc:
            return _result("failed", "android.status", reason="no_device", message=str(exc))
        except adb.Offline as exc:
            return _result("failed", "android.status", reason="offline", message=str(exc))
        except adb.AdbError as exc:
            return _result("failed", "android.status", reason=exc.reason, message=str(exc)[:200])
        return client

    def _error(self, action: str, exc: adb.AdbError) -> dict[str, Any]:
        if isinstance(exc, adb.AdbMissing):
            return _result("failed", action, reason="no_binary", message=str(exc))
        if isinstance(exc, adb.Unauthorized):
            return _result("failed", action, reason="unauthorized", message=str(exc))
        if isinstance(exc, adb.NoDevice):
            return _result("failed", action, reason="no_device", message=str(exc))
        if isinstance(exc, adb.Offline):
            return _result("failed", action, reason="offline", message=str(exc))
        return _result("failed", action, reason=exc.reason, message=str(exc)[:200],
                       detail=exc.detail)


def _numbers(text: str) -> list[int]:
    return [int(value) for value in re.findall(r"-?\d+", str(text or ""))]


PHONE_TOOLS: tuple[str, ...] = (
    "android_status", "android_pair", "android_connect", "android_app",
    "android_input", "android_screenshot", "android_read",
    "android_app_manage", "android_settings", "android_browser", "android_dial",
    "android_whatsapp", "android_files", "android_record", "android_clipboard",
    "android_stay_awake", "android_doze_whitelist", "android_screen_timeout",
    "android_search", "android_open_url",
)


def phone_tool_names() -> tuple[str, ...]:
    return PHONE_TOOLS


def run_tool(service: "PhoneService", tool: str, argument: str = "", text: str = "") -> dict[str, Any]:
    """One chat tool, run against the service. The only place a name meets a method."""
    value = " ".join(str(argument or "").split())
    words = str(text or "")
    if tool == "android_status":
        return service.status()
    if tool == "android_pair":
        if value.lower() in {"forget", "امسح", "الغي"}:
            return service.forget()
        parts = value.split()
        if len(parts) >= 3 and parts[0].count(".") == 3:
            return service.pair(parts[0], parts[1], parts[2],
                                parts[3] if len(parts) > 3 else "")
        if len(parts) == 1 and parts[0].isdigit():
            # Just a port: he read the connect port off the phone after pairing.
            return service.connect(parts[0])
        # No address and code yet: this is the one step that has to happen on the
        # phone's own screen, so the reply sends him to the panel with the steps.
        return _result(
            "refused",
            "android.pair",
            reason="needs_code",
            message="",
            detail={"needs": ["host", "port", "code"]},
        )
    if tool == "android_app":
        return service.open_app(value or words)
    if tool == "android_input":
        return service.input(value, words)
    if tool == "android_connect":
        parts = value.split()
        if len(parts) >= 2 and parts[0].count(".") == 3:
            return service.connect(parts[1], parts[0])
        return service.connect(parts[0] if parts else "")
    if tool == "android_screenshot":
        return service.screenshot()
    if tool == "android_read":
        return service.read(value)
    if tool == "android_app_manage":
        return service.app_manage(value, words)
    if tool == "android_settings":
        return service.settings(value)
    if tool == "android_browser":
        return service.browser(value or words)
    if tool == "android_dial":
        return service.dial(value or words)
    if tool == "android_whatsapp":
        return service.whatsapp(value, words)
    if tool == "android_files":
        return service.files(value)
    if tool == "android_record":
        return service.record(value)
    if tool == "android_clipboard":
        return service.clipboard(value, words)
    if tool == "android_stay_awake":
        return service.stay_awake(value)
    if tool == "android_doze_whitelist":
        return service.doze_whitelist(value)
    if tool == "android_screen_timeout":
        return service.screen_timeout(value)
    if tool == "android_search":
        return service.search(value or words)
    if tool == "android_open_url":
        return service.open_url(value or words)
    return _result("refused", tool, reason="unknown_tool", message="That phone tool does not exist.")
