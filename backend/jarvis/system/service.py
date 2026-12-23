"""The tool-facing surface: four named capabilities, and the table that maps them.

The model never writes a command. It picks one of four tools and names a capability
from a fixed list with a typed value; this module turns that into the one function
that capability is, and refuses anything not in the table. That is what makes the
whole surface safe to expose: the words that reach a shell are all in this package,
written once, and a name the table does not know is a refusal, not a fallback.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from jarvis.core.config import settings
from jarvis.system import controls, power, status
from jarvis.system.controls import CAPABILITY_WORDS, Change
from jarvis.system.powershell import Shell

# The names he uses for the readings, mapped to the canonical ones. Both languages
# are here because he mixes them in one sentence.
STATUS_WORDS: dict[str, tuple[str, ...]] = {
    "battery": ("battery", "charge", "البطارية", "البطاريه", "الشحن", "شحن"),
    "wifi": ("wifi", "wi-fi", "network", "ssid", "الواي فاي", "النت", "الشبكة", "وايفاي"),
    "bluetooth": ("bluetooth", "البلوتوث", "بلوتوث"),
    "volume": ("volume", "sound", "الصوت", "صوت"),
    "brightness": ("brightness", "السطوع", "النور", "الاضاءة"),
    "disks": ("disks", "disk", "storage", "drives", "المساحة", "الهارد", "الدرايف"),
    "processes": ("processes", "process", "memory", "ram", "البروسيس", "الذاكرة", "رام"),
    "uptime": ("uptime", "وقت التشغيل", "شغال من امتى"),
    "user": ("user", "account", "المستخدم", "الحساب"),
    "resolution": ("resolution", "screen", "الدقة", "الشاشة"),
    "camera": ("camera", "webcam", "الكاميرا", "كاميرا"),
}

ALL_WORDS = ("all", "everything", "status", "الكل", "كل حاجة", "كل حاجه")

STATUS_TOOL = "system_status"
SET_TOOL = "system_set"
POWER_TOOL = "system_power"
KILL_TOOL = "system_kill"
SYSTEM_TOOLS: tuple[str, ...] = (STATUS_TOOL, SET_TOOL, POWER_TOOL, KILL_TOOL)


def _match(value: str, table: dict[str, tuple[str, ...]]) -> str:
    """The canonical name for what he said, or "" when nothing matches."""
    folded = " ".join(str(value or "").strip().lower().split())
    if not folded:
        return ""
    for canonical, words in table.items():
        for word in words:
            if folded == word or folded.startswith(f"{word} ") or folded.endswith(f" {word}"):
                return canonical
    for canonical, words in table.items():
        for word in words:
            if len(word) > 2 and word in folded:
                return canonical
    return ""


def reading_name(value: str) -> str:
    if " ".join(str(value or "").split()).lower() in ALL_WORDS:
        return "all"
    return _match(value, STATUS_WORDS)


def capability_name(value: str) -> str:
    return _match(value, CAPABILITY_WORDS)


def split_set_argument(argument: str) -> tuple[str, str]:
    """"volume 40" -> ("volume", "40"); "wifi off" -> ("wifi", "off")."""
    text = " ".join(str(argument or "").split())
    if not text:
        return "", ""
    parts = text.split(" ", 1)
    capability = capability_name(parts[0])
    if not capability:
        # "اقفل الشاشة" and "سلة المحذوفات" are two words for one capability.
        capability = capability_name(text)
        return capability, "" if capability else ""
    return capability, parts[1] if len(parts) > 1 else ""


def _folder() -> Path:
    return Path(settings.data_dir) / "documents"


def run_status(argument: str, shell: Shell | None = None) -> dict[str, Any]:
    shell = shell or Shell()
    wanted = reading_name(argument) or "all"
    if wanted == "all":
        readings = [status.read(name, shell) for name in ("battery", "wifi", "bluetooth", "volume",
                                                          "brightness", "disks", "uptime", "user",
                                                          "resolution")]
    else:
        readings = [status.read(wanted, shell)]
    if not readings:
        return {
            "status": "refused",
            "action": "system.status",
            "reason": "unknown_reading",
            "message": f"There is no reading called '{argument}'.",
            "detail": {},
        }
    missing = [reading for reading in readings if not reading.ok]
    return {
        "status": "ok",
        "action": "system.status",
        "reason": "",
        "message": "",
        "detail": {
            "readings": [reading.as_dict() for reading in readings],
            "unavailable": [reading.name for reading in missing],
            "names": status.STATUS_NAMES,
        },
    }


def run_set(argument: str, text: str = "", shell: Shell | None = None) -> dict[str, Any]:
    shell = shell or Shell()
    capability, value = split_set_argument(argument)
    if not capability:
        # The model may put the capability in the argument and the value in text.
        capability = capability_name(argument) or capability_name(text)
        value = "" if capability and capability_name(text) else (text or value)
    if not capability:
        return {
            "status": "refused",
            "action": "system.set",
            "reason": "unknown_capability",
            "message": f"There is no system capability called '{argument}'.",
            "detail": {"known": list(controls.SET_NAMES)},
        }
    change = controls.set_capability(capability, shell, value, folder=_folder())
    return _change_result("system.set", change)


def run_power(argument: str, shell: Shell | None = None) -> dict[str, Any]:
    shell = shell or Shell()
    wanted = " ".join(str(argument or "").split()).lower()
    action = ""
    for name, words in power.POWER_WORDS.items():
        if wanted == name or wanted in words:
            action = name
            break
    if not action:
        return {
            "status": "refused",
            "action": "system.power",
            "reason": "unknown_power_action",
            "message": f"There is no power action called '{argument}'.",
            "detail": {"known": list(power.POWER_NAMES)},
        }
    return _change_result("system.power", power.power_action(shell, action))


def run_kill(argument: str, shell: Shell | None = None) -> dict[str, Any]:
    shell = shell or Shell()
    if not str(argument or "").strip():
        return {
            "status": "refused",
            "action": "system.kill",
            "reason": "no_process",
            "message": "Tell me the name of the process.",
            "detail": {},
        }
    return _change_result("system.kill", power.kill_process(shell, argument))


def _change_result(action: str, change: Change) -> dict[str, Any]:
    status_name = "ok" if change.ok else ("refused" if change.reason and not change.actual else "failed")
    return {
        "status": status_name,
        "action": action,
        "reason": "" if change.ok else (change.reason or "failed"),
        "message": "" if change.ok else (change.reason or "That did not work."),
        "detail": change.as_dict(),
    }


def run_tool(tool: str, argument: str = "", text: str = "", shell: Shell | None = None) -> dict[str, Any]:
    """One of the four system tools, by name, with its typed argument."""
    if tool == STATUS_TOOL:
        return run_status(argument or text, shell)
    if tool == SET_TOOL:
        return run_set(argument, text, shell)
    if tool == POWER_TOOL:
        return run_power(argument or text, shell)
    if tool == KILL_TOOL:
        return run_kill(argument or text, shell)
    return {
        "status": "refused",
        "action": tool,
        "reason": "unknown_tool",
        "message": f"'{tool}' is not a system tool.",
        "detail": {},
    }
