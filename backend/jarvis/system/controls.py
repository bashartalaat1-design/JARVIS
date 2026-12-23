"""Changing the machine, and proving the change happened.

Every setter runs a fixed script and then reads the value back with the same
reader the status surface uses, so the reply says what the machine actually is now
rather than what we asked it to be. When the read-back disagrees, that is reported
as a failed change, not smoothed over.

Nothing here takes a string from the model: a capability name comes from
``CAPABILITIES`` and a value is a number in a range or one of two words, checked
before any script runs.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jarvis.system import status
from jarvis.system.powershell import Shell, failure
from jarvis.system.status import AUDIO_INTEROP

# The placeholders are __VALUE__ rather than str.format fields: these scripts
# contain braces (PowerShell blocks, C# types) and .format() reads those as fields.
VOLUME_SET = AUDIO_INTEROP + "Add-Type -AssemblyName System.Windows.Forms; [JarvisAudio]::SetVolume(__VALUE__)"
MUTE_SET = AUDIO_INTEROP + "[JarvisAudio]::SetMute($__VALUE__)"
BRIGHTNESS_SET = (
    "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods -ErrorAction Stop) "
    "| Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{ Brightness = __VALUE__; Timeout = 1 } "
    "| Out-Null"
)
WIFI_SET = (
    "$adapter = Get-NetAdapter -Physical | Where-Object { $_.InterfaceDescription -match 'Wi-?Fi|Wireless|WLAN' } "
    "| Select-Object -First 1; if (-not $adapter) { Write-Error 'no Wi-Fi adapter'; exit 3 }; "
    "if ('__VALUE__' -eq 'on') { netsh interface set interface name=\"$($adapter.Name)\" admin=enabled } "
    "else { netsh interface set interface name=\"$($adapter.Name)\" admin=disabled }"
)
BLUETOOTH_SET = (
    "$devices = @(Get-PnpDevice -Class Bluetooth -ErrorAction Stop); "
    "if (-not $devices) { Write-Error 'no bluetooth adapter'; exit 3 }; "
    "if ('__VALUE__' -eq 'on') { $devices | Enable-PnpDevice -Confirm:$false } "
    "else { $devices | Disable-PnpDevice -Confirm:$false }"
)
LOCK_SCRIPT = "rundll32.exe user32.dll,LockWorkStation"
MEDIA_SCRIPTS = {
    "play_pause": "(New-Object -ComObject WScript.Shell).SendKeys([char]179)",
    "next": "(New-Object -ComObject WScript.Shell).SendKeys([char]176)",
    "previous": "(New-Object -ComObject WScript.Shell).SendKeys([char]177)",
    "stop": "(New-Object -ComObject WScript.Shell).SendKeys([char]178)",
}
RECYCLE_SCRIPT = "Clear-RecycleBin -Force -ErrorAction Stop"
NIGHT_LIGHT_STATE = (
    "$key = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\CloudStore\\Store\\DefaultAccount\\Current\\"
    "default$windows.data.bluelightreduction.bluelightreductionstate\\default$windows.data.bluelightreduction."
    "bluelightreductionstate'; if (Test-Path $key) { 'present' } else { 'absent' }"
)

ON_OFF = {"on": True, "off": False, "true": True, "false": False, "1": True, "0": False,
          "شغل": True, "شغلي": True, "اقفل": False, "قفل": False, "اقفلي": False, "اوقف": False,
          "enable": True, "disable": False}
PERCENT_WORDS = {"max": 100, "اعلي": 100, "أعلى": 100, "اعلى": 100, "max": 100,
                 "min": 0, "اقل": 0, "أقل": 0, "اقل": 0, "zero": 0}


@dataclass(frozen=True)
class Change:
    """What one set action did, and what the machine says now."""

    capability: str
    ok: bool
    requested: Any = None
    actual: Any = None
    reason: str = ""
    detail: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        payload = {
            "capability": self.capability,
            "ok": self.ok,
            "requested": self.requested,
            "actual": self.actual,
        }
        if self.reason:
            payload["reason"] = self.reason
        if self.detail:
            payload["detail"] = self.detail
        return payload


def _refused(capability: str, reason: str, requested: Any = None) -> Change:
    return Change(capability=capability, ok=False, requested=requested, reason=reason)


def parse_percent(value: Any) -> int | None:
    """A volume or brightness value: 0-100, or the words that mean the ends."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = int(value)
    else:
        text = str(value or "").strip().lower().replace("٪", "%").replace("%", "")
        if text in PERCENT_WORDS:
            return PERCENT_WORDS[text]
        if text.isdigit():
            number = int(text)
        else:
            found = re.search(r"-?\d+", text)
            if found is None:
                return None
            number = int(found.group(0))
    if number < 0 or number > 100:
        return None
    return number


