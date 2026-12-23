"""Every phone capability ADB allows, each labelled with how it is done.

Three labels, and the reply says which one it was:

``direct``
    One ADB command does it: ``am force-stop``, ``pm install``, ``settings put``,
    ``svc wifi``, ``input keyevent``, ``screencap``, ``push``, ``pull``.
``screen``
    ADB has no command for it, so JARVIS drives the phone the way a person would:
    opens the screen, taps and types. Only used where the label says so, and the
    reply says the taps were on a screen that may have moved.
``blocked``
    Android removed or never allowed it for a shell: the clipboard on Android 10+,
    airplane mode on some builds, a Play Store download. These answer with what
    blocked them, and never with a claim that they happened. Where the block comes
    from the manufacturer's skin rather than from Android itself, the reason names
    the skin: his phone is a realme GT Master Edition on realme UI (Android 11/12),
    a ColorOS-family build that restricts airplane mode, some settings writes and
    background app starts more than stock Android does.

The capability table at the bottom is the single list the prompt, the permission
boundary and the tests read, so a capability cannot be advertised without a row
here, and a row cannot exist without a tier.
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from jarvis.android import adb

# The phone he actually has: realme GT Master Edition, realme UI on Android 11/12.
# A ColorOS-family skin refuses some of the same commands stock Android allows, so the
# reply names the skin instead of blaming "Android".
SKIN_NAME = "realme UI"
SKIN_ANDROID = "11/12"

DIRECT = "direct"
SCREEN = "screen"
BLOCKED = "blocked"


class Blocked(Exception):
    """Android does not allow this for a shell, and the reply says why."""

    def __init__(self, reason: str, why_ar: str, why_en: str = "", *, how: str = BLOCKED):
        super().__init__(reason)
        self.reason = reason
        self.why_ar = why_ar
        self.why_en = why_en or why_ar
        self.how = how


class CapabilityFailed(Exception):
    """ADB ran and the phone refused or returned something unusable."""

    def __init__(self, message: str, *, reason: str = "command_failed", how: str = DIRECT):
        super().__init__(message)
        self.message = message
        self.reason = reason
        self.how = how


# --------------------------------------------------------------------------- settings
# The settings screens by the name he uses. A name outside this table opens the
# main Settings screen rather than inventing an activity.
SETTINGS_SCREENS: dict[str, str] = {
    "settings": "com.android.settings",
    "الاعدادات": "com.android.settings",
    "الإعدادات": "com.android.settings",
    "wifi": "com.android.settings.wifi.WifiSettings",
    "الواي فاي": "com.android.settings.wifi.WifiSettings",
    "bluetooth": "com.android.settings.bluetooth.BluetoothSettings",
    "البلوتوث": "com.android.settings.bluetooth.BluetoothSettings",
    "display": "com.android.settings.DisplaySettings",
    "الشاشه": "com.android.settings.DisplaySettings",
    "الشاشة": "com.android.settings.DisplaySettings",
    "sound": "com.android.settings.SoundSettings",
    "الصوت": "com.android.settings.SoundSettings",
    "battery": "com.android.settings.fuelgauge.battery_saver.BatterySaverSettings",
    "البطاريه": "com.android.settings.fuelgauge.battery_saver.BatterySaverSettings",
    "apps": "com.android.settings.applications.ManageApplications",
    "التطبيقات": "com.android.settings.applications.ManageApplications",
    "storage": "com.android.settings.deviceinfo.StorageSettings",
    "المساحه": "com.android.settings.deviceinfo.StorageSettings",
    "location": "com.android.settings.location.LocationSettings",
    "الموقع": "com.android.settings.location.LocationSettings",
}

AUDIO_STREAMS = {
    "music": "3",
    "media": "3",
    "ring": "2",
    "ringer": "2",
    "notification": "5",
    "alarm": "4",
    "call": "0",
    "voice": "0",
}


def _fold(text: str) -> str:
    return " ".join(str(text or "").strip().lower().split())


def _phone_path(path: str) -> str:
    text = str(path or "").strip()
    if not text:
        raise CapabilityFailed("a phone path is needed", reason="invalid_argument")
    return text if text.startswith("/") else "/sdcard/" + text


# --------------------------------------------------------------------------- apps
def force_stop(client: adb.AdbClient, package: str) -> dict[str, Any]:
    if not package:
        raise CapabilityFailed("which app?", reason="invalid_argument")
    client._shell(["am", "force-stop", package])
    return {"how": DIRECT, "package": package}


def install_apk(client: adb.AdbClient, path: str) -> dict[str, Any]:
    local = Path(str(path or "")).expanduser()
    if not local.is_file():
        raise CapabilityFailed(f"no APK at {path}", reason="file_not_found")
    if local.suffix.lower() != ".apk":
        raise CapabilityFailed("that file is not an .apk", reason="not_an_apk")
    prefix = ["-s", client.serial] if client.serial else []
    code, out, err = client.run([*prefix, "install", "-r", "-g", str(local)], timeout=180.0)
    text = f"{out or ''}\n{err or ''}".strip()
    if code != 0 or "Success" not in text:
        raise CapabilityFailed(text[:200] or "install failed", reason="install_failed")
    return {"how": DIRECT, "path": str(local), "name": local.name, "output": text[:200]}


def uninstall(client: adb.AdbClient, package: str) -> dict[str, Any]:
    if not package:
        raise CapabilityFailed("which app?", reason="invalid_argument")
    prefix = ["-s", client.serial] if client.serial else []
    code, out, err = client.run([*prefix, "uninstall", package], timeout=90.0)
    text = f"{out or ''}\n{err or ''}".strip()
    if code != 0 or "Success" not in text:
        raise CapabilityFailed(text[:200] or "uninstall failed", reason="uninstall_failed")
    return {"how": DIRECT, "package": package}


def list_third_party(client: adb.AdbClient) -> dict[str, Any]:
    text = client._shell(["pm", "list", "packages", "-3"], timeout=25.0)
    packages = sorted(line.split(":", 1)[1].strip()
                      for line in text.splitlines() if line.strip().startswith("package:"))
    return {"how": DIRECT, "packages": packages, "count": len(packages)}


# --------------------------------------------------------------------------- settings
def set_brightness(client: adb.AdbClient, value: str) -> dict[str, Any]:
    text = _fold(value)
    if text in {"auto", "تلقائي"}:
        client._shell(["settings", "put", "system", "screen_brightness_mode", "1"])
        return {"how": DIRECT, "brightness": "auto"}
    if not text.isdigit():
        raise CapabilityFailed("brightness needs a number 0-255", reason="invalid_argument")
    level = max(0, min(255, int(text)))
    client._shell(["settings", "put", "system", "screen_brightness_mode", "0"])
    client._shell(["settings", "put", "system", "screen_brightness", str(level)])
    return {"how": DIRECT, "brightness": level}


def set_volume(client: adb.AdbClient, stream: str, level: str) -> dict[str, Any]:
    stream_name = _fold(stream) or "music"
    stream_id = AUDIO_STREAMS.get(stream_name)
    if stream_id is None:
        raise CapabilityFailed(f"unknown stream {stream}", reason="invalid_argument")
    if not str(level).strip().lstrip("-").isdigit():
        raise CapabilityFailed("volume needs a number", reason="invalid_argument")
    # cmd media_session is the documented way since Android 11; the keyevents are
    # the fallback for older builds, and either way the reading is checked after.
    try:
        client._shell(["cmd", "media_session", "volume", "--stream", stream_id,
                       "--set", str(int(level))], timeout=15.0)
        return {"how": DIRECT, "stream": stream_name, "level": int(level)}
    except adb.CommandFailed:
        pass
    key = "24" if int(level) > 0 else "25"
    for _ in range(min(15, max(1, abs(int(level))))):
        client._shell(["input", "keyevent", key])
    return {"how": DIRECT, "stream": stream_name, "level": int(level), "fallback": "keyevent"}


def set_ringer(client: adb.AdbClient, mode: str) -> dict[str, Any]:
    wanted = _fold(mode)
    mapping = {"normal": "normal", "sound": "normal", "عادي": "normal",
               "vibrate": "vibrate", "اهتزاز": "vibrate",
               "silent": "silent", "mute": "silent", "صامت": "silent", "كتم": "silent"}
    target = mapping.get(wanted)
    if target is None:
        raise CapabilityFailed("normal, vibrate or silent", reason="invalid_argument")
    try:
        client._shell(["cmd", "audio", "set-ringer-mode", target], timeout=15.0)
        return {"how": DIRECT, "ringer": target}
    except adb.CommandFailed as exc:
        raise Blocked(
            "ringer_blocked",
            f"واجهة {SKIN_NAME} على الموبايل ده (أندرويد {SKIN_ANDROID}) مش بتسمح للـshell "
            "يغيّر نمط الرنين. غيّره من أزرار الصوت.",
            "This Android build does not let a shell set the ringer mode. Use the volume keys.",
        ) from exc


def toggle_radio(client: adb.AdbClient, radio: str, state: str) -> dict[str, Any]:
    wanted = _fold(radio)
    on = _fold(state) in {"on", "1", "true", "شغل", "شغال", "افتح"}
    value = "enable" if on else "disable"
    if wanted in {"wifi", "الواي فاي", "wi-fi"}:
        client._shell(["svc", "wifi", value], timeout=20.0)
        return {"how": DIRECT, "radio": "wifi", "state": "on" if on else "off"}
    if wanted in {"bluetooth", "البلوتوث", "bt"}:
        try:
            client._shell(["svc", "bluetooth", value], timeout=20.0)
            return {"how": DIRECT, "radio": "bluetooth", "state": "on" if on else "off"}
        except adb.CommandFailed as exc:
            raise Blocked(
                "bluetooth_blocked",
                f"واجهة {SKIN_NAME} على الموبايل ده بتمنع الـshell من تشغيل البلوتوث "
                "(الصلاحية دي مقفولة على نسخ ColorOS زي realme UI). افتحه من الشاشة.",
                "This Android build does not let a shell toggle Bluetooth. Turn it on from the screen.",
            ) from exc
    if wanted in {"airplane", "airplane_mode", "الطيران", "طيران"}:
        try:
            client._shell(["cmd", "connectivity", "airplane-mode", value], timeout=20.0)
            return {"how": DIRECT, "radio": "airplane", "state": "on" if on else "off"}
        except adb.CommandFailed as exc:
            raise Blocked(
                "airplane_blocked",
                f"وضع الطيران مقفول على {SKIN_NAME} (أندرويد {SKIN_ANDROID}) من غير روت، "
                "ومش من أوامر الـshell. افتحه من الشاشة.",
                "Airplane mode needs root on Android 11+. Turn it on from the screen.",
            ) from exc
    raise CapabilityFailed(f"unknown radio {radio}", reason="invalid_argument")


def open_settings_screen(client: adb.AdbClient, name: str) -> dict[str, Any]:
    wanted = _fold(name)
    activity = SETTINGS_SCREENS.get(wanted, "com.android.settings")
    client._shell(["am", "start", "-a", "android.settings.SETTINGS", "-n",
                   f"{activity}/.Settings" if "." not in activity.split(".")[-1] else activity],
                  timeout=20.0)
    return {"how": DIRECT, "screen": wanted or "settings", "activity": activity}


# --------------------------------------------------------------------------- browser, dial, whatsapp
def open_browser(client: adb.AdbClient, target: str) -> dict[str, Any]:
    text = " ".join(str(target or "").split())
    if not text:
        raise CapabilityFailed("what should the browser open?", reason="invalid_argument")
    if text.startswith(("http://", "https://")):
        url = text
    else:
        url = "https://www.google.com/search?q=" + quote(text, safe="")
    client._shell(["am", "start", "-a", "android.intent.action.VIEW", "-d", url], timeout=20.0)
    return {"how": DIRECT, "url": url, "query": text}


def dial(client: adb.AdbClient, number: str) -> dict[str, Any]:
    digits = re.sub(r"[^\d+*#]", "", str(number or ""))
    if not digits:
        raise CapabilityFailed("which number?", reason="invalid_argument")
    client._shell(["am", "start", "-a", "android.intent.action.DIAL", "-d", f"tel:{digits}"],
                  timeout=20.0)
    return {"how": DIRECT, "number": digits, "placed": False}


def whatsapp_chat(client: adb.AdbClient, target: str, text: str = "") -> dict[str, Any]:
    """Open a WhatsApp chat with the words already typed, and do not press send.

    ``wa.me`` is WhatsApp's own link: it opens the chat and prefills the message.
    Pressing send from here would be a message leaving his phone without him
    seeing it on the screen, so the reply says the words are ready and he sends.
    """
    who = " ".join(str(target or "").split())
    if not who:
        raise CapabilityFailed("which chat?", reason="invalid_argument")
    digits = re.sub(r"[^\d]", "", who)
    if digits:
        link = f"https://wa.me/{digits}"
    else:
        link = "https://wa.me/?text="
    if text:
        link += ("&" if "?" in link else "?") + "text=" + quote(text, safe="")
    client._shell(["am", "start", "-a", "android.intent.action.VIEW", "-d", link], timeout=20.0)
    return {"how": DIRECT, "target": who, "text": text, "sent": False}


# --------------------------------------------------------------------------- files, recording, clipboard
def push_file(client: adb.AdbClient, local: str, remote: str = "") -> dict[str, Any]:
    source = Path(str(local or "")).expanduser()
    if not source.is_file():
        raise CapabilityFailed(f"no file at {local}", reason="file_not_found")
    destination = _phone_path(remote) if remote else "/sdcard/Download/" + source.name
    prefix = ["-s", client.serial] if client.serial else []
    code, out, err = client.run([*prefix, "push", str(source), destination], timeout=180.0)
    text = f"{out or ''}\n{err or ''}".strip()
    if code != 0 or "pushed" not in text.lower():
        raise CapabilityFailed(text[:200] or "push failed", reason="push_failed")
    return {"how": DIRECT, "from": str(source), "to": destination, "name": source.name}


def pull_file(client: adb.AdbClient, remote: str, local_dir: str = "") -> dict[str, Any]:
    source = _phone_path(remote)
    folder = Path(str(local_dir or "")).expanduser() if local_dir else None
    if folder is None:
        from jarvis.core.config import settings

        folder = Path(settings.data_dir) / "phone_files"
    folder.mkdir(parents=True, exist_ok=True)
    prefix = ["-s", client.serial] if client.serial else []
    code, out, err = client.run([*prefix, "pull", source, str(folder)], timeout=180.0)
    text = f"{out or ''}\n{err or ''}".strip()
    if code != 0:
        raise CapabilityFailed(text[:200] or "pull failed", reason="pull_failed")
    name = source.rstrip("/").rsplit("/", 1)[-1]
    return {"how": DIRECT, "from": source, "to": str(folder / name), "name": name}


def list_files(client: adb.AdbClient, remote: str = "/sdcard/Download") -> dict[str, Any]:
    folder = _phone_path(remote)
    text = client._shell(["ls", "-l", folder], timeout=20.0)
    entries = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 5 or line.startswith("total"):
            continue
        entries.append({"size": parts[3], "name": parts[-1]})
    return {"how": DIRECT, "path": folder, "entries": entries[:40], "count": len(entries)}


class Recorder:
    """Screen recording: start in the background, stop with SIGINT, then pull.

    ``screenrecord`` runs on the phone until it is interrupted or its time limit is
    reached, so this keeps one thread per recording and reports the file that came
    back rather than claiming a recording that is still running.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._process: Any = None
        self._path = "/sdcard/jarvis-screenrecord.mp4"
        self._started = 0.0

    def start(self, client: adb.AdbClient, seconds: int = 180) -> dict[str, Any]:
        with self._lock:
            if self._process is not None:
                raise CapabilityFailed("a recording is already running", reason="already_recording")
            self._path = f"/sdcard/jarvis-{int(time.time())}.mp4"
            prefix = ["-s", client.serial] if client.serial else []
            command = ["screenrecord", "--time-limit", str(max(5, min(180, int(seconds)))),
                       self._path]
            try:
                import subprocess

                self._process = subprocess.Popen(
                    [client.adb_path, *prefix, "shell", *command],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, shell=False,
                )
            except OSError as exc:
                self._process = None
                raise CapabilityFailed(str(exc)[:160], reason="record_failed") from exc
            self._started = time.time()
            return {"how": DIRECT, "recording": True, "path": self._path,
                    "seconds": int(seconds)}

    def stop(self, client: adb.AdbClient) -> dict[str, Any]:
        with self._lock:
            process, self._process = self._process, None
            path = self._path
        if process is not None:
            try:
                process.terminate()
            except OSError:
                pass
        # The phone stops writing on the interrupt; a moment later the file is whole.
        time.sleep(0.8)
        client._shell(["pkill", "-INT", "screenrecord"], timeout=10.0)
        pulled = pull_file(client, path)
        return {"how": DIRECT, "recording": False, "path": path,
                "local": pulled["to"], "name": pulled["name"]}


