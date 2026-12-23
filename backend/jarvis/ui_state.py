"""The screen as a value, so a sentence can change it.

Every panel is a manual control; chat is the surface he actually uses. A pure UI
action - open the studio, switch its mode, turn the hand control on, change the
theme, show the cards - is a small piece of state the frontend reads, so the
sentence has an effect whether or not the panel is open.
"""
from __future__ import annotations

import threading
from typing import Any

_LOCK = threading.Lock()
STATE: dict[str, Any] = {
    "studio_open": False,
    "studio_mode": "",
    "hand_control": False,
    "voice_on": True,
    "theme": "normal",
    "brain_open": False,
    "show_cards": False,
    "revision": 0,
}

# The value a phrase sets, per view. Anything outside this table is a refusal: the
# model may name a view, never invent one.
VIEWS: dict[str, dict[str, Any]] = {
    "studio": {"studio_open": True},
    "studio_close": {"studio_open": False},
    "chemistry": {"studio_open": True, "studio_mode": "chemistry"},
    "physics": {"studio_open": True, "studio_mode": "physics"},
    "geometry": {"studio_open": True, "studio_mode": "geometry"},
    "build": {"studio_open": True, "studio_mode": "build"},
    "hand_on": {"hand_control": True},
    "hand_off": {"hand_control": False},
    "voice_on": {"voice_on": True},
    "voice_off": {"voice_on": False},
    "mute": {"voice_on": False},
    "theme_iron": {"theme": "iron"},
    "theme_normal": {"theme": "normal"},
    "brain": {"brain_open": True},
    "brain_close": {"brain_open": False},
    "cards": {"show_cards": True},
}

AR: dict[str, str] = {
    "studio": "فتحت الاستوديو.",
    "studio_close": "قفلت الاستوديو.",
    "chemistry": "وضع الكيمياء.",
    "physics": "وضع الفيزياء.",
    "geometry": "وضع الهندسة.",
    "build": "وضع البناء.",
    "hand_on": "شغّلت التحكم بالإيد.",
    "hand_off": "قفلت التحكم بالإيد.",
    "voice_on": "الصوت شغال.",
    "voice_off": "قفلت الصوت.",
    "mute": "سكتّ الصوت.",
    "theme_iron": "ثيم الحديد.",
    "theme_normal": "رجعت للوضع العادي.",
    "brain": "فتحت خريطة الدماغ.",
    "brain_close": "قفلت خريطة الدماغ.",
    "cards": "النتايج بقت كروت.",
}
EN: dict[str, str] = {
    "studio": "Studio open.",
    "studio_close": "Studio closed.",
    "chemistry": "Chemistry mode.",
    "physics": "Physics mode.",
    "geometry": "Geometry mode.",
    "build": "Build mode.",
    "hand_on": "Hand control on.",
    "hand_off": "Hand control off.",
    "voice_on": "Voice on.",
    "voice_off": "Voice off.",
    "mute": "Muted.",
    "theme_iron": "Iron theme.",
    "theme_normal": "Normal theme.",
    "brain": "Brain view open.",
    "brain_close": "Brain view closed.",
    "cards": "Results as cards.",
}


def normalise(text: str) -> str:
    """A view name from the model: the Arabic word, or the key itself."""
    clean = str(text or "").strip().lower()
    aliases = {
        "استوديو": "studio", "الاستوديو": "studio", "studio": "studio",
        "كيمياء": "chemistry", "الكيمياء": "chemistry", "chemistry": "chemistry",
        "فيزياء": "physics", "الفيزياء": "physics", "physics": "physics",
        "هندسة": "geometry", "الهندسة": "geometry", "geometry": "geometry",
        "بناء": "build", "البناء": "build", "build": "build",
        "يد": "hand_on", "الإيد": "hand_on", "hand": "hand_on",
        "صوت": "voice_on", "الصوت": "voice_on", "voice": "voice_on",
        "اسكت": "mute", "mute": "mute",
        "الحديد": "theme_iron", "iron": "theme_iron",
        "عادي": "theme_normal", "normal": "theme_normal",
        "دماغ": "brain", "الدماغ": "brain", "brain": "brain",
        "كروت": "cards", "cards": "cards",
    }
    return aliases.get(clean, clean if clean in VIEWS else "")


def apply(view: str) -> dict[str, Any]:
    """Set the view, and bump a revision so the page knows to re-read."""
    key = normalise(view)
    if not key:
        return {"ok": False, "view": view}
    with _LOCK:
        STATE.update(VIEWS[key])
        STATE["revision"] = int(STATE.get("revision") or 0) + 1
        snapshot = dict(STATE)
    return {"ok": True, "view": key, "state": snapshot, "line_ar": AR.get(key, ""), "line_en": EN.get(key, "")}


def snapshot() -> dict[str, Any]:
    with _LOCK:
        return dict(STATE)