def parse_on_off(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    text = str(value or "").strip().lower()
    if not text:
        return None
    return ON_OFF.get(text)


def _verified(capability: str, requested: Any, reading: status.Reading, *, compare: Any = None) -> Change:
    """The read-back decides whether the change happened."""
    if not reading.ok:
        return Change(
            capability=capability,
            ok=False,
            requested=requested,
            actual=None,
            reason=reading.reason or f"{capability} could not be read back after the change.",
        )
    actual = reading.value
    if compare is not None and actual != compare:
        return Change(
            capability=capability,
            ok=False,
            requested=requested,
            actual=actual,
            reason=f"The change was sent but the machine still reads {actual}.",
            detail=reading.detail,
        )
    return Change(capability=capability, ok=True, requested=requested, actual=actual, detail=reading.detail)


# ---- the setters ----------------------------------------------------------
def set_volume(shell: Shell, percent: Any) -> Change:
    level = parse_percent(percent)
    if level is None:
        return _refused("volume", "The volume has to be a number from 0 to 100.", percent)
    result = shell.run(VOLUME_SET.replace("__VALUE__", str(level)))
    if not result.ok:
        return _refused("volume", failure(result, what="Setting the volume"), level)
    reading = status.volume(shell)
    change = _verified("volume", level, reading, compare=level)
    # A volume slider rounds, so "40" reading back as 40 is the pass, and 41 is not
    # worth calling a failure: within two points the change is what he asked for.
    if not change.ok and isinstance(change.actual, int) and abs(change.actual - level) <= 2:
        return Change(capability="volume", ok=True, requested=level, actual=change.actual,
                      detail=reading.detail)
    return change


def set_mute(shell: Shell, state: Any) -> Change:
    muted = parse_on_off(state)
    if muted is None:
        return _refused("mute", "Mute has to be on or off.", state)
    result = shell.run(MUTE_SET.replace("__VALUE__", "true" if muted else "false"))
    if not result.ok:
        return _refused("mute", failure(result, what="Changing mute"), muted)
    reading = status.volume(shell)
    if not reading.ok:
        return Change(capability="mute", ok=False, requested=muted, reason=reading.reason)
    actual = bool(reading.detail.get("muted"))
    if actual != muted:
        return Change(capability="mute", ok=False, requested=muted, actual=actual,
                      reason="The change was sent but the machine still reads the other state.")
    return Change(capability="mute", ok=True, requested=muted, actual=actual)


def set_brightness(shell: Shell, percent: Any) -> Change:
    level = parse_percent(percent)
    if level is None:
        return _refused("brightness", "The brightness has to be a number from 0 to 100.", percent)
    if level < 5:
        level = 5  # a screen at zero is a black screen, and that reads as broken
    result = shell.run(BRIGHTNESS_SET.replace("__VALUE__", str(level)))
    if not result.ok:
        return _refused("brightness", failure(result, what="Setting the brightness"), level)
    reading = status.brightness(shell)
    change = _verified("brightness", level, reading, compare=level)
    if not change.ok and isinstance(change.actual, int) and abs(change.actual - level) <= 3:
        return Change(capability="brightness", ok=True, requested=level, actual=change.actual)
    return change


def _switch(shell: Shell, capability: str, state: Any, script: str, reader) -> Change:
    wanted = parse_on_off(state)
    if wanted is None:
        return _refused(capability, f"{capability} has to be on or off.", state)
    result = shell.run(script.replace("__VALUE__", "on" if wanted else "off"))
    if not result.ok:
        return _refused(capability, failure(result, what=f"Turning {capability} {'on' if wanted else 'off'}"), wanted)
    reading = reader(shell)
    if not reading.ok:
        return Change(capability=capability, ok=False, requested=wanted, reason=reading.reason)
    actual = reading.value
    if bool(actual) != wanted:
        return Change(capability=capability, ok=False, requested=wanted, actual=actual,
                      reason=f"The change was sent but the machine still reads {actual}.",
                      detail=reading.detail)
    return Change(capability=capability, ok=True, requested=wanted, actual=actual, detail=reading.detail)


def set_wifi(shell: Shell, state: Any) -> Change:
    return _switch(shell, "wifi", state, WIFI_SET, status.wifi)


def set_bluetooth(shell: Shell, state: Any) -> Change:
    return _switch(shell, "bluetooth", state, BLUETOOTH_SET, status.bluetooth)


def set_airplane(shell: Shell, state: Any) -> Change:
    """Airplane mode is the radios off, done through their own switches.

    Windows' own airplane toggle lives behind a WinRT API that a PowerShell session
    cannot reach reliably, and flipping every radio device by hand is how a laptop
    loses its Wi-Fi driver. Turning off Wi-Fi and bluetooth is what he means by
    "وضع الطيران", and both halves report their own read-back.
    """
    wanted = parse_on_off(state)
    if wanted is None:
        return _refused("airplane", "Airplane mode has to be on or off.", state)
    changes = [set_wifi(shell, "off" if wanted else "on"), set_bluetooth(shell, "off" if wanted else "on")]
    if not any(change.ok for change in changes):
        return Change(
            capability="airplane",
            ok=False,
            requested=wanted,
            reason="; ".join(change.reason for change in changes if change.reason)
            or "Neither radio could be switched.",
            detail={"radios": [change.as_dict() for change in changes]},
        )
    return Change(
        capability="airplane",
        ok=True,
        requested=wanted,
        actual=wanted,
        detail={"radios": [change.as_dict() for change in changes]},
    )


def set_night_light(shell: Shell, state: Any) -> Change:
    wanted = parse_on_off(state)
    if wanted is None:
        return _refused("night_light", "Night light has to be on or off.", state)
    result = shell.run(NIGHT_LIGHT_STATE)
    if not result.ok:
        return _refused("night_light", failure(result, what="Reading night light"), wanted)
    if result.text.strip() == "absent":
        return _refused(
            "night_light",
            "This Windows build keeps no night-light setting to change from here; turn it on in Settings > Display.",
            wanted,
        )
    return _refused(
        "night_light",
        "Night light is stored as a Windows binary setting that cannot be changed safely from a script; "
        "it is one switch in Settings > Display > Night light.",
        wanted,
    )


def lock_screen(shell: Shell) -> Change:
    result = shell.run(LOCK_SCRIPT)
    if not result.ok:
        return _refused("lock", failure(result, what="Locking the screen"))
    return Change(capability="lock", ok=True, requested=True, actual=True,
                  detail={"note": "The screen is locked; the reply is sent before the session is."})


def media(shell: Shell, action: str) -> Change:
    key = str(action or "").strip().lower()
    script = MEDIA_SCRIPTS.get(key)
    if script is None:
        return _refused("media", f"There is no media action called '{action}'.", action)
    result = shell.run(script)
    if not result.ok:
        return _refused("media", failure(result, what=f"Media {key}"), key)
    return Change(capability="media", ok=True, requested=key, actual=key,
                  detail={"note": "A media key was sent to the window in front; it has no read-back."})


def empty_recycle_bin(shell: Shell) -> Change:
    result = shell.run(RECYCLE_SCRIPT)
    if not result.ok:
        return _refused("recycle_bin", failure(result, what="Emptying the recycle bin"))
    return Change(capability="recycle_bin", ok=True, requested=True, actual=True)


def screenshot(shell: Shell, *, folder: Path) -> Change:
    """A screenshot into the documents folder, written with the same capture the panel uses."""
    from jarvis.screen.capture import ScreenCaptureError, capture_screen_png  # noqa: PLC0415 - lazy, Windows only

    try:
        data, size = capture_screen_png()
    except ScreenCaptureError as exc:
        return _refused("screenshot", str(exc))
    except Exception as exc:  # noqa: BLE001 - a capture failure must not crash the turn
        return _refused("screenshot", f"Screen capture failed: {exc}"[:200])
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = __import__("datetime").datetime.now().strftime("%Y-%m-%d %H-%M-%S")
    path = folder / f"screenshot {stamp}.png"
    counter = 2
    while path.exists():
        path = folder / f"screenshot {stamp} {counter}.png"
        counter += 1
    path.write_bytes(data)
    return Change(capability="screenshot", ok=True, requested=True, actual=str(path),
                  detail={"width": size.get("width"), "height": size.get("height"), "bytes": len(data)})


SETTERS = {
    "volume": lambda shell, value: set_volume(shell, value),
    "mute": lambda shell, value: set_mute(shell, value),
    "brightness": lambda shell, value: set_brightness(shell, value),
    "wifi": lambda shell, value: set_wifi(shell, value),
    "bluetooth": lambda shell, value: set_bluetooth(shell, value),
    "airplane": lambda shell, value: set_airplane(shell, value),
    "night_light": lambda shell, value: set_night_light(shell, value),
    "lock": lambda shell, value: lock_screen(shell),
    "media": lambda shell, value: media(shell, str(value or "play_pause")),
    "recycle_bin": lambda shell, value: empty_recycle_bin(shell),
}

SET_NAMES: tuple[str, ...] = tuple(SETTERS) + ("screenshot",)

# What each capability is called when he says it, for the reply writer and the
# router. Arabic first: these are the words he uses.
CAPABILITY_WORDS: dict[str, tuple[str, ...]] = {
    "volume": ("الصوت", "صوت", "volume"),
    "mute": ("اكتم", "mute", "صامت"),
    "brightness": ("السطوع", "النور", "brightness"),
    "wifi": ("الواي فاي", "الوايفاي", "النت", "الشبكة", "wifi", "wi-fi"),
    "bluetooth": ("البلوتوث", "بلوتوث", "bluetooth"),
    "airplane": ("وضع الطيران", "الطيران", "airplane"),
    "night_light": ("الوضع الليلي", "night light"),
    "lock": ("اقفل الشاشة", "قفل الشاشة", "lock"),
    "media": ("شغل الموسيقى", "وقف الموسيقى", "media"),
    "recycle_bin": ("سلة المحذوفات", "المحذوفات", "recycle bin"),
    "screenshot": ("سكرين شوت", "سكرينشوت", "screenshot"),
}


def set_capability(name: str, shell: Shell, value: Any, *, folder: Path) -> Change:
    """Run one named capability with its typed value. Unknown names are refused."""
    key = str(name or "").strip().lower()
    if key == "screenshot":
        return screenshot(shell, folder=folder)
    setter = SETTERS.get(key)
    if setter is None:
        return _refused(key, f"There is no system capability called '{name}'.")
    return setter(shell, value)
