"""Real keyboard and mouse control for Windows, through ctypes SendInput.

``clicker.py`` can only press one navigation button after a confirmation, because
it was built to prove a safe path before anything could type. This module is the
actual input layer: it types text (Arabic included), presses key combinations,
clicks a point, scrolls, and drags. Nothing here goes through a shell, a
PowerShell window, or a clipboard: every event is a Windows input event sent by
this process, so it lands in whatever window has focus, the same way a keyboard
and a mouse would.

Two kinds of guard live here, neither of which asks the user anything:

* the secure desktop (a UAC prompt, the lock screen, the Ctrl+Alt+Del screen) has
  no normal foreground window and its own input desktop, so typing into it would
  either do nothing or land in a password box. JARVIS refuses there and says so.
* a focused password field is refused for typing and clicking. A click can focus
  the field, but the characters themselves are the user's to type.

Every coordinate is bounded to the virtual screen before anything is sent, text
length is capped, and every action is written to the audit log with the window
title and the character count, never the text itself.

The process is made per-monitor DPI aware on the first input action, so a
coordinate read from a screenshot is the same coordinate the pointer uses on a
125% or 150% display.

The module is importable on any platform so the parsing, the bounds and the
wording can be tested anywhere; the Windows calls are only made when an action
actually runs on Windows.
"""
from __future__ import annotations

import ctypes
import platform
import re
import time
from typing import Any

from jarvis.security.permissions import decide

# --------------------------------------------------------------------------- limits

MAX_TEXT_LENGTH = 2000
MAX_KEYS_PER_COMBO = 4
MAX_SCROLL_NOTCHES = 40
MAX_CLICKS = 3
MAX_DRAG_STEPS = 60
KEY_HOLD_SECONDS = 0.012
TYPE_BATCH = 200
DRAG_STEP_SECONDS = 0.012

# --------------------------------------------------------------------------- actions

ACTION_TYPE = "input.type"
ACTION_KEYS = "input.keys"
ACTION_CLICK = "input.click"
ACTION_SCROLL = "input.scroll"
ACTION_DRAG = "input.drag"
ACTION_POINTER = "input.pointer"

INPUT_ACTIONS = (
    ACTION_TYPE,
    ACTION_KEYS,
    ACTION_CLICK,
    ACTION_SCROLL,
    ACTION_DRAG,
    ACTION_POINTER,
)

# Chat tool name -> the primitive it runs. One table so the tool list in
# ``intelligence/assistant.py``, the dispatch in ``main.py`` and this module
# cannot drift apart.
TOOL_ACTIONS: dict[str, str] = {
    "type_text": ACTION_TYPE,
    "press_keys": ACTION_KEYS,
    "click_at": ACTION_CLICK,
    "scroll": ACTION_SCROLL,
    "drag": ACTION_DRAG,
    "cursor_position": ACTION_POINTER,
}

# --------------------------------------------------------------------------- Win32

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800

WHEEL_DELTA = 120

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

DESKTOP_READOBJECTS = 0x0001
DESKTOP_SWITCHDESKTOP = 0x0100
UOI_NAME = 2

UIA_IS_PASSWORD_PROPERTY_ID = 30022

# The desktop Windows switches to for UAC and for the lock screen. Input sent
# there belongs to the system, not to JARVIS's user session.
SECURE_DESKTOP_NAMES = {"winlogon", "secure desktop", "screensaver"}

BUTTONS: dict[str, tuple[int, int]] = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_int32), ("y", ctypes.c_int32)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_int32),
        ("dy", ctypes.c_int32),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_uint16),
        ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_uint32),
        ("wParamL", ctypes.c_uint16),
        ("wParamH", ctypes.c_uint16),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_uint32), ("u", _INPUTUNION)]


class InputUnavailable(RuntimeError):
    """Windows input cannot be sent from this process at all."""


class InvalidInput(ValueError):
    """An argument the model produced cannot be turned into an input event."""


def _windll():
    """ctypes.windll, or None off Windows (it does not exist there)."""
    return getattr(ctypes, "windll", None)


def platform_supported() -> bool:
    return platform.system() == "Windows" and _windll() is not None


def _user32():
    windll = _windll()
    if platform.system() != "Windows" or windll is None:
        raise InputUnavailable("Keyboard and mouse control needs Windows.")
    return windll.user32


_DPI_READY = False


def _ensure_dpi_awareness() -> None:
    """Physical pixels everywhere, once per process, best effort.

    Without this, Windows scales the coordinates a scaled display reports, and a
    click read off a screenshot lands where the picture said it would not. Every
    failure here is ignored: the input still works, it is only less exact.
    """
    global _DPI_READY
    if _DPI_READY:
        return
    _DPI_READY = True
    windll = _windll()
    if windll is None:
        return
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 is (HANDLE)-4.
        windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass


# --------------------------------------------------------------------------- key names

