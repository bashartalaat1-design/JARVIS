"""Two-step, single-use, low-risk foreground button activation for Windows UIA."""
from __future__ import annotations

import secrets
import threading
import time
from ctypes import windll
from typing import Any

import pythoncom
from pywinauto import Desktop


class UIClickError(RuntimeError):
    pass


# Start with navigation-only controls. Actions that submit, save, close, delete, or change
# account/system state are intentionally unavailable, even when visible in the UIA tree.
SAFE_NAVIGATION_BUTTONS = {
    "back", "forward", "refresh", "reload", "previous", "home",
    "view", "expand", "collapse", "help", "details",
}


class SafeUIClicker:
    PREVIEW_TTL_SECONDS = 45
    MAX_PENDING = 32

    def __init__(self):
        self._pending: dict[str, tuple[dict[str, Any], float]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _bounds(wrapper) -> dict[str, int]:
        rect = wrapper.rectangle()
        return {
            "left": int(rect.left), "top": int(rect.top),
            "right": int(rect.right), "bottom": int(rect.bottom),
        }

    @staticmethod
    def _foreground_identity() -> tuple[int, int, str]:
        pythoncom.CoInitialize()
        try:
            hwnd = int(windll.user32.GetForegroundWindow())
            if not hwnd:
                raise UIClickError("There is no active foreground window.")
            window = Desktop(backend="uia").window(handle=hwnd).wrapper_object()
            info = window.element_info
            return hwnd, int(info.process_id or 0), str(info.name or "")[:200]
        finally:
            pythoncom.CoUninitialize()

    @staticmethod
    def _validate_target_label(name: str, control_type: str) -> None:
        if control_type != "Button":
            raise PermissionError("Only standard Button controls are eligible for this first UI-control release.")
        clean = " ".join(name.casefold().split())
        if clean not in SAFE_NAVIGATION_BUTTONS:
            raise PermissionError(
                "This button is outside the safe navigation allowlist. Save, submit, send, delete, close, payment, and other state-changing actions are blocked."
            )

    def _find_button(
        self,
        hwnd: int,
        process_id: int,
        automation_id: str,
        name: str,
        expected_bounds: dict[str, int],
    ):
        window = Desktop(backend="uia").window(handle=hwnd).wrapper_object()
        if int(window.element_info.process_id or 0) != process_id:
            raise UIClickError("The foreground application changed. Inspect the window again.")
        for item in window.descendants()[:500]:
            try:
                info = item.element_info
                if (
                    str(info.control_type or "") == "Button"
                    and str(info.automation_id or "") == automation_id
                    and str(info.name or "")[:160] == name
                    and bool(item.is_visible())
                    and bool(item.is_enabled())
                ):
                    current_bounds = self._bounds(item)
                    if current_bounds != expected_bounds:
                        raise UIClickError("The target button moved. Create a new preview.")
                    return item
            except UIClickError:
                raise
            except Exception:
                continue
        raise UIClickError("The exact button is no longer available, visible, or enabled.")

    def preview(self, target: dict[str, Any]) -> dict[str, Any]:
        name = str(target["name"]).strip()[:160]
        control_type = str(target["control_type"])
        self._validate_target_label(name, control_type)

        hwnd, process_id, title = self._foreground_identity()
        if hwnd != int(target["window_handle"]) or process_id != int(target["process_id"]):
            raise UIClickError("The active window changed. Inspect it again before creating a preview.")

        automation_id = str(target["automation_id"]).strip()[:100]
        if not automation_id:
            raise PermissionError("This button has no stable Automation ID and cannot be targeted safely.")
        bounds = target["bounds"]
        if set(bounds) != {"left", "top", "right", "bottom"}:
            raise ValueError("The selected control has invalid screen bounds.")
        bounds = {key: int(value) for key, value in bounds.items()}
        if bounds["right"] <= bounds["left"] or bounds["bottom"] <= bounds["top"]:
            raise ValueError("The selected control has invalid screen bounds.")

        pythoncom.CoInitialize()
        try:
            self._find_button(hwnd, process_id, automation_id, name, bounds)
        finally:
            pythoncom.CoUninitialize()

        now = time.monotonic()
        with self._lock:
            for token, (_, expiry) in list(self._pending.items()):
                if expiry <= now:
                    self._pending.pop(token, None)
            if len(self._pending) >= self.MAX_PENDING:
                raise RuntimeError("Too many pending UI previews. Cancel an older preview first.")
            preview_id = secrets.token_urlsafe(32)
            stored = {
                "window_handle": hwnd,
                "process_id": process_id,
                "window_title": title,
                "automation_id": automation_id,
                "name": name,
                "control_type": control_type,
                "bounds": bounds,
            }
            self._pending[preview_id] = (stored, now + self.PREVIEW_TTL_SECONDS)

        return {
            "preview_id": preview_id,
            "window_title": title,
            "process_id": process_id,
            "control_type": control_type,
            "name": name,
            "automation_id": automation_id,
            "bounds": bounds,
            "description": f'One left-click on "{name}" in "{title}".',
            "expires_in_seconds": self.PREVIEW_TTL_SECONDS,
            "requires_confirmation": True,
            "execution_mode": "foreground_uia_exact_target_single_click",
        }

    def cancel(self, preview_id: str) -> bool:
        with self._lock:
            return self._pending.pop(preview_id, None) is not None

    def execute(self, preview_id: str, confirmed: bool) -> dict[str, Any]:
        if not confirmed:
            raise PermissionError("Explicit approval is required.")
        with self._lock:
            entry = self._pending.pop(preview_id, None)
        if entry is None:
            raise PermissionError("This UI preview is invalid, expired, cancelled, or already used.")
        target, expiry = entry
        if expiry <= time.monotonic():
            raise PermissionError("This UI preview has expired. Inspect the window again.")
        hwnd, process_id, title = self._foreground_identity()
        if hwnd != target["window_handle"] or process_id != target["process_id"]:
            raise UIClickError("The foreground window changed after preview. No click was sent.")
        self._validate_target_label(target["name"], target["control_type"])

        pythoncom.CoInitialize()
        try:
            button = self._find_button(
                hwnd, process_id, target["automation_id"], target["name"], target["bounds"]
            )
            button.click_input(button="left", clicks=1, set_foreground=False)
        except UIClickError:
            raise
        except Exception as exc:
            raise UIClickError(f"The approved button could not be activated ({type(exc).__name__}).") from exc
        finally:
            pythoncom.CoUninitialize()

        return {
            "status": "clicked",
            "window_title": title,
            "process_id": process_id,
            "name": target["name"],
            "automation_id": target["automation_id"],
            "single_click": True,
            "read_only_inspection_after_click_required": True,
        }
