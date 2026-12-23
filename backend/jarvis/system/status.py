"""Reading the machine: battery, radios, sound, light, disks, processes, session.

Every reading is a fixed script plus a parser, and every one of them can say "not
on this machine" in one line instead of returning a zero that looks like an answer.
A desktop has no battery; a machine with no bluetooth radio has no bluetooth state;
a monitor that does not expose brightness control cannot be dimmed. Those are
answers, not failures.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from jarvis.system.powershell import Shell, ShellResult, failure, first_int, lines, percent_in

# ---- the scripts, one constant per reading --------------------------------
BATTERY_SCRIPT = (
    "Get-CimInstance -ClassName Win32_Battery | Select-Object -First 1 "
    "EstimatedChargeRemaining,BatteryStatus | ConvertTo-Json -Compress"
)
WIFI_NAME_SCRIPT = (
    "Get-NetConnectionProfile | Where-Object { $_.NetworkCategory -ne 'DomainAuthenticated' } "
    "| Select-Object -First 1 -ExpandProperty Name"
)
# Any line with a percentage: the signal line, in whatever language this Windows
# prints its labels in. An English-only "Signal" match would return nothing on his
# Arabic Windows, and "no signal" is a worse answer than "87%".
WIFI_SIGNAL_SCRIPT = "(netsh wlan show interfaces) | Select-String -Pattern '%'"
BLUETOOTH_SCRIPT = (
    "$svc = Get-Service -Name bthserv -ErrorAction SilentlyContinue; "
    "$dev = @(Get-PnpDevice -Class Bluetooth -ErrorAction SilentlyContinue | "
    "Where-Object { $_.Status -eq 'OK' }); "
    "[pscustomobject]@{ service = if ($svc) { [string]$svc.Status } else { '' }; "
    "devices = $dev.Count; names = @($dev | Select-Object -First 3 -ExpandProperty FriendlyName) } "
    "| ConvertTo-Json -Compress"
)
VOLUME_SCRIPT = (
    "Add-Type -AssemblyName System.Windows.Forms; "
    "$v = [JarvisAudio]::GetVolume(); $m = [JarvisAudio]::GetMute(); "
    "[pscustomobject]@{ level = [math]::Round($v); muted = $m } | ConvertTo-Json -Compress"
)
BRIGHTNESS_SCRIPT = (
    "$b = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness "
    "-ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty CurrentBrightness; "
    "if ($null -eq $b) { '' } else { [string]$b }"
)
DISKS_SCRIPT = (
    "Get-PSDrive -PSProvider FileSystem | Where-Object { $_.Used -ne $null } | "
    "Select-Object Name,Used,Free | ConvertTo-Json -Compress"
)
PROCESSES_SCRIPT = (
    "Get-Process | Sort-Object -Property WorkingSet64 -Descending | Select-Object -First "
    "{limit} Name,Id,WorkingSet64 | ConvertTo-Json -Compress"
)
UPTIME_SCRIPT = (
    "[int]((Get-Date) - (Get-CimInstance Win32_OperatingSystem).LastBootUpTime).TotalMinutes"
)
USER_SCRIPT = "[System.Security.Principal.WindowsIdentity]::GetCurrent().Name"
RESOLUTION_SCRIPT = (
    "Add-Type -AssemblyName System.Windows.Forms; "
    "$s = [System.Windows.Forms.Screen]::AllScreens; "
    "[pscustomobject]@{ width = $s[0].Bounds.Width; height = $s[0].Bounds.Height; screens = $s.Count } "
    "| ConvertTo-Json -Compress"
)
CAMERA_SCRIPT = (
    "@(Get-PnpDevice -Class Camera -ErrorAction SilentlyContinue | "
    "Where-Object { $_.Status -eq 'OK' }).Count"
)

AUDIO_INTEROP = r"""
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
[Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioEndpointVolume {
  int f1(); int f2(); int f3(); int f4();
  int SetMasterVolumeLevelScalar(float level, Guid ctx);
  int GetMasterVolumeLevelScalar(out float level);
  int f5(); int f6(); int f7();
  int SetMute(bool mute, Guid ctx);
  int GetMute(out bool mute);
}
[Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDevice { int Activate(ref Guid id, int ctx, IntPtr p, out IAudioEndpointVolume a); }
[Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDeviceEnumerator { int f0(); int GetDefaultAudioEndpoint(int flow, int role, out IMMDevice device); }
[ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] class MMDeviceEnumeratorComObject { }
public class JarvisAudio {
  static IAudioEndpointVolume Vol() {
    var enumerator = (IMMDeviceEnumerator)(new MMDeviceEnumeratorComObject());
    IMMDevice device; enumerator.GetDefaultAudioEndpoint(0, 1, out device);
    var id = typeof(IAudioEndpointVolume).GUID;
    IAudioEndpointVolume volume; device.Activate(ref id, 23, IntPtr.Zero, out volume);
    return volume;
  }
  public static float GetVolume() { float v; Vol().GetMasterVolumeLevelScalar(out v); return v * 100f; }
  public static void SetVolume(float percent) {
    Vol().SetMasterVolumeLevelScalar(Math.Min(100f, Math.Max(0f, percent)) / 100f, Guid.Empty);
  }
  public static bool GetMute() { bool m; Vol().GetMute(out m); return m; }
  public static void SetMute(bool mute) { Vol().SetMute(mute, Guid.Empty); }
}
'@
"""


@dataclass(frozen=True)
class Reading:
    """One fact about the machine, or the reason there is no fact."""

    name: str
    value: Any = None
    unit: str = ""
    ok: bool = True
    reason: str = ""
    detail: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        payload = {"name": self.name, "ok": self.ok, "value": self.value, "unit": self.unit}
        if self.reason:
            payload["reason"] = self.reason
        if self.detail:
            payload["detail"] = self.detail
        return payload


def _unavailable(name: str, reason: str) -> Reading:
    return Reading(name=name, ok=False, reason=reason)


# ---- readings -------------------------------------------------------------
def battery(shell: Shell) -> Reading:
    result = shell.run(BATTERY_SCRIPT)
    if not result.ok:
        return _unavailable("battery", failure(result, what="Reading the battery"))
    payload = result.json()
    if not isinstance(payload, dict) or payload.get("EstimatedChargeRemaining") is None:
        return _unavailable("battery", "This machine reports no battery (a desktop, or no battery present).")
    percent = int(payload.get("EstimatedChargeRemaining") or 0)
    status = int(payload.get("BatteryStatus") or 0)
    charging = status in {2, 6, 7, 8, 9}
    return Reading(
        name="battery",
        value=percent,
        unit="%",
        detail={"charging": charging, "battery_status": status},
    )


def wifi(shell: Shell) -> Reading:
    name_result = shell.run(WIFI_NAME_SCRIPT)
    ssid = name_result.text.splitlines()[0].strip() if name_result.ok and name_result.text else ""
    if not ssid:
        return Reading(name="wifi", value=None, ok=True, reason="Not connected to a Wi-Fi network.",
                       detail={"connected": False})
    signal_result = shell.run(WIFI_SIGNAL_SCRIPT)
    signal = percent_in(signal_result.text) if signal_result.ok else None
    return Reading(name="wifi", value=ssid, detail={"connected": True, "signal": signal})


def bluetooth(shell: Shell) -> Reading:
    result = shell.run(BLUETOOTH_SCRIPT)
    if not result.ok:
        return _unavailable("bluetooth", failure(result, what="Reading the bluetooth radio"))
    payload = result.json()
    if not isinstance(payload, dict):
        return _unavailable("bluetooth", "This machine did not report a bluetooth radio.")
    devices = int(payload.get("devices") or 0)
    service = str(payload.get("service") or "")
    if not devices and not service:
        return _unavailable("bluetooth", "This machine has no bluetooth adapter.")
    return Reading(
        name="bluetooth",
        value=devices > 0,
        detail={"devices": devices, "service": service, "names": payload.get("names") or []},
    )


def volume(shell: Shell) -> Reading:
    result = shell.run(AUDIO_INTEROP + VOLUME_SCRIPT)
    if not result.ok:
        return _unavailable("volume", failure(result, what="Reading the volume"))
    payload = result.json()
    if not isinstance(payload, dict):
        return _unavailable("volume", "The audio endpoint did not report a volume.")
    return Reading(
        name="volume",
        value=int(payload.get("level") or 0),
        unit="%",
        detail={"muted": bool(payload.get("muted"))},
    )


def brightness(shell: Shell) -> Reading:
    result = shell.run(BRIGHTNESS_SCRIPT)
    if not result.ok:
        return _unavailable("brightness", failure(result, what="Reading the brightness"))
    level = first_int(result.text)
    if level is None:
        return _unavailable(
            "brightness",
            "This screen does not report brightness control (an external monitor usually cannot).",
        )
    return Reading(name="brightness", value=max(0, min(100, level)), unit="%")


def disks(shell: Shell) -> Reading:
    result = shell.run(DISKS_SCRIPT)
    if not result.ok:
        return _unavailable("disks", failure(result, what="Reading the drives"))
    payload = result.json()
    if isinstance(payload, dict):
        payload = [payload]
    if not isinstance(payload, list) or not payload:
        return _unavailable("disks", "This machine did not report any drive.")
    rows = []
    for row in payload[:6]:
        if not isinstance(row, dict):
            continue
        free = float(row.get("Free") or 0)
        used = float(row.get("Used") or 0)
        total = free + used
        rows.append(
            {
                "drive": str(row.get("Name") or ""),
                "free_gb": round(free / (1024 ** 3), 1),
                "total_gb": round(total / (1024 ** 3), 1),
                "used_percent": int(round(100 * used / total)) if total else 0,
            }
        )
    return Reading(name="disks", value=rows, detail={"count": len(rows)})


def processes(shell: Shell, limit: int = 5) -> Reading:
    count = max(1, min(15, int(limit or 5)))
    result = shell.run(PROCESSES_SCRIPT.replace("{limit}", str(count)))
    if not result.ok:
        return _unavailable("processes", failure(result, what="Reading the processes"))
    payload = result.json()
    if isinstance(payload, dict):
        payload = [payload]
    if not isinstance(payload, list):
        return _unavailable("processes", "The process list came back empty.")
    rows = [
        {
            "name": str(row.get("Name") or ""),
            "id": int(row.get("Id") or 0),
            "memory_mb": round(float(row.get("WorkingSet64") or 0) / (1024 ** 2)),
        }
        for row in payload
        if isinstance(row, dict)
    ]
    return Reading(name="processes", value=rows, detail={"count": len(rows)})


def uptime(shell: Shell) -> Reading:
    result = shell.run(UPTIME_SCRIPT)
    if not result.ok:
        return _unavailable("uptime", failure(result, what="Reading the uptime"))
    minutes = first_int(result.text)
    if minutes is None:
        return _unavailable("uptime", "Windows did not report the last boot time.")
    return Reading(
        name="uptime",
        value=minutes,
        unit="minutes",
        detail={"hours": round(minutes / 60, 1)},
    )


def user(shell: Shell) -> Reading:
    result = shell.run(USER_SCRIPT)
    if not result.ok or not result.text:
        return _unavailable("user", failure(result, what="Reading the signed-in user"))
    return Reading(name="user", value=result.text.splitlines()[0].strip())


def resolution(shell: Shell) -> Reading:
    result = shell.run(RESOLUTION_SCRIPT)
    if not result.ok:
        return _unavailable("resolution", failure(result, what="Reading the screen resolution"))
    payload = result.json()
    if not isinstance(payload, dict):
        return _unavailable("resolution", "The screen size was not reported.")
    return Reading(
        name="resolution",
        value=f"{payload.get('width')}x{payload.get('height')}",
        detail={"screens": int(payload.get("screens") or 1)},
    )


def camera(shell: Shell) -> Reading:
    result = shell.run(CAMERA_SCRIPT)
    if not result.ok:
        return _unavailable("camera", failure(result, what="Looking for a camera"))
    count = first_int(result.text, default=0) or 0
    if not count:
        return _unavailable("camera", "This machine reports no camera.")
    return Reading(
        name="camera",
        value=count,
        detail={"note": "The camera is listed, not switched on: opening it is a separate action."},
    )


READINGS = {
    "battery": battery,
    "wifi": wifi,
    "bluetooth": bluetooth,
    "volume": volume,
    "brightness": brightness,
    "disks": disks,
    "processes": processes,
    "uptime": uptime,
    "user": user,
    "resolution": resolution,
    "camera": camera,
}

STATUS_NAMES: tuple[str, ...] = tuple(READINGS)


def read(name: str, shell: Shell) -> Reading:
    """One reading by name. An unknown name is refused, never guessed."""
    reader = READINGS.get(str(name or "").strip().lower())
    if reader is None:
        return _unavailable(str(name), f"There is no reading called '{name}'.")
    return reader(shell)


def read_all(shell: Shell) -> list[Reading]:
    return [read(name, shell) for name in STATUS_NAMES]


def summarise(readings: list[Reading]) -> dict[str, Any]:
    """The readings as the one dict a reply writer reads."""
    return {reading.name: reading.as_dict() for reading in readings}
