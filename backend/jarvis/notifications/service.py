"""Read WhatsApp notifications through the Windows notification listener.

This is the safest half of "tell me when someone messaged me": it reads the
toasts Windows already shows, and never touches WhatsApp itself.

Two facts from the platform shape this code:

* The listener is polled, not subscribed. In an unpackaged process the
  NotificationChanged event fails with 0x80070490, while GetNotificationsAsync
  works, so a short poll interval is the supported path.
* Access is the user's to give, in Settings > Privacy & security > Notifications.
  When it is denied the API returns an empty list rather than raising, so the
  status is reported plainly instead of being mistaken for "no messages".
"""
from __future__ import annotations

import asyncio
import threading
import time
from datetime import datetime, timezone
from typing import Any

from jarvis.notifications.parse import is_whatsapp, parse_toast
from jarvis.notifications.store import NotificationStore

SETTINGS_HINT = (
    "Settings > Privacy & security > Notifications > 'Let apps access your notifications' "
    "must be on, then restart the backend."
)


class NotificationsUnavailable(RuntimeError):
    """The Windows notification listener is not usable on this machine."""


def _enum_member(enum_class: Any, *names: str, default: Any = None) -> Any:
    """WinRT enum members are spelled differently across projections."""
    for name in names:
        for candidate in (name, name.upper(), name.lower()):
            if hasattr(enum_class, candidate):
                return getattr(enum_class, candidate)
    return default


def _iso(value: Any) -> str:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()
    return datetime.now(timezone.utc).isoformat()


class NotificationReader:
    POLL_SECONDS = 5
    MAX_NOTIFICATIONS = 200

    def __init__(
        self,
        store: NotificationStore,
        audit: Any = None,
        poll_seconds: int = POLL_SECONDS,
        enabled: bool = True,
    ):
        self.store = store
        self.audit = audit
        self.poll_seconds = max(2, int(poll_seconds))
        self.enabled = enabled
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._last_poll_at = ""
        self._last_error = ""
        self._access = "unknown"
        self._backend = ""

    # -- platform ---------------------------------------------------------
    @staticmethod
    def _load() -> dict[str, Any]:
        try:
            from winrt.windows.ui.notifications import (  # type: ignore[import-not-found]
                KnownNotificationBindings,
                NotificationKinds,
            )
            from winrt.windows.ui.notifications.management import (  # type: ignore[import-not-found]
                UserNotificationListener,
                UserNotificationListenerAccessStatus,
            )

            return {
                "backend": "winrt",
                "listener": UserNotificationListener,
                "access_status": UserNotificationListenerAccessStatus,
                "kinds": NotificationKinds,
                "bindings": KnownNotificationBindings,
            }
        except ImportError:
            pass

        try:
            from winsdk.windows.ui.notifications import (  # type: ignore[import-not-found]
                KnownNotificationBindings,
                NotificationKinds,
            )
            from winsdk.windows.ui.notifications.management import (  # type: ignore[import-not-found]
                UserNotificationListener,
                UserNotificationListenerAccessStatus,
            )

            return {
                "backend": "winsdk",
                "listener": UserNotificationListener,
                "access_status": UserNotificationListenerAccessStatus,
                "kinds": NotificationKinds,
                "bindings": KnownNotificationBindings,
            }
        except ImportError as exc:
            raise NotificationsUnavailable(
                "The Windows notification listener is not installed. Run "
                "'pip install winrt-Windows.UI.Notifications winrt-Windows.UI.Notifications.Management' "
                "in the project's .venv."
            ) from exc

    def backend_name(self) -> str:
        try:
            return self._load()["backend"]
        except NotificationsUnavailable:
            return ""

    # -- reading ----------------------------------------------------------
    def refresh(self) -> dict[str, Any]:
        api = self._load()
        self._backend = api["backend"]
        try:
            result = asyncio.run(self._read(api))
        except NotificationsUnavailable:
            raise
        except Exception as exc:  # WinRT raises COM errors in several shapes
            self._last_error = f"{type(exc).__name__}: {exc}"
            raise NotificationsUnavailable(f"Reading Windows notifications failed: {exc}") from exc
        self._last_poll_at = datetime.now(timezone.utc).isoformat()
        self._access = str(result.get("access", "unknown"))
        self._last_error = "" if result.get("status") in {"ok", "denied", "not_granted"} else str(result.get("error", ""))
        return result

    async def _read(self, api: dict[str, Any]) -> dict[str, Any]:
        listener = api["listener"].current
        status = listener.get_access_status()
        access_value = int(status) if status is not None else 0

        if access_value != 1:  # Allowed
            status = await listener.request_access_async()
            access_value = int(status) if status is not None else 0

        if access_value != 1:
            return {
                "status": "denied" if access_value == 2 else "not_granted",
                "access": "denied" if access_value == 2 else "not_granted",
                "stored": 0,
                "scanned": 0,
                "hint": SETTINGS_HINT,
            }

        kinds = _enum_member(api["kinds"], "toast", default=1)
        notifications = await listener.get_notifications_async(kinds)
        binding_id = _enum_member(api["bindings"], "toast_generic", default=0)

        stored = 0
        scanned = 0
        matched = 0
        failures = 0

        for notification in list(notifications)[: self.MAX_NOTIFICATIONS]:
            scanned += 1
            try:
                app_info = notification.app_info
                display_name = str(getattr(app_info.display_info, "display_name", "") or "")
                app_id = str(getattr(app_info, "app_user_model_id", "") or "")
                if not is_whatsapp(display_name, app_id):
                    continue
                matched += 1
                binding = notification.notification.visual.get_binding(binding_id)
                elements = binding.get_text_elements() if binding is not None else []
                texts = [str(element.text) for element in elements if getattr(element, "text", None)]
                parsed = parse_toast(texts)
                if not parsed["body"] and not parsed["sender"]:
                    continue
                inserted = self.store.add(
                    app=(display_name or "WhatsApp")[:60],
                    notification_id=str(getattr(notification, "id", "") or ""),
                    sender=parsed["sender"],
                    body=parsed["body"],
                    received_at=_iso(getattr(notification, "creation_time", None)),
                )
                if inserted:
                    stored += 1
            except Exception:
                failures += 1
                continue

        if stored and self.audit is not None:
            self.audit.record("notifications_stored", {"stored": stored, "matched": matched})

        return {
            "status": "ok",
            "access": "allowed",
            "scanned": scanned,
            "matched": matched,
            "stored": stored,
            "failed": failures,
        }

    # -- background polling ----------------------------------------------
    def start(self) -> None:
        if not self.enabled or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="jarvis-notifications", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        self._thread = None
        if thread is not None:
            thread.join(timeout=2)

    def _loop(self) -> None:
        while not self._stop.is_set():
            wait_for = self.poll_seconds
            try:
                self.refresh()
            except NotificationsUnavailable as exc:
                self._last_error = str(exc)
                wait_for = 120  # missing package or no permission: do not spin
            except Exception as exc:
                self._last_error = f"{type(exc).__name__}: {exc}"
                wait_for = 30
            self._stop.wait(wait_for)

    # -- reporting --------------------------------------------------------
    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "polling": bool(self._thread and self._thread.is_alive()),
            "poll_seconds": self.poll_seconds,
            "backend": self._backend or self.backend_name(),
            "access": self._access,
            "last_poll_at": self._last_poll_at,
            "last_error": self._last_error,
            "stored": self.store.count(),
            "hint": SETTINGS_HINT,
        }

    def recent(self, limit: int = 10) -> list[dict[str, Any]]:
        return self.store.recent(limit)