MODIFIER_KEYS: dict[str, int] = {
    "ctrl": 0x11,
    "control": 0x11,
    "shift": 0x10,
    "alt": 0x12,
    "win": 0x5B,
    "windows": 0x5B,
    "super": 0x5B,
    "cmd": 0x5B,
}

NAMED_KEYS: dict[str, int] = {
    "enter": 0x0D,
    "return": 0x0D,
    "tab": 0x09,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "spacebar": 0x20,
    "backspace": 0x08,
    "back": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "insert": 0x2D,
    "ins": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pgup": 0x21,
    "prior": 0x21,
    "pagedown": 0x22,
    "pgdn": 0x22,
    "next": 0x22,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "capslock": 0x14,
    "numlock": 0x90,
    "scrolllock": 0x91,
    "printscreen": 0x2C,
    "prtsc": 0x2C,
    "pause": 0x13,
    "apps": 0x5D,
    "menu": 0x5D,
    "plus": 0xBB,
    "equal": 0xBB,
    "minus": 0xBD,
    "comma": 0xBC,
    "period": 0xBE,
    "dot": 0xBE,
    "slash": 0xBF,
    "backslash": 0xDC,
    "semicolon": 0xBA,
    "quote": 0xDE,
    "apostrophe": 0xDE,
    "backtick": 0xC0,
    "grave": 0xC0,
    "bracketleft": 0xDB,
    "bracketright": 0xDD,
}

# Keys Windows treats as extended; without the flag the wrong key arrives.
EXTENDED_KEYS = {
    0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28,
    0x2D, 0x2E, 0x2C, 0x5B, 0x5D, 0x90,
}

_NUMBER = re.compile(r"-?\d+")
_DOWN_WORDS = ("down", "under", "below", "تحت", "لتحت", "أسفل", "اسفل", "نزل")
_UP_WORDS = ("up", "above", "فوق", "لفوق", "أعلى", "اعلى", "طلع")


def numbers_in(raw: Any) -> list[int]:
    return [int(match) for match in _NUMBER.findall(str(raw or ""))]


def parse_point(raw: Any) -> tuple[int, int] | None:
    """"120,450" (or "(120, 450)") as a point. Anything else is rejected.

    A guessed click can land on any button on the screen, so an ambiguous
    argument is a refusal, never a best effort.
    """
    values = numbers_in(raw)
    if len(values) != 2:
        return None
    x, y = values
    if abs(x) > 100_000 or abs(y) > 100_000:
        return None
    return x, y


def parse_rect(raw: Any) -> tuple[int, int, int, int] | None:
    """"x1,y1,x2,y2" as a drag path. Four numbers, exactly."""
    values = numbers_in(raw)
    if len(values) != 4:
        return None
    if any(abs(value) > 100_000 for value in values):
        return None
    return values[0], values[1], values[2], values[3]


def parse_scroll(raw: Any) -> int | None:
    """Notches to scroll: positive is up, negative is down. None when unclear."""
    text = str(raw or "").strip().casefold()
    values = numbers_in(text)
    if len(values) > 1:
        return None
    amount = values[0] if values else 1
    magnitude = min(abs(amount) if amount else 1, MAX_SCROLL_NOTCHES)
    if any(word in text for word in _DOWN_WORDS):
        return -magnitude
    if any(word in text for word in _UP_WORDS):
        return magnitude
    if amount < 0 or "-" in text:
        return -magnitude
    return magnitude


def key_code(name: str) -> int:
    """Virtual-key code for one key name. Raises InvalidInput when unknown."""
    token = str(name or "").strip().casefold().replace(" ", "")
    if not token:
        raise InvalidInput("empty key name")
    if token in MODIFIER_KEYS:
        return MODIFIER_KEYS[token]
    if token in NAMED_KEYS:
        return NAMED_KEYS[token]
    if len(token) == 1 and ("a" <= token <= "z" or "0" <= token <= "9"):
        return ord(token.upper())
    if token.startswith("f") and token[1:].isdigit():
        number = int(token[1:])
        if 1 <= number <= 24:
            return 0x70 + number - 1
    raise InvalidInput(f"unknown key: {token[:20]}")


def normalize_combo(raw: Any) -> tuple[int, ...]:
    """"ctrl+shift+esc" as virtual-key codes, in the order they are pressed."""
    text = str(raw or "").strip()
    if not text:
        raise InvalidInput("no key combination given")
    tokens = [token for token in re.split(r"[+,]", text) if token.strip()]
    if not tokens:
        raise InvalidInput("no key combination given")
    if len(tokens) > MAX_KEYS_PER_COMBO:
        raise InvalidInput(f"more than {MAX_KEYS_PER_COMBO} keys in one combination")
    return tuple(key_code(token) for token in tokens)


