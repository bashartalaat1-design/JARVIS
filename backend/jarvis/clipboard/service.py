"""The Windows clipboard: plain text in, plain text out, nothing kept.

Copying a paragraph he selected is a normal thing to do for him, and it is how a
lot of real work moves between two apps. So JARVIS reads it and writes it, in the
auto tier, with two rules that matter:

* text only. No files, no images, no HTML flavour: one format, so what comes back
  is the same thing every time and nothing binary is ever handed to a model.
* the contents are never logged. The audit row carries the length, and only the
  length: a password he copied by mistake must not end up in a sqlite file.

The Windows calls sit behind ``WindowsClipboard`` so the service is testable
everywhere: tests inject a fake backend and never touch the real clipboard.
"""
from __future__ import annotations

import ctypes
from typing import Any

MAX_CLIPBOARD_CHARS = 20_000
# What the spoken reply repeats before it says "and more". The whole text is still
# in the result; a two-minute read-aloud is not a useful answer.
REPLY_PREVIEW_CHARS = 600

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

ACTION_READ = "clipboard.read"
ACTION_WRITE = "clipboard.write"

CLIPBOARD_ACTIONS = (ACTION_READ, ACTION_WRITE)

# Chat tool name -> the primitive it runs.
TOOL_ACTIONS: dict[str, str] = {
    "clipboard_read": ACTION_READ,
    "clipboard_write": ACTION_WRITE,
}


class ClipboardUnavailable(RuntimeError):
    """The clipboard cannot be used from this process right now."""


def _windll():
    return getattr(ctypes, "windll", None)


class WindowsClipboard:
    """The real clipboard, through user32/kernel32. No extra dependency."""

    def read(self) -> str:
        windll = _windll()
        if windll is None:
            raise ClipboardUnavailable("The clipboard needs Windows.")
        user32, kernel32 = windll.user32, windll.kernel32
        if not user32.OpenClipboard(None):
            raise ClipboardUnavailable("Windows would not open the clipboard. Try again in a moment.")
        try:
            handle = user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return ""
            pointer = kernel32.GlobalLock(handle)
            if not pointer:
                return ""
            try:
                return str(ctypes.c_wchar_p(pointer).value or "")
            finally:
                kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()

    def write(self, text: str) -> None:
        windll = _windll()
        if windll is None:
            raise ClipboardUnavailable("The clipboard needs Windows.")
        user32, kernel32 = windll.user32, windll.kernel32
        payload = str(text if text is not None else "")
        size = (len(payload) + 1) * ctypes.sizeof(ctypes.c_wchar)
        if not user32.OpenClipboard(None):
            raise ClipboardUnavailable("Windows would not open the clipboard. Try again in a moment.")
        try:
            if not user32.EmptyClipboard():
                raise ClipboardUnavailable("Windows would not clear the clipboard.")
            handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, size)
            if not handle:
                raise ClipboardUnavailable("Windows could not reserve memory for the clipboard.")
            pointer = kernel32.GlobalLock(handle)
            if not pointer:
                kernel32.GlobalFree(handle)
                raise ClipboardUnavailable("Windows could not write to the clipboard.")
            try:
                ctypes.memmove(pointer, ctypes.create_unicode_buffer(payload), size)
            finally:
                kernel32.GlobalUnlock(handle)
            if not user32.SetClipboardData(CF_UNICODETEXT, handle):
                kernel32.GlobalFree(handle)
                raise ClipboardUnavailable("Windows refused the clipboard text.")
        finally:
            user32.CloseClipboard()


def _ok(action: str, detail: dict[str, Any]) -> dict[str, Any]:
    return {"status": "ok", "action": action, "reason": "", "message": "", "detail": detail}


def _refused(action: str, reason: str, message: str, detail: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "status": "refused",
        "action": action,
        "reason": reason,
        "message": message,
        "detail": detail or {},
    }


def _failed(action: str, reason: str, message: str, detail: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "status": "failed",
        "action": action,
        "reason": reason,
        "message": message,
        "detail": detail or {},
    }


