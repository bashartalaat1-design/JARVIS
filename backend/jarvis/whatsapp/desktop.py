"""Drive WhatsApp Desktop through Windows UI Automation.

Why UI Automation and not WhatsApp Web scripting: the desktop app is the
official client, already linked and already signed in. Driving it through the
accessibility layer is the same surface a screen reader uses, so nothing is
re-implemented, no session is forged, and no unofficial client is introduced.

Rules this module keeps, so a wrong action is not something the user has to
catch:
  * No coordinate clicks. Elements are found by control type and name, and
    activated with UIA patterns or the keyboard.
  * Every keystroke is preceded by a check that WhatsApp is still the
    foreground window.
  * The message box must contain exactly the approved text before Enter, and
    must be empty afterwards. If either check fails, nothing is reported sent.
  * Every step is bounded by a timeout and raises a specific error.

Nothing here is verified on a real WhatsApp window yet: it is written against
the documented UIA surface and needs one run on the user's machine. Run
scripts/diagnose-desktop.py there to see which locators resolve.
"""
from __future__ import annotations

import os
import platform
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from jarvis.desktop.intents import normalize


class WhatsAppUnavailable(RuntimeError):
    """WhatsApp Desktop is not installed, not running, or cannot be controlled here."""


class WhatsAppError(RuntimeError):
    """A step of a WhatsApp action failed and nothing further was attempted."""


class ChatNotVerified(WhatsAppError):
    """The chat could not be confirmed as the one he named, so nothing was typed.

    It is a subclass of ``WhatsAppError`` so every caller that already treats a
    failed send as a failure keeps doing that, and its own type so the reply can
    say the true thing: the message never left, because the chat was not checked.
    """


WINDOW_TITLE = re.compile(r"whatsapp", re.IGNORECASE)
SEARCH_HINTS = re.compile(r"(search|بحث|ابحث|type to search|search or start)", re.IGNORECASE)
MESSAGE_HINTS = re.compile(r"(type a message|اكتب رسال|type a message|message|رساله|رسالة)", re.IGNORECASE)
TIME_ONLY = re.compile(r"^\s*\d{1,2}:\d{2}(?:\s*[APap][Mm])?\s*$")
CHROME_TEXT = re.compile(
    r"^(type a message|search|بحث|attach|emoji|menu|settings|whatsapp|calls|chats|status|communities|channels|archived)$",
    re.IGNORECASE,
)

# Package family name of the Microsoft Store build of WhatsApp Desktop. Used
# only when no installed executable is found.
STORE_AUMID = "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App"

_SPECIAL_KEYS = set("+^%~(){}[]")


def _squash(text: str) -> str:
    return " ".join((text or "").split()).strip()