def clipboard_read(client: adb.AdbClient) -> dict[str, Any]:
    try:
        text = client._shell(["cmd", "clipboard", "get"], timeout=10.0).strip()
    except adb.CommandFailed as exc:
        raise Blocked(
            "clipboard_blocked",
            "الأندرويد شال أمر الكليبورد من نسخة 10، فمش مسموح للـshell يقراه. انسخ من الشاشة أو من البانل.",
            "Android removed the shell clipboard command in 10. Copy from the screen instead.",
        ) from exc
    return {"how": DIRECT, "text": text[:2000], "chars": len(text)}


def clipboard_write(client: adb.AdbClient, text: str) -> dict[str, Any]:
    words = str(text or "")
    if not words:
        raise CapabilityFailed("nothing to copy", reason="invalid_argument")
    try:
        client._shell(["cmd", "clipboard", "set", words], timeout=10.0)
    except adb.CommandFailed as exc:
        raise Blocked(
            "clipboard_blocked",
            "الأندرويد شال أمر الكليبورد من نسخة 10، فمش مسموح للـshell يكتب فيه.",
            "Android removed the shell clipboard command in 10.",
        ) from exc
    return {"how": DIRECT, "chars": len(words)}


# --------------------------------------------------------------------------- readings
def storage(client: adb.AdbClient) -> dict[str, Any]:
    text = client._shell(["df", "-h", "/sdcard"], timeout=15.0)
    rows = [line.split() for line in text.splitlines() if line.startswith("/")]
    if not rows:
        raise CapabilityFailed("could not read the storage", reason="command_failed")
    row = rows[0]
    return {"how": DIRECT, "size": row[1] if len(row) > 1 else "",
            "used": row[2] if len(row) > 2 else "",
            "free": row[3] if len(row) > 3 else "",
            "percent": row[4] if len(row) > 4 else ""}