class ClipboardService:
    """Read and write plain text, capped, audited by length, never by content."""

    def __init__(self, *, audit: Any = None, backend: Any = None):
        self.audit = audit
        self.backend = backend if backend is not None else WindowsClipboard()

    def read(self) -> dict[str, Any]:
        try:
            text = str(self.backend.read() or "")
        except ClipboardUnavailable as exc:
            return self._finish(_refused(ACTION_READ, "unavailable", str(exc)[:200]))
        except Exception as exc:
            return self._finish(_failed(ACTION_READ, "unavailable", f"{type(exc).__name__}: {exc}"[:200]))
        truncated = len(text) > MAX_CLIPBOARD_CHARS
        visible = text[:MAX_CLIPBOARD_CHARS]
        return self._finish(
            _ok(
                ACTION_READ,
                {
                    "chars": len(text),
                    "returned_chars": len(visible),
                    "truncated": truncated,
                    "empty": not text.strip(),
                    "text": visible,
                },
            )
        )

    def write(self, text: str) -> dict[str, Any]:
        payload = str(text if text is not None else "")
        if not payload.strip():
            return self._finish(_refused(ACTION_WRITE, "invalid_argument", "There is no text to copy."))
        if len(payload) > MAX_CLIPBOARD_CHARS:
            return self._finish(
                _refused(
                    ACTION_WRITE,
                    "too_long",
                    f"The text is over the {MAX_CLIPBOARD_CHARS} character limit.",
                    {"chars": len(payload), "limit": MAX_CLIPBOARD_CHARS},
                )
            )
        try:
            self.backend.write(payload)
        except ClipboardUnavailable as exc:
            return self._finish(_refused(ACTION_WRITE, "unavailable", str(exc)[:200]))
        except Exception as exc:
            return self._finish(_failed(ACTION_WRITE, "unavailable", f"{type(exc).__name__}: {exc}"[:200]))
        return self._finish(
            _ok(ACTION_WRITE, {"chars": len(payload), "lines": payload.count("\n") + 1})
        )

    def run_tool(self, tool: str, argument: str = "", text: str = "") -> dict[str, Any]:
        """Run one chat tool by name. The text to copy is ``text``."""
        action = TOOL_ACTIONS.get(str(tool or "").strip())
        if action is None:
            return self._finish(_refused(str(tool or "clipboard"), "unknown_tool", "That clipboard tool does not exist."))
        if action == ACTION_READ:
            return self.read()
        payload = str(text or "")
        if not payload.strip():
            payload = str(argument or "")
        return self.write(payload)

    def _finish(self, result: dict[str, Any]) -> dict[str, Any]:
        """Audit the length of what moved, never the text itself."""
        if self.audit is not None:
            detail = dict(result.get("detail") or {})
            row = {
                "action": str(result.get("action") or ""),
                "status": str(result.get("status") or ""),
                "chars": int(detail.get("chars") or 0),
                "truncated": bool(detail.get("truncated")),
                "empty": bool(detail.get("empty")),
            }
            if result.get("reason"):
                row["reason"] = str(result["reason"])
            try:
                self.audit.record("clipboard_read" if result.get("action") == ACTION_READ else "clipboard_written", row)
            except Exception:
                pass
        return result


def describe_clipboard(result: dict[str, Any], *, arabic: bool = True) -> str:
    """The one sentence JARVIS says after reading or writing the clipboard."""
    action = str(result.get("action") or "")
    status = str(result.get("status") or "")
    reason = str(result.get("reason") or "")
    detail = dict(result.get("detail") or {})

    if status == "ok":
        if action == ACTION_READ:
            if detail.get("empty"):
                return "الكليبورد فاضي دلوقتي." if arabic else "The clipboard is empty."
            text = str(detail.get("text") or "")
            shown = text[:REPLY_PREVIEW_CHARS].strip()
            more = len(text) > REPLY_PREVIEW_CHARS or bool(detail.get("truncated"))
            if arabic:
                line = f"اللي في الكليبورد: «{shown}»"
                if more:
                    line += " وكمان كلام تاني بعده"
                return line + "."
            line = f'On the clipboard: "{shown}"'
            if more:
                line += " and more after that"
            return line + "."
        chars = int(detail.get("chars") or 0)
        return (
            f"نسخت {chars} حرف على الكليبورد." if arabic else f"Copied {chars} characters to the clipboard."
        )

    if status == "refused":
        if reason == "too_long":
            limit = int(detail.get("limit") or MAX_CLIPBOARD_CHARS)
            return (
                f"النص أطول من {limit} حرف، فمش هينفع أحطه على الكليبورد مرة واحدة."
                if arabic
                else f"The text is longer than {limit} characters, so it will not fit in one copy."
            )
        if reason == "invalid_argument":
            return ("مفيش نص أنسخه." if arabic else "There is no text to copy.")
        if reason in {"unavailable", "not_windows"}:
            return (
                "الكليبورد مش متاح دلوقتي. جرّب تاني بعد لحظة."
                if arabic
                else "The clipboard is not available right now. Try again in a moment."
            )
        return ("مش هعمل ده." if arabic else "I will not do that.")

    if status == "failed":
        return (
            "حاولت أوصل للكليبورد بس ويندوز رفض."
            if arabic
            else "I tried to reach the clipboard but Windows refused."
        )
    return "مش عارف أقول إيه حصل." if arabic else "I cannot say what happened."