def combo_label(codes: tuple[int, ...]) -> str:
    """A readable "ctrl+s" for the reply and the audit log."""
    reverse: dict[int, str] = {}
    for name, code in {**MODIFIER_KEYS, **NAMED_KEYS}.items():
        reverse.setdefault(code, name)
    labels = []
    for code in codes:
        if 0x41 <= code <= 0x5A:
            labels.append(chr(code).lower())
        elif 0x30 <= code <= 0x39:
            labels.append(chr(code))
        elif 0x70 <= code <= 0x87:
            labels.append(f"f{code - 0x70 + 1}")
        else:
            labels.append(reverse.get(code, f"0x{code:02x}"))
    return "+".join(labels)


# --------------------------------------------------------------------------- results

def ok_result(action: str, window_title: str, detail: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": "ok",
        "action": action,
        "window_title": window_title,
        "reason": "",
        "message": "",
        "detail": detail,
    }


def refused_result(
    action: str,
    reason: str,
    message: str,
    *,
    window_title: str = "",
    detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "status": "refused",
        "action": action,
        "window_title": window_title,
        "reason": reason,
        "message": message,
        "detail": detail or {},
    }


def failed_result(
    action: str,
    reason: str,
    message: str,
    *,
    window_title: str = "",
    detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "status": "failed",
        "action": action,
        "window_title": window_title,
        "reason": reason,
        "message": message,
        "detail": detail or {},
    }


_BUTTON_AR = {"left": "كليك شمال", "right": "كليك يمين", "middle": "كليك بالنص"}
_BUTTON_EN = {"left": "left click", "right": "right click", "middle": "middle click"}

_HINTS = {
    ACTION_CLICK: "120,450",
    ACTION_KEYS: "ctrl+s",
    ACTION_SCROLL: "-3",
    ACTION_DRAG: "100,200,400,600",
    ACTION_TYPE: "اكتب النص بعد الأمر",
}


def describe_input(result: dict[str, Any], *, arabic: bool = True) -> str:
    """The one sentence JARVIS says after an input action. Written by code."""
    action = str(result.get("action") or "")
    status = str(result.get("status") or "")
    reason = str(result.get("reason") or "")
    detail = dict(result.get("detail") or {})
    title = str(result.get("window_title") or "").strip()
    where_ar = f" في «{title}»" if title else ""
    where_en = f' in "{title}"' if title else ""

    if status == "ok":
        if action == ACTION_TYPE:
            chars = int(detail.get("chars") or 0)
            return (f"كتبت {chars} حرف{where_ar}." if arabic else f"Typed {chars} characters{where_en}.")
        if action == ACTION_KEYS:
            combo = str(detail.get("combo") or "")
            return (f"دست {combo}." if arabic else f"Pressed {combo}.")
        if action == ACTION_CLICK:
            point = (detail.get("x"), detail.get("y"))
            button = _BUTTON_AR.get(str(detail.get("button")), "كليك") if arabic else _BUTTON_EN.get(
                str(detail.get("button")), "click"
            )
            count = int(detail.get("clicks") or 1)
            if arabic:
                times = "مرة" if count == 1 else f"{count} مرات"
                return f"دوست {button} {times} على ({point[0]}, {point[1]}){where_ar}."
            times = "once" if count == 1 else f"{count} times"
            return f"Clicked {button} {times} at ({point[0]}, {point[1]}){where_en}."
        if action == ACTION_SCROLL:
            notches = int(detail.get("notches") or 0)
            if arabic:
                direction = "لفوق" if notches > 0 else "لتحت"
                return f"عملت سكرول {direction} {abs(notches)} نوتش{where_ar}."
            direction = "up" if notches > 0 else "down"
            return f"Scrolled {direction} {abs(notches)} notches{where_en}."
        if action == ACTION_DRAG:
            return (
                f"سحبت من ({detail.get('x1')}, {detail.get('y1')}) لـ ({detail.get('x2')}, {detail.get('y2')})."
                if arabic
                else f"Dragged from ({detail.get('x1')}, {detail.get('y1')}) to ({detail.get('x2')}, {detail.get('y2')})."
            )
        if action == ACTION_POINTER:
            if arabic:
                return (
                    f"المؤشر عند ({detail.get('x')}, {detail.get('y')}). الشاشة {detail.get('width')}×{detail.get('height')} "
                    f"وبتبدأ من ({detail.get('left')}, {detail.get('top')})."
                )
            return (
                f"Pointer at ({detail.get('x')}, {detail.get('y')}). Screen is {detail.get('width')}x{detail.get('height')} "
                f"starting at ({detail.get('left')}, {detail.get('top')})."
            )
        return "تم." if arabic else "Done."

    if status == "refused":
        if reason == "secure_desktop":
            return (
                "مش هقدر أتحكم دلوقتي: اللي قدامي شاشة ويندوز الآمنة (UAC أو شاشة القفل). "
                "اقفلها وأنا أنفذ على طول."
                if arabic
                else "I cannot act right now: the secure desktop (UAC or the lock screen) is in front. "
                "Close it and I will do it immediately."
            )
        if reason == "password_field":
            return (
                "مش هكتب ولا هدوس في خانة كلمة سر. اكتبها انت، وبعدها أكمل أنا."
                if arabic
                else "I will not type or click in a password field. Type it yourself and I will continue after that."
            )
        if reason == "out_of_bounds":
            return (
                f"الإحداثيات دي برة الشاشة. الشاشة من ({detail.get('left')}, {detail.get('top')}) "
                f"لـ ({detail.get('right')}, {detail.get('bottom')})."
                if arabic
                else f"Those coordinates are off the screen. The screen runs from ({detail.get('left')}, "
                f"{detail.get('top')}) to ({detail.get('right')}, {detail.get('bottom')})."
            )
        if reason == "too_long":
            return (
                f"النص أطول من الحد ({MAX_TEXT_LENGTH} حرف). قسمه وأنا أكتبه على مرتين."
                if arabic
                else f"The text is over the {MAX_TEXT_LENGTH} character limit. Split it and I will type it in two goes."
            )
        if reason == "invalid_argument":
            hint = _HINTS.get(action, "")
            return (
                f"مش فاهم الأمر ده كفاية. اكتبه بالشكل ده: {hint}."
                if arabic
                else f"I did not get that argument. Give it like this: {hint}."
            )
        if reason in {"not_windows", "unavailable"}:
            return (
                "التحكم في الكيبورد والماوس شغال على ويندوز بس."
                if arabic
                else "Keyboard and mouse control only runs on Windows."
            )
        if reason == "permission_denied":
            return (
                "الإجراء ده ممنوع عندي، ومش بعمله."
                if arabic
                else "That action is in my never tier, so I do not do it."
            )
        if reason == "unknown_tool":
            return ("الأداة دي مش موجودة عندي." if arabic else "I do not have that input tool.")
        return ("مش هعمل ده." if arabic else "I will not do that.")

    if status == "failed":
        code = detail.get("error")
        suffix = f" (كود {code})" if arabic and code else (f" (error {code})" if code else "")
        return (
            f"ويندوز رفض يبعت الضغطات{suffix}. جرّب تاني."
            if arabic
            else f"Windows did not accept the input events{suffix}. Try again."
        )

    return "مش عارف أقول إيه حصل." if arabic else "I cannot say what happened."