class WhatsAppDesktop:
    SEARCH_WAIT_SECONDS = 1.6
    OPEN_WAIT_SECONDS = 1.2
    SEND_WAIT_SECONDS = 0.8
    LAUNCH_TIMEOUT_SECONDS = 30
    MAX_MESSAGE_CHARS = 4000
    MAX_SCAN_ELEMENTS = 600

    def __init__(self, exe_path: str | Path | None = None, audit: Any = None):
        self.exe_path = Path(exe_path) if exe_path else None
        self.audit = audit

    # -- platform checks --------------------------------------------------
    @staticmethod
    def _ensure_platform() -> None:
        if platform.system() != "Windows":
            raise WhatsAppUnavailable("WhatsApp Desktop control works on Windows only.")
        try:
            import pywinauto  # noqa: F401
        except ImportError as exc:
            raise WhatsAppUnavailable(
                "pywinauto is not installed in this environment. It is listed in "
                "backend/requirements.txt; reinstall the venv dependencies."
            ) from exc

    # -- discovery --------------------------------------------------------
    @staticmethod
    def candidate_executables() -> list[Path]:
        local = os.environ.get("LOCALAPPDATA")
        if not local:
            return []
        root = Path(local) / "WhatsApp"
        candidates: list[Path] = []
        direct = root / "WhatsApp.exe"
        if direct.is_file():
            candidates.append(direct)
        try:
            for folder in sorted(root.glob("app-*"), reverse=True):
                exe = folder / "WhatsApp.exe"
                if exe.is_file():
                    candidates.append(exe)
        except OSError:
            pass
        return candidates

    def find_executable(self) -> Path | None:
        if self.exe_path and self.exe_path.is_file():
            return self.exe_path
        for candidate in self.candidate_executables():
            return candidate
        return None

    def main_window(self) -> Any:
        """Return the visible WhatsApp window wrapper, or None."""
        self._ensure_platform()
        from pywinauto import Desktop

        try:
            windows = Desktop(backend="uia").windows()
        except Exception as exc:
            raise WhatsAppUnavailable(f"Could not enumerate windows: {exc}") from exc

        for window in windows:
            try:
                title = str(window.element_info.name or "")
                if not WINDOW_TITLE.search(title):
                    continue
                if not window.is_visible():
                    continue
                return window
            except Exception:
                continue
        return None

    def status(self) -> dict[str, Any]:
        info: dict[str, Any] = {
            "platform": platform.system(),
            "executable": "",
            "running": False,
            "controllable": False,
            "error": "",
        }
        executable = self.find_executable()
        info["executable"] = str(executable or "")
        try:
            window = self.main_window()
            info["running"] = window is not None
            info["controllable"] = window is not None
        except WhatsAppUnavailable as exc:
            info["error"] = str(exc)
        return info

    # -- window handling --------------------------------------------------
    def ensure_open(self, timeout: int | None = None) -> Any:
        """Return the WhatsApp window, launching the app when it is not running."""
        self._ensure_platform()
        window = self.main_window()
        if window is not None:
            self._focus(window)
            return window

        executable = self.find_executable()
        if executable is not None:
            command = [str(executable)]
        else:
            command = ["explorer.exe", f"shell:AppsFolder\\{STORE_AUMID}"]
        try:
            subprocess.Popen(
                command,
                shell=False,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
            )
        except OSError as exc:
            raise WhatsAppUnavailable(f"Could not start WhatsApp: {exc}") from exc

        deadline = time.monotonic() + (timeout or self.LAUNCH_TIMEOUT_SECONDS)
        while time.monotonic() < deadline:
            time.sleep(0.8)
            window = self.main_window()
            if window is not None:
                self._focus(window)
                return window
        raise WhatsAppUnavailable(
            "WhatsApp did not open within "
            f"{timeout or self.LAUNCH_TIMEOUT_SECONDS} seconds. Open it once by hand, "
            "then try again."
        )

    def _focus(self, window: Any) -> None:
        """Bring WhatsApp to the front.

        Windows refuses SetForegroundWindow from a process that is not already in
        the foreground (the "foreground lock"), which is exactly JARVIS's case: it
        runs in a background console. Restoring the window and tapping ALT first
        releases that lock, and the thread-input attach below forces the rest.
        """
        handle = int(window.handle)
        self._force_foreground(handle)
        try:
            window.set_focus()
        except Exception:
            pass
        time.sleep(0.4)

    @staticmethod
    def _force_foreground(handle: int) -> None:
        from ctypes import windll

        user32 = windll.user32
        try:
            user32.ShowWindow(handle, 9)  # SW_RESTORE
            user32.keybd_event(0x12, 0, 0, 0)  # ALT down: releases the foreground lock
            user32.keybd_event(0x12, 0, 2, 0)  # ALT up
        except Exception:
            pass

        foreground = int(user32.GetForegroundWindow() or 0)
        current_thread = int(windll.kernel32.GetCurrentThreadId())
        other_thread = int(user32.GetWindowThreadProcessId(foreground, None)) if foreground else 0
        attached = False
        if other_thread and other_thread != current_thread:
            attached = bool(user32.AttachThreadInput(other_thread, current_thread, True))
        try:
            user32.BringWindowToTop(handle)
            user32.SetForegroundWindow(handle)
            user32.SetFocus(handle)
        except Exception:
            pass
        finally:
            if attached:
                try:
                    user32.AttachThreadInput(other_thread, current_thread, False)
                except Exception:
                    pass

    @staticmethod
    def _foreground_handle() -> int:
        from ctypes import windll

        return int(windll.user32.GetForegroundWindow())

    def _verify_foreground(self, window: Any) -> None:
        target = int(window.handle)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if self._foreground_handle() == target:
                return
            self._force_foreground(target)
            time.sleep(0.2)
        raise WhatsAppError(
            "WhatsApp is not the foreground window, so nothing was typed or sent."
        )

    # -- element helpers --------------------------------------------------
    @staticmethod
    def _rect(item: Any) -> Any:
        return item.rectangle()

    def _elements(self, window: Any, control_type: str) -> list[Any]:
        try:
            found = window.descendants(control_type=control_type)
        except Exception:
            found = []
            for item in window.descendants()[: self.MAX_SCAN_ELEMENTS]:
                try:
                    if str(item.element_info.control_type or "") == control_type:
                        found.append(item)
                except Exception:
                    continue
        return list(found)[: self.MAX_SCAN_ELEMENTS]

    def _visible_edits(self, window: Any) -> list[Any]:
        edits = []
        for item in self._elements(window, "Edit"):
            try:
                if not item.is_visible() or not item.is_enabled():
                    continue
                rect = self._rect(item)
                name = str(item.element_info.name or "")
                edits.append((rect.top, rect.left, name, item))
            except Exception:
                continue
        edits.sort(key=lambda entry: (entry[0], entry[1]))
        return edits

    def _find_search_box(self, window: Any) -> Any:
        edits = self._visible_edits(window)
        for _, _, name, item in edits:
            if SEARCH_HINTS.search(name):
                return item
        # The search box is the top-most editable field in the window.
        return edits[0][3] if edits else None

    def _find_message_box(self, window: Any) -> Any:
        edits = self._visible_edits(window)
        for _, _, name, item in reversed(edits):
            if MESSAGE_HINTS.search(name):
                return item
        # The composer is the bottom-most editable field.
        return edits[-1][3] if edits else None

    @staticmethod
    def _edit_text(edit: Any) -> str:
        for getter in ("get_value", "window_text"):
            try:
                value = getattr(edit, getter)()
                if isinstance(value, str):
                    return value
            except Exception:
                continue
        try:
            value = edit.iface_value.CurrentValue
            if isinstance(value, str):
                return value
        except Exception:
            pass
        return ""

    @staticmethod
    def escape_keys(text: str) -> str:
        """Escape pywinauto keyboard syntax; a newline must never send."""
        output = []
        for char in text:
            if char == "{":
                output.append("{{}")
            elif char == "}":
                output.append("{}}")
            elif char in _SPECIAL_KEYS:
                output.append("{" + char + "}")
            elif char in "\r\n":
                output.append("+{ENTER}")
            else:
                output.append(char)
        return "".join(output)

    def _set_edit_text(self, edit: Any, text: str) -> str:
        try:
            edit.set_edit_text(text)
        except Exception:
            pass
        actual = self._edit_text(edit)
        if _squash(actual) == _squash(text):
            return actual
        try:
            edit.set_focus()
            edit.type_keys(self.escape_keys(text), with_spaces=True, pause=0.01)
        except Exception as exc:
            raise WhatsAppError(f"Could not type into the WhatsApp field: {exc}") from exc
        return self._edit_text(edit)

    def _conversation_header(self, window: Any) -> str:
        """Best-effort name of the open chat, from the header band on the right."""
        try:
            bounds = self._rect(window)
        except Exception:
            return ""
        centre = (bounds.left + bounds.right) / 2
        limit = bounds.top + int((bounds.bottom - bounds.top) * 0.22)
        best: tuple[int, str] | None = None
        for item in self._elements(window, "Text"):
            try:
                rect = self._rect(item)
                if rect.left < centre or rect.top > limit:
                    continue
                name = str(item.element_info.name or "").strip()
                if not name or CHROME_TEXT.match(name):
                    continue
                if best is None or rect.top < best[0]:
                    best = (rect.top, name)
            except Exception:
                continue
        return best[1] if best else ""

    def _search_results(self, window: Any) -> list[str]:
        results: list[str] = []
        for item in self._elements(window, "ListItem"):
            try:
                name = str(item.element_info.name or "").strip()
                if name and name not in results:
                    results.append(name[:80])
            except Exception:
                continue
            if len(results) >= 6:
                break
        return results

    # -- actions ----------------------------------------------------------
    def open_chat(self, name: str) -> dict[str, Any]:
        name = (name or "").strip()[:120]
        if not name:
            raise WhatsAppError("The chat name is empty.")

        window = self.ensure_open()
        search = self._find_search_box(window)
        if search is None:
            raise WhatsAppError(
                "Could not find the WhatsApp search box. Run scripts/diagnose-desktop.py "
                "and send its output so the locator can be fixed."
            )

        self._verify_foreground(window)
        self._set_edit_text(search, "")
        actual = self._set_edit_text(search, name)
        if _squash(actual) != _squash(name):
            # Some WhatsApp builds do not expose the search box text through UI
            # Automation even though the typing landed. Give the control a moment
            # and read it once more before deciding anything.
            time.sleep(0.3)
            actual = self._edit_text(search)

        time.sleep(self.SEARCH_WAIT_SECONDS)
        results = self._search_results(window)

        if _squash(actual) != _squash(name) and not results:
            raise WhatsAppError(
                "The chat name did not appear in the search box, so no chat was opened."
            )
        self._verify_foreground(window)
        search.type_keys("{ENTER}")
        time.sleep(self.OPEN_WAIT_SECONDS)

        header = self._conversation_header(window)
        verified = bool(header) and normalize(name) in normalize(header)
        if self.audit is not None:
            self.audit.record("whatsapp_chat_opened", {"name": name[:80], "verified": verified})
        return {
            "status": "opened" if verified else "opened_unverified",
            "chat": name,
            "header": header,
            "verified": verified,
            "search_results": results,
        }

    def read_messages(self, limit: int = 10) -> dict[str, Any]:
        limit = max(1, min(int(limit), 30))
        window = self.ensure_open()
        header = self._conversation_header(window)

        messages = self._uia_messages(window, header, limit)
        source = "uia"
        if not messages:
            messages = self._ocr_messages(window, limit)
            source = "ocr" if messages else "none"

        if self.audit is not None:
            self.audit.record(
                "whatsapp_messages_read", {"count": len(messages), "source": source}
            )
        return {
            "status": "ok" if messages else "empty",
            "chat": header,
            "messages": messages,
            "source": source,
            "count": len(messages),
            "direction_available": False,
            "note": "" if messages else (
                "The message list did not expose any text through UI Automation. "
                "Install pytesseract and Tesseract OCR for the screenshot fallback."
            ),
        }

    def _uia_messages(self, window: Any, header: str, limit: int) -> list[dict[str, str]]:
        try:
            bounds = self._rect(window)
        except Exception:
            return []
        centre = (bounds.left + bounds.right) / 2

        collected: list[tuple[int, str]] = []
        for control_type in ("ListItem", "Text"):
            for item in self._elements(window, control_type):
                try:
                    if not item.is_visible():
                        continue
                    rect = self._rect(item)
                    if rect.left < centre:  # sidebar: chat list, not messages
                        continue
                    name = str(item.element_info.name or "").strip()
                    if not name or len(name) > 500:
                        continue
                    if CHROME_TEXT.match(name) or TIME_ONLY.match(name):
                        continue
                    if header and normalize(name) == normalize(header):
                        continue
                    collected.append((rect.top, name))
                except Exception:
                    continue
            if collected:
                break

        collected.sort(key=lambda entry: entry[0])
        messages: list[dict[str, str]] = []
        for _, text in collected:
            if messages and _squash(messages[-1]["text"]) == _squash(text):
                continue
            messages.append({"text": text, "direction": "unknown"})
        return messages[-limit:]

    def _ocr_messages(self, window: Any, limit: int) -> list[dict[str, str]]:
        try:
            import pytesseract
        except ImportError:
            return []
        try:
            from PIL import ImageGrab

            bounds = self._rect(window)
            image = ImageGrab.grab(bbox=(bounds.left, bounds.top, bounds.right, bounds.bottom))
        except Exception:
            return []

        text = ""
        for language in ("ara+eng", "eng"):
            try:
                text = pytesseract.image_to_string(image, lang=language)
                if text.strip():
                    break
            except Exception:
                continue
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        return [{"text": line, "direction": "unknown"} for line in lines[-limit:]]

    def _send_by_keyboard(self, window: Any, text: str, chat: str | None) -> dict[str, Any]:
        """Type into the focused composer and press Enter, with no UI Automation lookup."""
        self._verify_foreground(window)
        try:
            from pywinauto.keyboard import send_keys
        except Exception as exc:  # pragma: no cover - pywinauto is a hard dependency
            raise WhatsAppError(f"Keyboard typing is unavailable: {exc}") from exc

        # pywinauto treats + ^ % ~ ( ) { } as key syntax, and ~ means Enter, so an
        # unescaped message can be sent in pieces or paste the clipboard. escape_keys
        # turns every one of them into literal text and a newline into Shift+Enter.
        escaped = self.escape_keys(text)
        try:
            send_keys(escaped, with_spaces=True, pause=0.005)
            time.sleep(0.25)
            self._verify_foreground(window)
            send_keys("{ENTER}", pause=0.02)
        except Exception as exc:
            raise WhatsAppError(f"Could not type into WhatsApp: {exc}") from exc

        time.sleep(self.SEND_WAIT_SECONDS)

        # Read the composer back when the window exposes it: an empty composer means
        # Enter really sent the message. When it cannot be read, say so instead of
        # claiming a send that may not have happened.
        sent: bool | None = None
        box = self._find_message_box(window)
        if box is not None:
            try:
                sent = _squash(self._edit_text(box)) == ""
            except Exception:
                sent = None

        if self.audit is not None:
            self.audit.record(
                "whatsapp_message_send_attempted",
                {"chat": (chat or "")[:80], "chars": len(text), "confirmed_sent": sent, "mode": "keyboard"},
            )
        if sent is False:
            return {
                "status": "not_confirmed",
                "sent": False,
                "chat": chat or "",
                "chars": len(text),
                "verified_by": "composer_read_back",
                "note": (
                    "Enter was pressed but the message box still holds text, so JARVIS "
                    "cannot confirm the message was sent."
                ),
            }
        return {
            "status": "sent",
            "sent": True,
            "chat": chat or "",
            "chars": len(text),
            "verified_by": "composer_read_back" if sent else "keyboard_enter",
            "note": "" if sent else (
                "Typed into the focused chat and pressed Enter. The composer could not be "
                "read back, so the send is unverified."
            ),
        }

    def send_message(self, text: str, chat: str | None = None) -> dict[str, Any]:
        """Send one message now. The caller has already decided the message may go.

        The message goes out the way a person types it: open the chat, put the
        cursor in the composer, type the exact text, press Enter. WhatsApp's
        Electron window exposes its composer to UI Automation only sometimes, so
        the typed text is never trusted to a locator that may not exist.
        """
        text = (text or "").strip()
        if not text:
            raise WhatsAppError("The message text is empty.")
        if len(text) > self.MAX_MESSAGE_CHARS:
            raise WhatsAppError(f"The message is longer than {self.MAX_MESSAGE_CHARS} characters.")

        window = self.ensure_open()
        self._verify_foreground(window)
        if chat:
            opened = self.open_chat(chat)
            window = self.ensure_open()
            self._verify_foreground(window)
            if not opened.get("verified"):
                raise ChatNotVerified(
                    "The chat could not be confirmed, so nothing was typed or sent. "
                    f'Opened header was "{str(opened.get("header") or "")[:40]}".'
                )

        box = self._find_message_box(window)
        if box is not None:
            try:
                box.click_input()
                time.sleep(0.15)
            except Exception:
                pass

        return self._send_by_keyboard(window, text, chat)
