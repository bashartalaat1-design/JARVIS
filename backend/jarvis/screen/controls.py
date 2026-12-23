"""Reading the foreground window's UI Automation tree, and matching a control by name.

``inspect_foreground_window`` is the read-only reader: it never clicks, types, or
reads edit-field values, and it is bounded in how many descendants it walks.

``find_control`` is the name lookup on top of it. He says "حفظ" and the button in
Word is called "حفظ" or "حفظ باسم"; the same request in English is "Save". The
matching is case- and diacritic-insensitive, and Arabic is normalised first
(tashkeel and tatweel removed, alef/ya/ta-marbuta folded), because the same word
is written several ways and a model transcribing his speech picks one of them.

Ranking is deliberately dull and predictable: an exact name beats a name that
starts with the words, which beats a name that contains them. Inside one quality,
an enabled and visible control wins, then the shorter name (the specific button,
not the panel around it), then the smaller one.
"""
from __future__ import annotations

import platform
import re
import unicodedata
from typing import Any, Iterable


class UIInspectionError(RuntimeError):
    pass


SAFE_CONTROL_TYPES = {
    "Button", "Text", "Hyperlink", "MenuItem", "TabItem",
    "CheckBox", "RadioButton", "ComboBox", "ListItem", "TreeItem",
    "Group", "Pane", "Window", "ToolBar", "MenuBar",
}

# How far down the tree one scan walks, and how many matches it returns. A whole
# ribbon can hold hundreds of elements; walking all of them on every request is
# slow and finds nothing the first two hundred did not.
MAX_SCAN_CONTROLS = 200
DEFAULT_SCAN_CONTROLS = 80
MAX_MATCHES = 8
MAX_QUERY_CHARS = 120

# Arabic tashkeel, Quranic marks, superscript alef and the tatweel that is used
# as decoration inside words. None of them change which button is meant.
_ARABIC_MARKS = re.compile(r"[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed\u0640]")
_INVISIBLE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")
_SPACES = re.compile(r"\s+")

_ALEF = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ٲ": "ا", "ٳ": "ا"})
_YA = str.maketrans({"ى": "ي", "ئ": "ي", "ؤ": "و"})
_TA_MARBUTA = str.maketrans({"ة": "ه"})

QUALITY_EXACT = "exact"
QUALITY_PREFIX = "prefix"
QUALITY_CONTAINS = "contains"
QUALITY_RANK = {QUALITY_EXACT: 0, QUALITY_PREFIX: 1, QUALITY_CONTAINS: 2}


def normalize_label(text: str) -> str:
    """The form two labels are compared in: no case, no accents, no Arabic marks.

    NFKD plus the combining filter folds Latin accents (é → e) and drops the
    hamza that decomposition puts on an alef; the explicit tables then fold the
    Arabic letters that are written interchangeably (أ إ آ → ا, ى ئ → ي, ة → ه).
    """
    value = unicodedata.normalize("NFKD", str(text or ""))
    value = "".join(character for character in value if not unicodedata.combining(character))
    value = _ARABIC_MARKS.sub("", value)
    value = _INVISIBLE.sub("", value)
    value = value.casefold()
    value = value.translate(_ALEF).translate(_YA).translate(_TA_MARBUTA)
    # Windows menus mark the accelerator with an ampersand ("&Save"); the letter
    # is part of the name, the ampersand is not. A trailing ellipsis means "opens
    # a dialog" and is not part of what he says either.
    value = value.replace("&", "")
    value = value.replace("…", " ").replace("...", " ")
    value = re.sub(r"[«»\"“”'`]", " ", value)
    value = _SPACES.sub(" ", value).strip(" .:،;-_")
    return value


def match_quality(query: str, name: str) -> str | None:
    """How well one control name answers the query: exact, prefix, contains, or None."""
    wanted = normalize_label(query)
    candidate = normalize_label(name)
    if not wanted or not candidate:
        return None
    if candidate == wanted:
        return QUALITY_EXACT
    if candidate.startswith(wanted):
        return QUALITY_PREFIX
    if wanted in candidate:
        return QUALITY_CONTAINS
    return None


def _area(control: dict[str, Any]) -> int:
    bounds = control.get("bounds") or {}
    try:
        width = int(bounds.get("right", 0)) - int(bounds.get("left", 0))
        height = int(bounds.get("bottom", 0)) - int(bounds.get("top", 0))
    except (TypeError, ValueError):
        return 0
    return max(0, width) * max(0, height)