# --------------------------------------------------------------------------- probes

def _last_error() -> int:
    windll = _windll()
    if windll is None:
        return 0
    try:
        return int(windll.kernel32.GetLastError())
    except Exception:
        return 0


def focused_element_is_password() -> bool | None:
    """Whether the focused control is a password box, or None when unreadable.

    UI Automation reports this for standard edits, browsers and most native
    toolkits. When the probe cannot answer, the caller lets the action through:
    a probe that is merely slow must not disable the keyboard for the user.
    """
    try:
        import pythoncom
        from pywinauto.uia_defines import IUIA
    except Exception:
        return None
    try:
        pythoncom.CoInitialize()
    except Exception:
        return None
    try:
        element = IUIA().iuia.GetFocusedElement()
        if element is None:
            return None
        return bool(element.GetCurrentPropertyValue(UIA_IS_PASSWORD_PROPERTY_ID))
    except Exception:
        return None
    finally:
        try:
            pythoncom.CoUninitialize()
        except Exception:
            pass


def list_windows() -> list[tuple[int, str]]:
    """Top-level visible windows as (handle, title). Empty off Windows."""
    if platform.system() != "Windows":
        return []
    from ctypes import wintypes

    user32 = _user32()
    found: list[tuple[int, str]] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def _visit(hwnd, _lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = int(user32.GetWindowTextLengthW(hwnd))
            if length <= 0:
                return True
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            title = buffer.value.strip()
            if title:
                found.append((int(hwnd), title))
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(_visit, 0)
    except Exception:
        return []
    return found


def find_window(pattern: str) -> tuple[int, str] | None:
    """The first open window whose title contains the pattern."""
    needle = str(pattern or "").strip().casefold()
    if not needle:
        return None
    for hwnd, title in list_windows():
        if needle in title.casefold():
            return hwnd, title
    return None


def focus_window(hwnd: int) -> bool:
    """Bring a window to the front and put the keyboard in it."""
    if platform.system() != "Windows":
        return False
    user32 = _user32()
    try:
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.keybd_event(0x12, 0, 0, 0)  # ALT down releases the foreground lock
        user32.keybd_event(0x12, 0, 2, 0)  # ALT up
        foreground = int(user32.GetForegroundWindow() or 0)
        current = int(ctypes.windll.kernel32.GetCurrentThreadId())
        other = int(user32.GetWindowThreadProcessId(foreground, None)) if foreground else 0
        attached = False
        if other and other != current:
            attached = bool(user32.AttachThreadInput(other, current, True))
        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            user32.SetFocus(hwnd)
        finally:
            if attached:
                try:
                    user32.AttachThreadInput(other, current, False)
                except Exception:
                    pass
        time.sleep(0.35)
        return int(user32.GetForegroundWindow() or 0) == int(hwnd)
    except Exception:
        return False


class InputController:
    """The six input primitives, each one guarded, bounded and audited."""

    def __init__(self, audit: Any = None, *, key_delay: float = KEY_HOLD_SECONDS, dpi_aware: bool = True):
        self.audit = audit
        self.key_delay = max(0.0, float(key_delay))
        self.dpi_aware = bool(dpi_aware)

    # -- primitives -------------------------------------------------------
    def type_text(self, text: str, window: str | None = None) -> dict[str, Any]:
        if window:
            target = find_window(window)
            if target is None:
                return self._finish(
                    refused_result(
                        ACTION_TYPE,
                        "no_window",
                        f'No open window matches "{str(window)[:40]}".',
                        detail={"window": str(window)[:60]},
                    )
                )
            if not focus_window(target[0]):
                return self._finish(
                    refused_result(
                        ACTION_TYPE,
                        "no_focus",
                        f'Could not bring "{target[1][:60]}" to the front.',
                        detail={"window": target[1][:80]},
                    )
                )
        blocked = self._guard(ACTION_TYPE, needs_focus=True)
        if blocked is not None:
            return blocked
        body = str(text if text is not None else "")
        if not body.strip():
            return self._finish(
                refused_result(ACTION_TYPE, "invalid_argument", "There is no text to type.")
            )
        if len(body) > MAX_TEXT_LENGTH:
            return self._finish(
                refused_result(
                    ACTION_TYPE,
                    "too_long",
                    f"The text is over the {MAX_TEXT_LENGTH} character limit.",
                    detail={"chars": len(body), "limit": MAX_TEXT_LENGTH},
                )
            )
        title = self._window_title()
        events: list[INPUT] = []
        for character in body.replace("\r\n", "\n").replace("\r", "\n"):
            if character == "\n":
                events.extend([self._key_event(0x0D), self._key_event(0x0D, up=True)])
                continue
            if character == "\t":
                events.extend([self._key_event(0x09), self._key_event(0x09, up=True)])
                continue
            encoded = character.encode("utf-16-le", errors="replace")
            for index in range(0, len(encoded), 2):
                unit = int.from_bytes(encoded[index:index + 2], "little")
                events.extend([self._unicode_event(unit), self._unicode_event(unit, up=True)])
        try:
            for start in range(0, len(events), TYPE_BATCH):
                self._send(events[start:start + TYPE_BATCH])
                time.sleep(self.key_delay)
        except InputUnavailable as exc:
            return self._finish(
                failed_result(ACTION_TYPE, "unavailable", str(exc), window_title=title,
                              detail={"error": _last_error(), "window_title": title})
            )
        return self._finish(
            ok_result(
                ACTION_TYPE,
                title,
                {"chars": len(body), "window_title": title, "newlines": body.count("\n")},
            )
        )

    def press_keys(self, combo: str) -> dict[str, Any]:
        blocked = self._guard(ACTION_KEYS)
        if blocked is not None:
            return blocked
        try:
            codes = normalize_combo(combo)
        except InvalidInput as exc:
            return self._finish(
                refused_result(ACTION_KEYS, "invalid_argument", str(exc), detail={"combo": str(combo)[:40]})
            )
        title = self._window_title()
        label = combo_label(codes)
        events = [self._key_event(code) for code in codes]
        events.extend(self._key_event(code, up=True) for code in reversed(codes))
        try:
            self._send(events)
        except InputUnavailable as exc:
            return self._finish(
                failed_result(ACTION_KEYS, "unavailable", str(exc), window_title=title,
                              detail={"combo": label, "error": _last_error(), "window_title": title})
            )
        return self._finish(ok_result(ACTION_KEYS, title, {"combo": label, "keys": len(codes), "window_title": title}))

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> dict[str, Any]:
        blocked = self._guard(ACTION_CLICK, needs_focus=True)
        if blocked is not None:
            return blocked
        button_name = str(button or "left").strip().casefold()
        if button_name not in BUTTONS:
            return self._finish(
                refused_result(ACTION_CLICK, "invalid_argument", f"Unknown mouse button: {button_name[:20]}")
            )
        try:
            count = int(clicks)
            point_x, point_y = int(x), int(y)
        except (TypeError, ValueError):
            return self._finish(refused_result(ACTION_CLICK, "invalid_argument", "The click needs whole numbers."))
        count = min(max(count, 1), MAX_CLICKS)
        bounds = self._screen_bounds()
        if not self._inside(bounds, point_x, point_y):
            return self._finish(
                refused_result(
                    ACTION_CLICK,
                    "out_of_bounds",
                    "The click is outside the virtual screen.",
                    detail={**bounds, "x": point_x, "y": point_y},
                )
            )
        title = self._window_title()
        down, up = BUTTONS[button_name]
        events: list[INPUT] = []
        for _ in range(count):
            events.extend([self._mouse_event(down), self._mouse_event(up)])
        try:
            self._set_cursor(point_x, point_y)
            time.sleep(0.02)
            self._send(events)
        except InputUnavailable as exc:
            return self._finish(
                failed_result(ACTION_CLICK, "unavailable", str(exc), window_title=title,
                              detail={"x": point_x, "y": point_y, "error": _last_error(), "window_title": title})
            )
        return self._finish(
            ok_result(
                ACTION_CLICK,
                title,
                {"x": point_x, "y": point_y, "button": button_name, "clicks": count, "window_title": title},
            )
        )

    def scroll(self, amount: int) -> dict[str, Any]:
        blocked = self._guard(ACTION_SCROLL)
        if blocked is not None:
            return blocked
        try:
            notches = int(amount)
        except (TypeError, ValueError):
            return self._finish(refused_result(ACTION_SCROLL, "invalid_argument", "The scroll amount must be a number."))
        notches = min(max(notches, -MAX_SCROLL_NOTCHES), MAX_SCROLL_NOTCHES)
        if notches == 0:
            return self._finish(refused_result(ACTION_SCROLL, "invalid_argument", "A scroll of zero does nothing."))
        title = self._window_title()
        data = (notches * WHEEL_DELTA) & 0xFFFFFFFF
        try:
            self._send([self._mouse_event(MOUSEEVENTF_WHEEL, data)])
        except InputUnavailable as exc:
            return self._finish(
                failed_result(ACTION_SCROLL, "unavailable", str(exc), window_title=title,
                              detail={"notches": notches, "error": _last_error(), "window_title": title})
            )
        return self._finish(
            ok_result(ACTION_SCROLL, title, {"notches": notches, "window_title": title})
        )

    def drag(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        button: str = "left",
        duration_ms: int = 400,
    ) -> dict[str, Any]:
        blocked = self._guard(ACTION_DRAG)
        if blocked is not None:
            return blocked
        button_name = str(button or "left").strip().casefold()
        if button_name not in BUTTONS:
            return self._finish(
                refused_result(ACTION_DRAG, "invalid_argument", f"Unknown mouse button: {button_name[:20]}")
            )
        try:
            start_x, start_y, end_x, end_y = int(x1), int(y1), int(x2), int(y2)
            duration = int(duration_ms)
        except (TypeError, ValueError):
            return self._finish(refused_result(ACTION_DRAG, "invalid_argument", "A drag needs whole numbers."))
        bounds = self._screen_bounds()
        for point_x, point_y in ((start_x, start_y), (end_x, end_y)):
            if not self._inside(bounds, point_x, point_y):
                return self._finish(
                    refused_result(
                        ACTION_DRAG,
                        "out_of_bounds",
                        "The drag path leaves the virtual screen.",
                        detail={**bounds, "x": point_x, "y": point_y},
                    )
                )
        duration = min(max(duration, 60), 5000)
        steps = max(4, min(int(duration / 12), MAX_DRAG_STEPS))
        pause = max(0.001, duration / 1000.0 / steps)
        title = self._window_title()
        down, up = BUTTONS[button_name]
        try:
            self._set_cursor(start_x, start_y)
            time.sleep(0.03)
            self._send([self._mouse_event(down)])
        except InputUnavailable as exc:
            return self._finish(
                failed_result(ACTION_DRAG, "unavailable", str(exc), window_title=title,
                              detail={"error": _last_error(), "window_title": title})
            )
        try:
            for step in range(1, steps + 1):
                ratio = step / steps
                self._set_cursor(
                    int(round(start_x + (end_x - start_x) * ratio)),
                    int(round(start_y + (end_y - start_y) * ratio)),
                )
                time.sleep(pause)
        except InputUnavailable as exc:
            # The button is released on every path: a held button would leave
            # the user's mouse stuck down after one bad drag.
            self._release(up)
            return self._finish(
                failed_result(ACTION_DRAG, "unavailable", str(exc), window_title=title,
                              detail={"error": _last_error(), "window_title": title})
            )
        try:
            self._send([self._mouse_event(up)])
        except InputUnavailable as exc:
            return self._finish(
                failed_result(ACTION_DRAG, "unavailable", str(exc), window_title=title,
                              detail={"error": _last_error(), "window_title": title})
            )
        return self._finish(
            ok_result(
                ACTION_DRAG,
                title,
                {
                    "x1": start_x, "y1": start_y, "x2": end_x, "y2": end_y,
                    "button": button_name, "steps": steps, "window_title": title,
                },
            )
        )

    def pointer(self) -> dict[str, Any]:
        blocked = self._guard(ACTION_POINTER)
        if blocked is not None:
            return blocked
        bounds = self._screen_bounds()
        x, y = self._cursor()
        return self._finish(
            ok_result(
                ACTION_POINTER,
                self._window_title(),
                {
                    **bounds,
                    "x": x,
                    "y": y,
                    "limits": {
                        "max_text_length": MAX_TEXT_LENGTH,
                        "max_scroll_notches": MAX_SCROLL_NOTCHES,
                        "max_keys_per_combo": MAX_KEYS_PER_COMBO,
                    },
                },
            )
        )

    # -- one entry point for chat ----------------------------------------
    def run_tool(self, tool: str, argument: str = "", text: str = "", window: str = "") -> dict[str, Any]:
        """Run one chat tool by name, parsing the model's argument for it."""
        action = TOOL_ACTIONS.get(str(tool or "").strip())
        if action is None:
            return self._finish(
                refused_result(str(tool or "input"), "unknown_tool", "That input tool does not exist.")
            )
        argument = str(argument or "").strip()
        body = str(text or "")
        if action == ACTION_TYPE:
            return self.type_text(body or argument, window or None)
        if action == ACTION_KEYS:
            return self.press_keys(argument or body)
        if action == ACTION_CLICK:
            point = parse_point(argument or body)
            if point is None:
                return self._finish(
                    refused_result(ACTION_CLICK, "invalid_argument", "Need one point as x,y.",
                                   detail={"hint": _HINTS[ACTION_CLICK]})
                )
            spoken = f"{argument} {body}".casefold()
            button = "left"
            if "right" in spoken or "يمين" in spoken:
                button = "right"
            elif "middle" in spoken or "وسط" in spoken:
                button = "middle"
            clicks = 2 if any(word in spoken for word in ("double", "دبل", "مرتين")) else 1
            return self.click(point[0], point[1], button, clicks)
        if action == ACTION_SCROLL:
            notches = parse_scroll(argument or body)
            if notches is None:
                return self._finish(
                    refused_result(ACTION_SCROLL, "invalid_argument", "Need a number of notches.",
                                   detail={"hint": _HINTS[ACTION_SCROLL]})
                )
            return self.scroll(notches)
        if action == ACTION_DRAG:
            rect = parse_rect(argument or body)
            if rect is None:
                return self._finish(
                    refused_result(ACTION_DRAG, "invalid_argument", "Need two points as x1,y1,x2,y2.",
                                   detail={"hint": _HINTS[ACTION_DRAG]})
                )
            return self.drag(*rect)
        return self.pointer()

    # -- guards -----------------------------------------------------------
    def guard(self, action: str, *, needs_focus: bool = False) -> dict[str, Any] | None:
        """The same secure-desktop and password-field check, for other callers.

        ``control_actions`` reads the window before it clicks, and it must refuse
        the secure desktop before it reads a single element: this is that check,
        with the same tier lookup and the same refusal wording as every primitive.
        """
        return self._guard(action, needs_focus=needs_focus)

    def screen_bounds(self) -> dict[str, int]:
        """The virtual screen in physical pixels, for mapping a picture back."""
        return self._screen_bounds()

    def prepare_for_capture(self) -> None:
        """Make the process DPI aware, so a picture's pixels are the screen's pixels.

        The OCR fallback screenshots the desktop and maps the words back to screen
        coordinates. On a scaled display that mapping is only right once the process
        is per-monitor DPI aware, and the first input action is what normally does
        it. Reading the screen can come first, so it asks for it explicitly.
        """
        if self.dpi_aware:
            _ensure_dpi_awareness()

    def _guard(self, action: str, *, needs_focus: bool = False) -> dict[str, Any] | None:
        decision = decide(action)
        if not decision.allowed:
            return self._finish(
                refused_result(
                    action,
                    "permission_denied",
                    decision.reason,
                    detail={"tier": decision.tier.value},
                )
            )
        if not platform_supported():
            return self._finish(
                refused_result(action, "not_windows", "Keyboard and mouse control needs Windows.")
            )
        if self.dpi_aware:
            _ensure_dpi_awareness()
        try:
            reason = self._blocked_reason(needs_focus=needs_focus)
        except InputUnavailable as exc:
            return self._finish(failed_result(action, "unavailable", str(exc)))
        if reason:
            return self._finish(
                refused_result(
                    action,
                    reason,
                    "The secure desktop is in front." if reason == "secure_desktop"
                    else "The focused field is a password field.",
                )
            )
        return None

    def _blocked_reason(self, *, needs_focus: bool) -> str:
        """'' when input may be sent, else the reason it may not."""
        user32 = self._user32()
        try:
            if not int(user32.GetForegroundWindow()):
                return "secure_desktop"
            desktop = user32.OpenInputDesktop(0, False, DESKTOP_READOBJECTS | DESKTOP_SWITCHDESKTOP)
            if not desktop:
                return "secure_desktop"
            try:
                name = self._desktop_name(desktop)
            finally:
                user32.CloseDesktop(desktop)
            if str(name).strip().casefold() in SECURE_DESKTOP_NAMES:
                return "secure_desktop"
        except InputUnavailable:
            raise
        except Exception:
            # The desktop probe failing must not take the keyboard away; the
            # foreground check above already covers the common case.
            pass
        if needs_focus and focused_element_is_password():
            return "password_field"
        return ""

    def _desktop_name(self, desktop: Any) -> str:
        needed = ctypes.c_uint32(0)
        buffer = ctypes.create_unicode_buffer(256)
        try:
            ok = self._user32().GetUserObjectInformationW(
                desktop, UOI_NAME, buffer, ctypes.sizeof(buffer), ctypes.byref(needed)
            )
        except InputUnavailable:
            raise
        except Exception:
            return ""
        return str(buffer.value or "") if ok else ""

    # -- Windows access ---------------------------------------------------
    @staticmethod
    def _user32():
        return _user32()

    def _screen_bounds(self) -> dict[str, int]:
        user32 = self._user32()
        left = int(user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
        top = int(user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
        width = int(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
        height = int(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
        if width <= 0 or height <= 0:
            width, height, left, top = 1920, 1080, 0, 0
        return {
            "left": left,
            "top": top,
            "width": width,
            "height": height,
            "right": left + width - 1,
            "bottom": top + height - 1,
        }

    @staticmethod
    def _inside(bounds: dict[str, int], x: int, y: int) -> bool:
        return (
            bounds["left"] <= x <= bounds["right"]
            and bounds["top"] <= y <= bounds["bottom"]
        )

    def _cursor(self) -> tuple[int, int]:
        point = POINT()
        self._user32().GetCursorPos(ctypes.byref(point))
        return int(point.x), int(point.y)

    def _set_cursor(self, x: int, y: int) -> None:
        if not self._user32().SetCursorPos(int(x), int(y)):
            raise InputUnavailable(f"Windows did not move the pointer to ({x}, {y}).")

    def _window_title(self) -> str:
        try:
            user32 = self._user32()
            hwnd = int(user32.GetForegroundWindow())
            if not hwnd:
                return ""
            buffer = ctypes.create_unicode_buffer(300)
            user32.GetWindowTextW(hwnd, buffer, len(buffer))
            return " ".join(str(buffer.value or "").split())[:200]
        except Exception:
            return ""

    def _send(self, events: list[INPUT]) -> None:
        if not events:
            return
        user32 = self._user32()
        array = (INPUT * len(events))(*events)
        sent = int(user32.SendInput(len(events), array, ctypes.sizeof(INPUT)))
        if sent != len(events):
            raise InputUnavailable(f"SendInput accepted {sent} of {len(events)} events.")

    def _release(self, flag: int) -> None:
        try:
            self._send([self._mouse_event(flag)])
        except Exception:
            pass

    # -- event builders ---------------------------------------------------
    @staticmethod
    def _key_event(vk: int, up: bool = False) -> INPUT:
        flags = KEYEVENTF_KEYUP if up else 0
        if vk in EXTENDED_KEYS:
            flags |= KEYEVENTF_EXTENDEDKEY
        event = INPUT(type=INPUT_KEYBOARD)
        event.ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)
        return event

    @staticmethod
    def _unicode_event(unit: int, up: bool = False) -> INPUT:
        flags = KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0)
        event = INPUT(type=INPUT_KEYBOARD)
        event.ki = KEYBDINPUT(wVk=0, wScan=unit, dwFlags=flags, time=0, dwExtraInfo=0)
        return event

    @staticmethod
    def _mouse_event(flags: int, data: int = 0) -> INPUT:
        event = INPUT(type=INPUT_MOUSE)
        event.mi = MOUSEINPUT(dx=0, dy=0, mouseData=data & 0xFFFFFFFF, dwFlags=flags, time=0, dwExtraInfo=0)
        return event

    # -- audit ------------------------------------------------------------
    def _finish(self, result: dict[str, Any]) -> dict[str, Any]:
        """Log the action and hand the same result back."""
        if self.audit is not None:
            status = str(result.get("status") or "")
            action = str(result.get("action") or "")
            if status == "ok":
                event = _AUDIT_EVENTS.get(action, "input_action")
            elif status == "refused":
                event = "input_refused"
            else:
                event = "input_failed"
            detail = {key: value for key, value in dict(result.get("detail") or {}).items() if key != "limits"}
            detail["status"] = status
            detail["action"] = action
            if result.get("reason"):
                detail["reason"] = str(result["reason"])
            if result.get("window_title") and "window_title" not in detail:
                detail["window_title"] = str(result["window_title"])
            try:
                self.audit.record(event, detail)
            except Exception:
                pass
        return result


_AUDIT_EVENTS = {
    ACTION_TYPE: "input_typed",
    ACTION_KEYS: "input_keys_pressed",
    ACTION_CLICK: "input_clicked",
    ACTION_SCROLL: "input_scrolled",
    ACTION_DRAG: "input_dragged",
    ACTION_POINTER: "input_pointer_read",
}