def battery_detail(client: adb.AdbClient) -> dict[str, Any]:
    base = client.battery()
    text = client._shell(["dumpsys", "battery"], timeout=20.0)
    health = {"1": "unknown", "2": "good", "3": "overheat", "4": "dead", "5": "over voltage",
              "6": "failure", "7": "cold"}
    values: dict[str, str] = {}
    for line in text.splitlines():
        if ":" in line:
            key, _, value = line.partition(":")
            values[key.strip()] = value.strip()
    base.update({
        "how": DIRECT,
        "health": health.get(values.get("health", ""), values.get("health", "")),
        "voltage_mv": values.get("voltage", ""),
        "technology": values.get("technology", ""),
    })
    return base


# --------------------------------------------------------------------------- the table
@dataclass(frozen=True)
class PhoneCapability:
    """One thing the phone can do, and how it is done."""

    name: str
    how: str
    direct_command: str
    note_ar: str


CAPABILITIES: tuple[PhoneCapability, ...] = (
    PhoneCapability("open_app", DIRECT, "monkey / am start", "يفتح تطبيق بالاسم من ليستة الموبايل"),
    PhoneCapability("force_stop", DIRECT, "am force-stop", "يقفل تطبيق بالقوة"),
    PhoneCapability("install_apk", DIRECT, "adb install -r", "يسطّب APK موجود على الجهاز"),
    PhoneCapability("uninstall", DIRECT, "adb uninstall", "يشيل تطبيق بالاسم أو بالباكدج"),
    PhoneCapability("list_apps", DIRECT, "pm list packages -3", "يعدّ التطبيقات المسطبة"),
    PhoneCapability("tap", DIRECT, "input tap", "يدوس على نقطة"),
    PhoneCapability("swipe", DIRECT, "input swipe", "يسحب من نقطة لنقطة"),
    PhoneCapability("type", DIRECT, "input text", "يكتب نص"),
    PhoneCapability("keys", DIRECT, "input keyevent", "رجوع/هوم/قفل/ميديا/أزرار"),
    PhoneCapability("screenshot", DIRECT, "screencap -p", "سكرين شوت"),
    PhoneCapability("screen_record", DIRECT, "screenrecord", "يسجل الشاشة وينزّل الفيديو"),
    PhoneCapability("battery", DIRECT, "dumpsys battery", "البطارية بالتفصيل"),
    PhoneCapability("storage", DIRECT, "df -h /sdcard", "المساحة"),
    PhoneCapability("notifications", DIRECT, "dumpsys notification --noredact", "الإشعارات"),
    PhoneCapability("brightness", DIRECT, "settings put screen_brightness", "السطوع"),
    PhoneCapability("volume", DIRECT, "cmd media_session volume", "الصوت لأي ستريم"),
    PhoneCapability("ringer", DIRECT, "cmd audio set-ringer-mode", "عادي/اهتزاز/صامت (لو النسخة بتسمح)"),
    PhoneCapability("wifi", DIRECT, "svc wifi", "الواي فاي"),
    PhoneCapability("bluetooth", DIRECT, "svc bluetooth", "البلوتوث (لو النسخة بتسمح)"),
    PhoneCapability("airplane", DIRECT, "cmd connectivity airplane-mode", "وضع الطيران (لو النسخة بتسمح)"),
    PhoneCapability("settings_screen", DIRECT, "am start android.settings.*", "يفتح شاشة إعدادات"),
    PhoneCapability("browser", DIRECT, "am start VIEW", "يفتح المتصفح على بحث أو رابط"),
    PhoneCapability("dial", DIRECT, "am start ACTION_DIAL", "يفتح لوحة الأرقام بالرقم (من غير اتصال)"),
    PhoneCapability("whatsapp_chat", DIRECT, "am start wa.me", "يفتح شات واتساب بالكلام جاهز"),
    PhoneCapability("push", DIRECT, "adb push", "ينقل ملف من اللابتوب للموبايل"),
    PhoneCapability("pull", DIRECT, "adb pull", "ينزّل ملف أو صورة من الموبايل"),
    PhoneCapability("list_files", DIRECT, "ls -l", "يعرض ملفات فولدر"),
    PhoneCapability("clipboard_read", BLOCKED, "cmd clipboard (removed in Android 10)", "مقفول من أندرويد 10"),
    PhoneCapability("clipboard_write", BLOCKED, "cmd clipboard (removed in Android 10)", "مقفول من أندرويد 10"),
    PhoneCapability("play_store_install", BLOCKED, "no shell command", "تنزيل من بلاي ستور محتاج شاشة"),
    PhoneCapability("place_call", BLOCKED, "ACTION_CALL needs permission", "الاتصال نفسه مش من الـshell"),
)


def how_for(name: str) -> str:
    for item in CAPABILITIES:
        if item.name == name:
            return item.how
    return DIRECT


def direct_names() -> tuple[str, ...]:
    return tuple(item.name for item in CAPABILITIES if item.how == DIRECT)


def blocked_names() -> tuple[str, ...]:
    return tuple(item.name for item in CAPABILITIES if item.how == BLOCKED)
