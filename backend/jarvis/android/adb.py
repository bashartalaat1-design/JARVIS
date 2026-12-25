"""ADB, as a small typed client: one method per thing he asks the phone to do.

The three cases that used to be one error message are separate here, because they
need different things from him:

* ``no_binary`` - there is no ``adb`` to run. JARVIS ships its own copy in
  ``vendor/platform-tools`` (``scripts/fetch-platform-tools.ps1`` puts it there), so
  this only happens before that step, and the message says so.
* ``no_device`` - ``adb`` is there and lists nothing: no cable, or wireless
  debugging off, or the phone is on another network.
* ``unauthorized`` - the phone is connected and is showing "Allow USB debugging?";
  nothing can run until he taps Allow on the phone.

Nothing here assumes a shell: every call is an argv list (``shell=False``), so a
phone name or a message he types cannot become a command on his laptop. Text bound
for the phone is escaped for the *phone's* shell by :func:`escape_input_text`, which
is the only place that escaping is written.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Sequence

from jarvis.android import adb_server

# Where the bundled copy lives, relative to the project root. The app carries its
# own adb so nothing depends on what is on his PATH or in a system folder.
BUNDLED_ADB = Path("vendor") / "platform-tools" / "adb.exe"
BUNDLED_ADB_POSIX = Path("vendor") / "platform-tools" / "adb"

# A phone command answers fast or not at all. A screenshot of a large screen is the
# slowest one and still comes back in a few seconds.
DEFAULT_TIMEOUT = 20.0
PAIR_TIMEOUT = 25.0

# JARVIS runs its own adb server, on its own port, so the copy he started from
# C:\platform-tools keeps port 5037 and neither client kills the other's server.
# Two servers of different versions on one port is what turns a connected phone into
# "failed to authenticate"; JARVIS_ADB_SERVER_PORT=5037 shares the port again.
DEFAULT_SERVER_PORT = adb_server.ISOLATED_PORT

# The key events he asks for by name. Everything the phone understands is a number,
# and the number is what gets sent; the name is his.
KEY_EVENTS: dict[str, int] = {
    "back": 4,
    "home": 3,
    "recents": 187,
    "overview": 187,
    "lock": 26,
    "sleep": 223,
    "wake": 224,
    "power": 26,
    "enter": 66,
    "menu": 82,
    "search": 84,
    "volumeup": 24,
    "volumedown": 25,
    "mute": 164,
    "play": 126,
    "pause": 127,
    "playpause": 85,
    "next": 87,
    "previous": 88,
    "stop": 86,
    "camera": 27,
    "notification": 83,
}

# The keys he says in Arabic, and the English names above they map to.
KEY_WORDS: dict[str, tuple[str, ...]] = {
    "back": ("رجوع", "ارجع", "back"),
    "home": ("الرئيسيه", "الرئيسية", "هوم", "home"),
    "recents": ("التطبيقات", "المفتوحه", "recents", "overview"),
    "lock": ("اقفل", "قفل", "lock", "sleep"),
    "wake": ("صحصح", "صحى", "wake"),
    "enter": ("انتر", "enter"),
    "volumeup": ("علي الصوت", "زود الصوت", "volume up"),
    "volumedown": ("وطي الصوت", "قلل الصوت", "volume down"),
    "mute": ("اكتم", "mute"),
    "play": ("شغل", "play"),
    "pause": ("وقف مؤقت", "pause"),
    "playpause": ("شغل او وقف", "play pause"),
    "next": ("التالي", "اللي بعده", "next"),
    "previous": ("السابق", "اللي قبله", "previous"),
    "stop": ("وقف", "stop"),
}


class AdbError(Exception):
    """A phone command that could not run, with a reason the reply writer reads."""

    reason = "adb_error"

    def __init__(self, message: str = "", *, detail: dict[str, Any] | None = None):
        super().__init__(message or self.reason)
        self.message = message or self.reason
        self.detail = dict(detail or {})


class AdbMissing(AdbError):
    reason = "no_binary"


class NoDevice(AdbError):
    reason = "no_device"


class Unauthorized(AdbError):
    reason = "unauthorized"


class Offline(AdbError):
    reason = "offline"


class ManyDevices(AdbError):
    reason = "multiple_devices"


class CommandFailed(AdbError):
    reason = "command_failed"


@dataclass(frozen=True)
class Device:
    """One phone as ``adb devices -l`` describes it."""

    serial: str
    state: str
    model: str = ""
    product: str = ""
    transport: str = ""

    @property
    def connected(self) -> bool:
        return self.state == "device"

    def as_dict(self) -> dict[str, str]:
        return {
            "serial": self.serial,
            "state": self.state,
            "model": self.model,
            "product": self.product,
            "transport": self.transport,
        }


def find_adb(explicit: str = "") -> str:
    """The adb to use: his choice, then the bundled copy, then PATH, then the SDK.

    The bundled copy comes before PATH on purpose - the app carries its own adb, so
    a different version installed on the laptop cannot change its behaviour.
    """
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env = os.environ.get("JARVIS_ADB", "").strip()
    if env:
        candidates.append(Path(env))
    root = Path(__file__).resolve().parents[3]
    candidates.append(root / BUNDLED_ADB)
    candidates.append(root / BUNDLED_ADB_POSIX)
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    on_path = shutil.which("adb")
    if on_path:
        return on_path
    local = os.environ.get("LOCALAPPDATA", "")
    if local:
        sdk = Path(local) / "Android" / "Sdk" / "platform-tools" / "adb.exe"
        if sdk.is_file():
            return str(sdk)
    return ""


def escape_input_text(text: str) -> str:
    """Escape words for ``input text`` on the phone.

    ``adb shell`` hands the rest of the line to the phone's own shell, so the spaces
    and the characters that mean something there have to be escaped before they get
    there: a space becomes ``%s`` (what ``input`` itself expects), and the shell
    metacharacters get a backslash.
    """
    out: list[str] = []
    for char in str(text or ""):
        if char == " ":
            out.append("%s")
        elif char in "()<>|;&*\\~\"'`$#":
            out.append("\\" + char)
        else:
            out.append(char)
    return "".join(out)


def parse_devices(output: str) -> list[Device]:
    """Parse ``adb devices -l``, including the states that are not "device"."""
    devices: list[Device] = []
    for line in str(output or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("List of devices") or stripped.startswith("*"):
            continue
        parts = stripped.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        if not re.match(r"^[\w.:\-]+$", serial):
            continue
        fields: dict[str, str] = {}
        for token in parts[2:]:
            if ":" in token:
                key, _, value = token.partition(":")
                fields[key] = value
        transport = "usb"
        if ":" in serial and "." in serial.split(":")[0]:
            transport = "wireless"
        devices.append(
            Device(
                serial=serial,
                state=state,
                model=fields.get("model", "").replace("_", " "),
                product=fields.get("product", ""),
                transport=transport,
            )
        )
    return devices


class AdbClient:
    """The phone, one method per capability. No capability is claimed without running."""

    def __init__(
        self,
        adb_path: str = "",
        *,
        runner: Any = None,
        timeout: float = DEFAULT_TIMEOUT,
        screenshot_dir: Path | None = None,
    ):
        self.adb_path = adb_path or find_adb()
        self._runner = runner or self._run_subprocess
        self.timeout = timeout
        self.screenshot_dir = Path(screenshot_dir) if screenshot_dir else None
        self.serial = ""

    # -- running adb ------------------------------------------------------
    def environment(self) -> dict[str, str]:
        """The isolated adb server, and nothing that would silently override it."""
        env = dict(os.environ)
        env.pop("ADB_SERVER_SOCKET", None)
        env["ANDROID_ADB_SERVER_PORT"] = (
            os.environ.get("JARVIS_ADB_SERVER_PORT", "").strip() or str(DEFAULT_SERVER_PORT)
        )
        return env

    def _run_subprocess(self, args: Sequence[str], timeout: float, binary: bool) -> tuple[int, bytes, str]:
        if not self.adb_path:
            raise AdbMissing(
                "no adb binary: the bundled copy is missing and none is on PATH",
            )
        try:
            completed = subprocess.run(
                [self.adb_path, *args],
                capture_output=True,
                timeout=timeout,
                shell=False,
                check=False,
                env=self.environment(),
            )
        except FileNotFoundError as exc:
            raise AdbMissing(f"adb was not found at {self.adb_path}") from exc
        except subprocess.TimeoutExpired as exc:
            raise CommandFailed(
                f"adb did not answer in {int(timeout)}s",
                detail={"args": list(args)[:6]},
            ) from exc
        stdout = completed.stdout if binary else completed.stdout.decode("utf-8", "replace")
        stderr = completed.stderr.decode("utf-8", "replace") if not binary else ""
        return completed.returncode, stdout, stderr

    def run(self, args: Sequence[str], *, timeout: float | None = None, binary: bool = False):
        return self._runner(list(args), float(timeout or self.timeout), binary)

    def _shell(self, args: Sequence[str], *, timeout: float | None = None) -> str:
        """One ``adb shell`` command, with the device picked explicitly."""
        prefix: list[str] = []
        if self.serial:
            prefix = ["-s", self.serial]
        code, out, err = self.run([*prefix, "shell", *args], timeout=timeout)
        text = out if isinstance(out, str) else out.decode("utf-8", "replace")
        if code != 0:
            raise CommandFailed(
                (err or text or f"adb exited {code}").strip()[:200],
                detail={"args": list(args)[:4], "exit": code},
            )
        return text

    # -- devices ----------------------------------------------------------
    def devices(self) -> list[Device]:
        code, out, err = self.run(["devices", "-l"], timeout=10.0)
        text = out if isinstance(out, str) else out.decode("utf-8", "replace")
        if code != 0 and not text.strip():
            raise CommandFailed((err or "adb devices failed").strip()[:200])
        return parse_devices(text)

    def pick(self) -> Device:
        """The one phone to talk to, or the reason there is not exactly one.

        One phone can reach adb twice - as 192.168.1.2:5555 and again as its mDNS
        name - and two rows are not two phones. The selection collapses those and
        prefers the address JARVIS saved, so "more than one device" stops being an
        error he has to work around.
        """
        found = self.devices()
        if not found and self.serial and ":" in self.serial:
            # JARVIS's own server starts empty: the connection his CMD made belongs
            # to the other server, so reconnect the address we remember, once.
            host, _, port = self.serial.partition(":")
            try:
                self.connect(host, int(port) if port.isdigit() else 5555)
            except AdbError:
                pass
            found = self.devices()
        if not found:
            raise NoDevice("adb is installed but lists no phone")

        selection = adb_server.select_device(
            [
                adb_server.Device(serial=item.serial, state=item.state, model=item.model)
                for item in found
            ],
            preferred=self.serial or None,
        )
        chosen = next((item for item in found if item.serial == selection.serial), None)
        if selection.status == "ok" and chosen is not None:
            self.serial = chosen.serial
            return chosen
        if selection.status == "unauthorized":
            serial = selection.serial or ""
            self.serial = serial or self.serial
            raise Unauthorized(
                adb_server.describe_reason("auth"),
                detail={"serial": serial},
            )
        if selection.status == "offline":
            serial = selection.serial or ""
            self.serial = serial or self.serial
            raise Offline(
                adb_server.describe_reason("offline"),
                detail={"serial": serial},
            )
        if selection.status == "multi_device":
            raise ManyDevices(
                adb_server.describe_selection(selection),
                detail={"candidates": [item.public() for item in selection.candidates]},
            )
        raise NoDevice(adb_server.describe_reason("no_device"))

    def state(self) -> dict[str, Any]:
        """The connection readout, never an exception: this is what he asks first."""
        if not self.adb_path:
            return {
                "state": "no_binary",
                "adb": "",
                "devices": [],
                "detail": {"bundled": str(BUNDLED_ADB)},
            }
        try:
            found = self.devices()
        except AdbError as exc:
            return {"state": exc.reason, "adb": self.adb_path, "devices": [], "detail": exc.detail}
        if not found:
            return {"state": "no_device", "adb": self.adb_path, "devices": []}
        selection = adb_server.select_device(
            [
                adb_server.Device(serial=item.serial, state=item.state, model=item.model)
                for item in found
            ],
            preferred=self.serial or None,
        )
        chosen = next((item for item in found if item.serial == selection.serial), None)
        if selection.status == "ok" and chosen is not None:
            self.serial = chosen.serial
            return {"state": "connected", "adb": self.adb_path,
                    "devices": [item.as_dict() for item in found],
                    "device": chosen.as_dict(),
                    "note": adb_server.describe_selection(selection)}
        if any(item.state == "unauthorized" for item in found):
            return {"state": "unauthorized", "adb": self.adb_path,
                    "devices": [item.as_dict() for item in found]}
        return {"state": "offline", "adb": self.adb_path,
                "devices": [item.as_dict() for item in found]}

    # -- pairing and connecting -------------------------------------------
    def pair(self, host: str, port: int, code: str) -> dict[str, Any]:
        """The one-time wireless pairing, with the six-digit code from the phone.

        The code expires quickly, so this is one call with its own short timeout and
        its own result: paired or not, never a retry loop.
        """
        address = f"{host.strip()}:{int(port)}"
        code_text = str(code or "").strip()
        if not host.strip() or not code_text:
            raise AdbError("pairing needs the address and the code", detail={"reason": "invalid_argument"})
        code_exit, out, err = self.run(["pair", address, code_text], timeout=PAIR_TIMEOUT)
        text = f"{out if isinstance(out, str) else ''}\n{err}".strip()
        if code_exit != 0 or "Successfully paired" not in text:
            reason = "pair_failed"
            lowered = text.lower()
            if "expired" in lowered or "wrong" in lowered or "failed" in lowered:
                reason = "code_rejected"
            raise CommandFailed(text[:200] or "pairing failed", detail={"reason": reason, "address": address})
        return {"address": address, "output": text.strip()[:200]}

    def mdns_connect_ports(self, host: str = "") -> list[int]:
        """The wireless-debugging ports the phone advertises, in the order adb lists them.

        Android 11 and later publish ``_adb-tls-connect._tcp`` with the port the main
        Wireless debugging screen shows. That port is not the pairing port, and it
        changes when wireless debugging is toggled, so this is the one way to find it
        without asking him to read it out.
        """
        try:
            code, out, _err = self.run(["mdns", "services"], timeout=8.0)
        except AdbError:
            return []
        text = out if isinstance(out, str) else ""
        ports: list[int] = []
        for line in text.splitlines():
            if "_adb-tls-connect._tcp" not in line:
                continue
            match = re.search(r"(\d{1,3}(?:\.\d{1,3}){3}):(\d{2,5})", line)
            if not match:
                continue
            address, port = match.group(1), int(match.group(2))
            if host and address != host:
                continue
            if port not in ports:
                ports.append(port)
        return ports

    def connect(self, host: str, port: int = 5555) -> dict[str, Any]:
        address = f"{host.strip()}:{int(port)}"
        code, out, err = self.run(["connect", address], timeout=20.0)
        text = f"{out if isinstance(out, str) else ''}\n{err}".strip()
        ok = "connected to" in text.lower() and "cannot" not in text.lower()
        if not ok:
            raise CommandFailed(text[:200] or "connect failed", detail={"address": address})
        self.serial = address
        return {"address": address, "output": text.strip()[:200]}

    def connect_verified(self, host: str, ports: Sequence[int]) -> dict[str, Any]:
        """Try each port, and believe only the device list.

        ``adb connect`` can print "connected to" for a socket it then drops, so the
        check is ``devices``: the address has to come back in state ``device``.
        """
        tried: list[dict[str, Any]] = []
        for port in ports:
            try:
                answer = self.connect(host, int(port))
            except AdbError as exc:
                tried.append({"port": int(port), "ok": False, "why": str(exc)[:120]})
                continue
            address = str(answer.get("address") or f"{host}:{port}")
            try:
                found = self.devices()
            except AdbError:
                found = []
            ready = [item for item in found if item.serial == address and item.connected]
            tried.append({"port": int(port), "ok": bool(ready), "address": address})
            if ready:
                self.serial = address
                return {"connected": True, "address": address, "port": int(port),
                        "device": ready[0].as_dict(), "tried": tried}
        return {"connected": False, "address": "", "port": 0, "tried": tried}

    def disconnect(self, address: str = "") -> dict[str, Any]:
        args = ["disconnect"] + ([address] if address else [])
        code, out, err = self.run(args, timeout=10.0)
        text = (out if isinstance(out, str) else "") + (err or "")
        return {"output": text.strip()[:200]}

    # -- the capabilities --------------------------------------------------
    def installed_packages(self) -> list[str]:
        text = self._shell(["cmd", "package", "list", "packages"], timeout=25.0)
        packages = []
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("package:"):
                packages.append(line.split(":", 1)[1].strip())
        return packages

    def third_party_packages(self) -> list[str]:
        """Only the apps he installed: the list a refusal may show him."""
        text = self._shell(["cmd", "package", "list", "packages", "-3"], timeout=25.0)
        return [
            line.strip().split(":", 1)[1].strip()
            for line in text.splitlines()
            if line.strip().startswith("package:")
        ]

    def launch_package(self, package: str) -> str:
        """Start an app's launcher activity through monkey, which is what adb has."""
        return self._shell(
            ["monkey", "-p", package, "-c", "android.intent.category.LAUNCHER", "1"],
            timeout=20.0,
        )

    def tap(self, x: int, y: int) -> str:
        return self._shell(["input", "tap", str(int(x)), str(int(y))])

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 300) -> str:
        return self._shell(
            ["input", "swipe", str(int(x1)), str(int(y1)), str(int(x2)), str(int(y2)), str(int(duration_ms))]
        )

    def type_text(self, text: str) -> str:
        escaped = escape_input_text(text)
        if not escaped:
            raise AdbError("there is nothing to type", detail={"reason": "invalid_argument"})
        return self._shell(["input", "text", escaped])

    def key(self, name: str) -> str:
        keycode = KEY_EVENTS.get(str(name or "").strip().lower())
        if keycode is None:
            raise AdbError(f"unknown key {name!r}", detail={"reason": "unknown_key"})
        return self._shell(["input", "keyevent", str(keycode)])

    def screen_size(self) -> tuple[int, int]:
        text = self._shell(["wm", "size"])
        match = re.search(r"(\d+)\s*x\s*(\d+)", text)
        if not match:
            raise CommandFailed("could not read the screen size")
        return int(match.group(1)), int(match.group(2))

    def screenshot(self, directory: Path, *, label: str = "phone") -> Path:
        """A real PNG pulled from the phone and written to the app's data folder."""
        prefix: list[str] = []
        if self.serial:
            prefix = ["-s", self.serial]
        code, data, err = self.run([*prefix, "exec-out", "screencap", "-p"], timeout=30.0, binary=True)
        if code != 0 or not isinstance(data, (bytes, bytearray)) or not data:
            raise CommandFailed((err or "screencap returned nothing").strip()[:200])
        payload = bytes(data)
        if not payload.startswith(b"\x89PNG"):
            # Some phones translate the line endings on the way out; adb's own
            # `screencap -p` handles that, and anything else here is not a PNG.
            raise CommandFailed("the phone did not return a PNG")
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        path = directory / f"{label}-{stamp}.png"
        path.write_bytes(payload)
        return path

    def battery(self) -> dict[str, Any]:
        text = self._shell(["dumpsys", "battery"])
        values: dict[str, str] = {}
        for line in text.splitlines():
            if ":" in line:
                key, _, value = line.partition(":")
                values[key.strip()] = value.strip()
        status_map = {"1": "unknown", "2": "charging", "3": "discharging", "4": "not charging", "5": "full"}
        level = values.get("level", "")
        temperature = values.get("temperature", "")
        return {
            "level": int(level) if level.isdigit() else None,
            "status": status_map.get(values.get("status", ""), values.get("status", "")),
            "temperature_c": (int(temperature) / 10.0) if temperature.lstrip("-").isdigit() else None,
            "plugged": values.get("powered", ""),
        }

    def notifications(self, limit: int = 8) -> list[dict[str, str]]:
        """The posted notifications, read from dumpsys with the text left in.

        ``--noredact`` is what keeps the body: without it the phone prints the title
        and hides the text, which is not what he asked for.
        """
        try:
            text = self._shell(["dumpsys", "notification", "--noredact"], timeout=25.0)
        except CommandFailed:
            text = self._shell(["dumpsys", "notification"], timeout=25.0)
        entries: list[dict[str, str]] = []
        current: dict[str, str] = {}
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("NotificationRecord("):
                if current.get("package") or current.get("title"):
                    entries.append(current)
                current = {}
                match = re.search(r"pkg=([\w.]+)", stripped)
                if match:
                    current["package"] = match.group(1)
                continue
            if not current:
                continue
            for field, name in (("android.title=", "title"), ("android.text=", "text")):
                if stripped.startswith(field):
                    value = stripped.split("=", 1)[1].strip()
                    if value and value not in {"null", "String (null)"}:
                        current[name] = value[:200]
        if current.get("package") or current.get("title"):
            entries.append(current)
        return [item for item in entries if item.get("title") or item.get("text")][:limit]


def normalise_key(word: str) -> str:
    """His word for a phone key -> the canonical name, or ""."""
    folded = " ".join(str(word or "").strip().lower().split())
    if not folded:
        return ""
    if folded in KEY_EVENTS:
        return folded
    compact = folded.replace(" ", "")
    if compact in KEY_EVENTS:
        return compact
    for canonical, words in KEY_WORDS.items():
        if folded in words or compact in {word.replace(" ", "") for word in words}:
            return canonical
    return ""


def format_size(pixels: Iterable[int]) -> str:
    values = list(pixels)
    if len(values) != 2:
        return ""
    return f"{values[0]}x{values[1]}"