def rank_controls(controls: Iterable[dict[str, Any]], query: str, limit: int = MAX_MATCHES) -> list[dict[str, Any]]:
    """The controls whose name matches ``query``, best first.

    Pure: it takes the control dicts ``inspect_foreground_window`` produces, so
    the ranking is tested without a desktop. Each match keeps the control's own
    fields and adds ``quality`` (exact / prefix / contains) and ``score`` (0 is
    the best possible: exact, enabled, visible).
    """
    wanted = str(query or "")[:MAX_QUERY_CHARS]
    matches: list[dict[str, Any]] = []
    for control in controls:
        if not isinstance(control, dict):
            continue
        quality = match_quality(wanted, str(control.get("name") or ""))
        if quality is None:
            continue
        enabled = bool(control.get("enabled", True))
        visible = bool(control.get("visible", True))
        score = (
            QUALITY_RANK[quality],
            0 if enabled else 1,
            0 if visible else 1,
            len(str(control.get("name") or "")),
            _area(control),
        )
        matches.append({**control, "quality": quality, "score": score})
    matches.sort(key=lambda item: item["score"])
    bounded = max(1, min(int(limit or MAX_MATCHES), MAX_MATCHES))
    return matches[:bounded]


def inspect_foreground_window(limit: int = DEFAULT_SCAN_CONTROLS) -> dict[str, object]:
    """Return bounded UI metadata; never clicks, types, or reads edit-field values."""
    if platform.system() != "Windows":
        raise UIInspectionError("UI inspection is supported on Windows only.")
    import pythoncom

    pythoncom.CoInitialize()
    try:
        hwnd = int(_user32().GetForegroundWindow())
        if not hwnd:
            raise UIInspectionError("There is no active foreground window.")
        from pywinauto import Desktop

        window = Desktop(backend="uia").window(handle=hwnd).wrapper_object()
        info = window.element_info
        title = str(info.name or "")[:200]
        process_id = int(info.process_id or 0)
        rect = window.rectangle()
        window_bounds = {
            "left": int(rect.left), "top": int(rect.top),
            "right": int(rect.right), "bottom": int(rect.bottom),
        }
        controls = []
        for item in window.descendants()[: max(1, min(int(limit or DEFAULT_SCAN_CONTROLS), MAX_SCAN_CONTROLS))]:
            try:
                element = item.element_info
                control_type = str(element.control_type or "Unknown")
                if control_type not in SAFE_CONTROL_TYPES:
                    continue
                rect = item.rectangle()
                controls.append({
                    "control_type": control_type,
                    "name": str(element.name or "")[:160],
                    "automation_id": str(element.automation_id or "")[:100],
                    "enabled": bool(element.enabled),
                    "visible": bool(element.visible),
                    "bounds": {
                        "left": int(rect.left), "top": int(rect.top),
                        "right": int(rect.right), "bottom": int(rect.bottom),
                    },
                })
            except Exception:
                continue
        return {
            "status": "ok",
            "window": {
                "title": title,
                "process_id": process_id,
                "window_handle": hwnd,
                "bounds": window_bounds,
            },
            "controls": controls,
            "count": len(controls),
            "read_only": True,
            "values_excluded": True,
            "on_demand": True,
        }
    except UIInspectionError:
        raise
    except Exception as exc:
        raise UIInspectionError(
            f"Windows UI Automation failed ({type(exc).__name__})."
        ) from exc
    finally:
        pythoncom.CoUninitialize()


def find_control(text: str, limit: int = MAX_MATCHES, scan_limit: int = 160) -> dict[str, object]:
    """Match the controls of the window in front against the name he said.

    Returns the ranked matches with the window they came from. An empty match list
    is an ordinary answer, not an error: the caller falls back to OCR on it.
    """
    wanted = str(text or "").strip()[:MAX_QUERY_CHARS]
    if not wanted:
        raise UIInspectionError("There is no control name to look for.")
    inspection = inspect_foreground_window(limit=scan_limit)
    matches = rank_controls(inspection.get("controls") or [], wanted, limit=limit)
    return {
        "status": "ok",
        "source": "uia",
        "query": wanted,
        "window": inspection.get("window") or {},
        "window_title": str((inspection.get("window") or {}).get("title") or ""),
        "matches": matches,
        "count": len(matches),
        "scanned": int(inspection.get("count") or 0),
    }


def _user32():
    from ctypes import windll

    return windll.user32
