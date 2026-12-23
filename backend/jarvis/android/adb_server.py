"""One adb server, one chosen device, one honest sentence.

Two adb copies on one Windows machine fight over port 5037. Whichever client starts
second kills the other's server, and every connection the first one held dies with
it - the wireless transport included. The phone then answers the next connect with
"failed to authenticate", and a device that is plainly there reads as missing.

This module gives JARVIS its own server on its own port, so it never kills the
server the user started from C:\\platform-tools, and it never sees that server's
duplicated device entries. It also stops letting adb refuse with
"more than one device/emulator": one serial is chosen, by rule, and the sentence
says which one and why.

No shell is ever involved. Every adb call is an argument list.
"""

from __future__ import annotations

import os
import re
import socket
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Mapping, Sequence

ISOLATED_PORT = 5038
LIST_TIMEOUT_SECONDS = 6.0
CONNECT_TIMEOUT_SECONDS = 10.0
SHELL_TIMEOUT_SECONDS = 8.0
SERVER_TIMEOUT_SECONDS = 20.0
PORT_PROBE_SECONDS = 0.4

MIN_SCREEN_TIMEOUT_MS = 30_000
MAX_SCREEN_TIMEOUT_MS = 30 * 60_000
STAY_AWAKE_MODES = ("true", "false", "usb", "ac", "wireless")

MDNS_MARK = "._adb-tls-connect._tcp"
_IP_SERIAL = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}:\d+$")
_CREATE_NO_WINDOW = 0x08000000


# --------------------------------------------------------------------------- paths


def find_adb(
    root: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> Path | None:
    """The bundled adb first, then JARVIS_ADB, then PATH, then the SDK.

    Same order the app already settled on: the copy inside the repo wins so the
    user never edits PATH, and an explicit override still works.
    """
    env = dict(os.environ if environ is None else environ)
    candidates: list[Path] = []

    if root is not None:
        candidates.append(Path(root) / "vendor" / "platform-tools" / "adb.exe")

    override = env.get("JARVIS_ADB")
    if override:
        candidates.append(Path(override))

    for folder in env.get("PATH", "").split(os.pathsep):
        if folder:
            candidates.append(Path(folder) / "adb.exe")
            candidates.append(Path(folder) / "adb")

    local = env.get("LOCALAPPDATA")
    if local:
        candidates.append(Path(local) / "Android" / "Sdk" / "platform-tools" / "adb.exe")

    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


# ------------------------------------------------------------------------- devices


@dataclass(frozen=True)
class Device:
    serial: str
    state: str
    model: str = ""

    @property
    def kind(self) -> str:
        """How this device reached adb: ip, mdns or usb."""
        if MDNS_MARK in self.serial:
            return "mdns"
        if _IP_SERIAL.match(self.serial):
            return "ip"
        return "usb"

    @property
    def usable(self) -> bool:
        return self.state == "device"

    def public(self) -> dict[str, str]:
        return {
            "serial": self.serial,
            "state": self.state,
            "model": self.model,
            "kind": self.kind,
        }


def parse_devices(text: str) -> list[Device]:
    """Read `adb devices -l` output. Anything that is not a device row is skipped."""
    devices: list[Device] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("*"):
            continue
        if line.lower().startswith("list of devices"):
            continue
        if line.lower().startswith("adb server"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        model = ""
        for token in parts[2:]:
            if token.startswith("model:"):
                model = token.split(":", 1)[1].replace("_", " ")
        devices.append(Device(serial=serial, state=state, model=model))
    return devices


def collapse_duplicates(devices: Iterable[Device]) -> tuple[list[Device], dict[str, list[str]]]:
    """One phone, two transports: the same device shows as an IP serial and as an
    mDNS serial. Keep one row per model and remember the serials that were folded
    into it, so the reply can name them instead of silently dropping one."""
    kept: list[Device] = []
    aliases: dict[str, list[str]] = {}
    order = {"ip": 0, "usb": 1, "mdns": 2}

    for device in devices:
        if not device.model:
            kept.append(device)
            continue
        match = next((d for d in kept if d.model == device.model), None)
        if match is None:
            kept.append(device)
            continue
        aliases.setdefault(match.serial, []).append(device.serial)
        if order.get(device.kind, 9) < order.get(match.kind, 9):
            index = kept.index(match)
            kept[index] = device
            aliases.setdefault(device.serial, []).extend(aliases.pop(match.serial, []))
    return kept, aliases


@dataclass(frozen=True)
class Selection:
    status: str  # ok | no_device | unauthorized | offline | multi_device
    device: Device | None = None
    candidates: tuple[Device, ...] = ()
    note: str = ""

    @property
    def serial(self) -> str | None:
        return self.device.serial if self.device else None

    def public(self) -> dict[str, object]:
        return {
            "status": self.status,
            "serial": self.serial,
            "device": self.device.public() if self.device else None,
            "candidates": [d.public() for d in self.candidates],
            "note": self.note,
        }


def select_device(devices: Sequence[Device], preferred: str | None = None) -> Selection:
    """Pick one device by rule instead of letting adb refuse the whole command.

    Order: the serial JARVIS already saved, then the only usable device, then the
    single IP serial when the rest are mDNS aliases of it, then ask.
    """
    if preferred:
        exact = next((d for d in devices if d.serial == preferred), None)
        if exact is not None and exact.usable:
            return Selection(status="ok", device=exact, note="saved")
        if exact is not None and not exact.usable:
            return Selection(
                status="unauthorized" if exact.state == "unauthorized" else "offline",
                device=exact,
                candidates=tuple(devices),
                note="saved",
            )

    primary, aliases = collapse_duplicates(devices)
    usable = [d for d in primary if d.usable]

    if not usable:
        if any(d.state == "unauthorized" for d in devices):
            return Selection(status="unauthorized", candidates=tuple(devices))
        if any(d.state == "offline" for d in devices):
            return Selection(status="offline", candidates=tuple(devices))
        return Selection(status="no_device", candidates=tuple(devices))

    if len(usable) == 1:
        only = usable[0]
        note = "ip" if aliases.get(only.serial) and only.kind == "ip" else ""
        return Selection(status="ok", device=only, candidates=tuple(devices), note=note)

    ip_only = [d for d in usable if d.kind == "ip"]
    if len(ip_only) == 1:
        return Selection(status="ok", device=ip_only[0], candidates=tuple(devices), note="ip")

    return Selection(status="multi_device", candidates=tuple(usable))


# ------------------------------------------------------------------ reason codes


def reason_for(stderr: str = "", stdout: str = "") -> str | None:
    """Turn adb's own wording into one code the reply can be built from."""
    text = f"{stderr}\n{stdout}".lower()
    if "more than one device" in text or "more than one emulator" in text:
        return "multi_device"
    if "failed to authenticate" in text:
        return "auth"
    if "unauthorized" in text:
        return "auth"
    if "device offline" in text:
        return "offline"
    if "no devices/emulators found" in text or "device not found" in text:
        return "no_device"
    if "cannot connect" in text or "connection refused" in text or "failed to connect" in text:
        return "connect_failed"
    if "adb server version" in text and "doesn't match" in text:
        return "server_conflict"
    if "protocol fault" in text:
        return "server_conflict"
    return None


def describe_reason(reason: str | None, detail: str = "") -> str:
    """The sentence the user reads. One per reason, and each one says what to do."""
    if reason == "auth":
        return (
            "التلفون رفض مفتاح adb (failed to authenticate). "
            "على التلفون: خيارات المطورين ← «إلغاء تصحيح أذونات USB» (Revoke USB debugging authorizations)، "
            "وبعدها جرّب تاني ودوس Allow على الرسالة اللي هتظهر."
        )
    if reason == "no_device":
        return (
            "مفيش تلفون متوصل على adb. "
            "لو على الواي فاي: اتأكد إن Wireless debugging شغال، وإن اللابتوب والتلفون على نفس الشبكة، "
            "وبعدها «وصل الموبايل»."
        )
    if reason == "offline":
        return "التلفون في قايمة adb بس حالته offline، يعني الاتصال اتقطع. هعيد الاتصال بيه."
    if reason == "connect_failed":
        return (
            "الاتصال بالتلفون فشل. لو البورت اتغير (بيتغير كل ما تقفل وتفتح Wireless debugging)، "
            "اقرا سطر «IP address & Port» من شاشة الوايرلس وقوللي الرقم."
        )
    if reason == "server_conflict":
        return (
            "فيه سيرفر adb تاني شغال على نفس البورت، وجارفيس مش هيقفله. "
            "جارفيس بيستخدم بورت لوحده عشان مايتخانقش مع الـCMD بتاعك."
        )
    if reason == "multi_device":
        return "فيه أكتر من جهاز على adb، ومش هخمّن. قوللي الـserial الصح من القايمة."
    if reason == "no_binary":
        return "مالقيتش adb. لازم vendor/platform-tools يكون موجود في مجلد جارفيس."
    if reason == "server_port_busy":
        return (
            "البورت اللي جارفيس بيستخدمه لـadb (5038) مشغول بحاجة تانية. "
            "غيّره من JARVIS_ADB_SERVER_PORT أو اقفل البرنامج اللي واخده."
        )
    if detail:
        return detail
    return "حصل خطأ من adb."


def describe_selection(selection: Selection) -> str:
    """Name the device that was chosen, or ask when there is a real choice."""
    if selection.status == "ok" and selection.device is not None:
        device = selection.device
        name = device.model or device.serial
        if selection.note == "ip":
            return f"فيه أكتر من اتصال لنفس التلفون، فاخترت {device.serial} ({name})."
        return f"التلفون متوصل: {name} على {device.serial}."
    if selection.status == "multi_device":
        names = "، ".join(f"{d.serial} ({d.model or 'من غير اسم'})" for d in selection.candidates)
        return f"فيه أكتر من جهاز على adb: {names}. مش هخمّن — قوللي أنهي واحد."
    return describe_reason(selection.status)


# ------------------------------------------------------------------------- client


@dataclass(frozen=True)
class CommandResult:
    ok: bool
    stdout: str = ""
    stderr: str = ""
    reason: str | None = None
    detail: str = ""

    @property
    def sentence(self) -> str:
        return "" if self.ok else describe_reason(self.reason, self.detail)

    def public(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "reason": self.reason,
        }


Runner = Callable[[Sequence[str], Mapping[str, str], float], "subprocess.CompletedProcess[str]"]
BinaryRunner = Callable[[Sequence[str], Mapping[str, str], float], "subprocess.CompletedProcess[bytes]"]


def _default_runner(
    argv: Sequence[str], env: Mapping[str, str], timeout: float
) -> "subprocess.CompletedProcess[str]":
    kwargs: dict[str, object] = {
        "capture_output": True,
        "text": True,
        "timeout": timeout,
        "env": dict(env),
        "shell": False,
        "check": False,
    }
    if os.name == "nt":
        kwargs["creationflags"] = _CREATE_NO_WINDOW
    return subprocess.run(list(argv), **kwargs)  # noqa: S603 - argument list, no shell


def _default_binary_runner(
    argv: Sequence[str], env: Mapping[str, str], timeout: float
) -> "subprocess.CompletedProcess[bytes]":
    kwargs: dict[str, object] = {
        "capture_output": True,
        "timeout": timeout,
        "env": dict(env),
        "shell": False,
        "check": False,
    }
    if os.name == "nt":
        kwargs["creationflags"] = _CREATE_NO_WINDOW
    return subprocess.run(list(argv), **kwargs)  # noqa: S603 - argument list, no shell


def port_open(port: int, host: str = "127.0.0.1", timeout: float = PORT_PROBE_SECONDS) -> bool:
    """Is something already listening there? Used to notice the user's own server."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(timeout)
        return probe.connect_ex((host, port)) == 0


class Adb:
    """Every adb call JARVIS makes, on its own server, with one serial named."""

    def __init__(
        self,
        adb_path: Path | str | None,
        port: int | None = None,
        environ: Mapping[str, str] | None = None,
        runner: Runner | None = None,
        binary_runner: BinaryRunner | None = None,
    ):
        self.adb_path = Path(adb_path) if adb_path else None
        env = dict(os.environ if environ is None else environ)
        configured = env.get("JARVIS_ADB_SERVER_PORT")
        if port is None and configured:
            try:
                port = int(configured)
            except ValueError:
                port = None
        self.port = port or ISOLATED_PORT
        self._environ = env
        self._runner = runner or _default_runner
        self._binary_runner = binary_runner
        self._server_started = False

    # ----------------------------------------------------------------- plumbing

    def environment(self) -> dict[str, str]:
        """The isolated server, and nothing that would silently override it."""
        env = dict(self._environ)
        env.pop("ADB_SERVER_SOCKET", None)
        env["ANDROID_ADB_SERVER_PORT"] = str(self.port)
        return env

    def _exec(self, args: Sequence[str], timeout: float = SHELL_TIMEOUT_SECONDS) -> CommandResult:
        if self.adb_path is None:
            return CommandResult(ok=False, reason="no_binary")
        argv = [str(self.adb_path), *args]
        try:
            completed = self._runner(argv, self.environment(), timeout)
        except FileNotFoundError:
            return CommandResult(ok=False, reason="no_binary")
        except subprocess.TimeoutExpired:
            return CommandResult(ok=False, reason="offline", detail="adb مردّش في الوقت المتاح.")
        except OSError as exc:
            return CommandResult(ok=False, detail=f"adb مش قادر يشتغل: {exc}")

        stdout = completed.stdout or ""
        stderr = completed.stderr or ""
        if completed.returncode == 0:
            return CommandResult(ok=True, stdout=stdout, stderr=stderr)
        return CommandResult(
            ok=False,
            stdout=stdout,
            stderr=stderr,
            reason=reason_for(stderr, stdout),
            detail=(stderr or stdout).strip()[:400],
        )

    def ensure_server(self) -> CommandResult:
        """Start JARVIS's own server once. A foreign listener on that port is named,
        never killed."""
        if self._server_started:
            return CommandResult(ok=True)
        if port_open(self.port):
            probe = self._exec(["host:version"], timeout=2.0)
            if not probe.ok:
                return CommandResult(ok=False, reason="server_port_busy")
        result = self._exec(["start-server"], timeout=SERVER_TIMEOUT_SECONDS)
        self._server_started = result.ok
        return result

    def foreign_server_note(self) -> str:
        """One line, only when it explains something the user can see."""
        if self.port != 5037 and port_open(5037):
            return (
                "ملاحظة: فيه سيرفر adb تاني شغال على 5037 (اللي انت فاتحه في C:\\platform-tools). "
                "جارفيس بيستخدم سيرفره لوحده على 5038، فالاتنين مش هيتخانقوا."
            )
        return ""

    # ------------------------------------------------------------------ devices

    def devices(self) -> tuple[list[Device], CommandResult]:
        started = self.ensure_server()
        if not started.ok:
            return [], started
        result = self._exec(["devices", "-l"], timeout=LIST_TIMEOUT_SECONDS)
        if not result.ok:
            return [], result
        return parse_devices(result.stdout), result

    def select(self, preferred: str | None = None) -> Selection:
        devices, result = self.devices()
        if not result.ok:
            return Selection(status=result.reason or "no_device")
        return select_device(devices, preferred)

    def connect(self, address: str) -> tuple[Selection, CommandResult]:
        """Connect and then believe only the device list, never adb's 'connected to'."""
        address = address.strip()
        if not address:
            return Selection(status="connect_failed"), CommandResult(
                ok=False, reason="connect_failed", detail="عنوان فاضي."
            )
        if ":" not in address:
            address = f"{address}:5555"
        self.ensure_server()
        attempt = self._exec(["connect", address], timeout=CONNECT_TIMEOUT_SECONDS)
        selection = self.select(preferred=address)
        if selection.status == "ok":
            return selection, CommandResult(ok=True, stdout=attempt.stdout, stderr=attempt.stderr)
        reason = selection.status if selection.status != "ok" else "connect_failed"
        return selection, CommandResult(
            ok=False,
            stdout=attempt.stdout,
            stderr=attempt.stderr,
            reason=attempt.reason or reason,
            detail=(attempt.stderr or attempt.stdout).strip()[:400],
        )

    def shell(self, serial: str, *args: str, timeout: float = SHELL_TIMEOUT_SECONDS) -> CommandResult:
        """One shell command on one named device. Never without a serial."""
        if not serial:
            return CommandResult(ok=False, reason="no_device")
        self.ensure_server()
        return self._exec(["-s", serial, "shell", *args], timeout=timeout)

    def exec_out(
        self, serial: str, *args: str, timeout: float = SHELL_TIMEOUT_SECONDS
    ) -> tuple[bytes, CommandResult]:
        """Binary output on one device: `exec-out` with no text decoding, for PNGs."""
        if not serial:
            return b"", CommandResult(ok=False, reason="no_device")
        if self.adb_path is None:
            return b"", CommandResult(ok=False, reason="no_binary")
        self.ensure_server()
        argv = [str(self.adb_path), "-s", serial, "exec-out", *args]
        runner = self._binary_runner or _default_binary_runner
        try:
            completed = runner(argv, self.environment(), timeout)
        except FileNotFoundError:
            return b"", CommandResult(ok=False, reason="no_binary")
        except subprocess.TimeoutExpired:
            return b"", CommandResult(ok=False, reason="offline", detail="adb مردّش في الوقت المتاح.")
        except OSError as exc:
            return b"", CommandResult(ok=False, detail=f"adb مش قادر يشتغل: {exc}")
        data = completed.stdout or b""
        if completed.returncode == 0 and data:
            return data, CommandResult(ok=True)
        stderr = (completed.stderr or b"").decode("utf-8", "replace")
        return data, CommandResult(
            ok=False,
            stderr=stderr,
            reason=reason_for(stderr),
            detail=stderr.strip()[:400],
        )

    def read_setting(self, serial: str, namespace: str, key: str) -> CommandResult:
        return self.shell(serial, "settings", "get", namespace, key)

    # ------------------------------------------------------- battery and screen

    def set_stay_awake(self, serial: str, mode: str = "true") -> CommandResult:
        """Keep the screen on while charging: `svc power stayon`."""
        if mode not in STAY_AWAKE_MODES:
            return CommandResult(
                ok=False, reason="bad_argument", detail=f"mode لازم يكون واحد من {STAY_AWAKE_MODES}."
            )
        return self.shell(serial, "svc", "power", "stayon", mode)

    def whitelist_doze(self, serial: str, package: str, remove: bool = False) -> CommandResult:
        """Take the app out of Doze so it keeps working with the screen off."""
        if not package or not re.match(r"^[A-Za-z][A-Za-z0-9_.]*$", package):
            return CommandResult(ok=False, reason="bad_argument", detail="اسم الباكدج مش صح.")
        sign = "-" if remove else "+"
        return self.shell(serial, "dumpsys", "deviceidle", "whitelist", f"{sign}{package}")

    def set_screen_timeout(self, serial: str, milliseconds: int) -> CommandResult:
        """Screen-off timeout, clamped to something that cannot lock him out."""
        if not isinstance(milliseconds, int):
            return CommandResult(ok=False, reason="bad_argument", detail="المهلة لازم تكون رقم.")
        value = max(MIN_SCREEN_TIMEOUT_MS, min(MAX_SCREEN_TIMEOUT_MS, milliseconds))
        return self.shell(serial, "settings", "put", "system", "screen_off_timeout", str(value))

    def keep_awake(
        self,
        serial: str,
        package: str | None = None,
        screen_timeout_ms: int = MAX_SCREEN_TIMEOUT_MS,
    ) -> "KeepAwakeReport":
        """All three changes, each reported on its own, then read back."""
        steps: list[StepResult] = []

        stayon = self.set_stay_awake(serial, "true")
        steps.append(StepResult(action="stayon", ok=stayon.ok, reason=stayon.reason, output=stayon.stderr))

        if package:
            doze = self.whitelist_doze(serial, package)
            steps.append(
                StepResult(action="doze_whitelist", ok=doze.ok, reason=doze.reason, output=doze.stderr)
            )

        timeout = self.set_screen_timeout(serial, screen_timeout_ms)
        steps.append(
            StepResult(action="screen_timeout", ok=timeout.ok, reason=timeout.reason, output=timeout.stderr)
        )

        readback = self.read_setting(serial, "system", "screen_off_timeout")
        actual: int | None = None
        if readback.ok:
            digits = re.sub(r"\D", "", readback.stdout or "")
            actual = int(digits) if digits else None

        return KeepAwakeReport(steps=tuple(steps), screen_timeout_ms=actual)


@dataclass(frozen=True)
class StepResult:
    action: str
    ok: bool
    reason: str | None = None
    output: str = ""

    def public(self) -> dict[str, object]:
        return {"action": self.action, "ok": self.ok, "reason": self.reason}


@dataclass(frozen=True)
class KeepAwakeReport:
    steps: tuple[StepResult, ...]
    screen_timeout_ms: int | None = None

    @property
    def ok(self) -> bool:
        return all(step.ok for step in self.steps)

    def public(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "steps": [step.public() for step in self.steps],
            "screen_timeout_ms": self.screen_timeout_ms,
        }


_ARABIC_ACTIONS = {
    "stayon": "الشاشة تفضل شغالة وانت شاحن",
    "doze_whitelist": "التطبيق يفضل شغال والشاشة مقفولة",
    "screen_timeout": "مهلة قفل الشاشة",
}


def describe_keep_awake(report: KeepAwakeReport) -> str:
    """Say what changed, and what did not. Never 'تم' on its own."""
    done = [_ARABIC_ACTIONS[s.action] for s in report.steps if s.ok]
    failed = [s for s in report.steps if not s.ok]

    parts: list[str] = []
    if done:
        parts.append("اتظبط: " + "، و".join(done) + ".")
    if report.screen_timeout_ms:
        minutes = round(report.screen_timeout_ms / 60_000)
        parts.append(f"مهلة الشاشة على التلفون دلوقتي {minutes} دقيقة (اتأكدت من الإعداد نفسه).")
    for step in failed:
        name = _ARABIC_ACTIONS.get(step.action, step.action)
        parts.append(f"{name} ماحصلش: {describe_reason(step.reason, step.output.strip()[:160])}")
    return " ".join(parts) if parts else "مفيش أي تغيير اتنفذ."
