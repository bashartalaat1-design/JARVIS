"""Shared singletons for the desktop-control routes.

Kept in one module so the chat path and the HTTP routes act on the same
objects. A pending message confirmation belongs to one router instance: if the
routes built their own, a message approved in chat could not be confirmed from
the interface, and the two would disagree about what is pending.

``main.py`` builds the audit log, the conversation memory and the AI provider
once, then hands them over with ``configure()`` before the app starts. The
defaults below keep this module usable on its own (tests, scripts), and are
replaced the moment ``configure()`` runs.
"""
from __future__ import annotations

from typing import Any

from jarvis.core.config import settings
from jarvis.desktop.router import AssistantRouter
from jarvis.intelligence.ollama_provider import OllamaProvider
from jarvis.memory.conversation import ConversationMemory
from jarvis.notifications.service import NotificationReader
from jarvis.notifications.store import NotificationStore
from jarvis.security.audit import AuditLog
from jarvis.whatsapp.desktop import WhatsAppDesktop

DATABASE_PATH = settings.data_dir / "jarvis.sqlite3"


def _build(audit: AuditLog, memory: ConversationMemory, llm: Any) -> None:
    """(Re)create the desktop objects around one audit log, memory and provider."""
    global notification_store, notifications, whatsapp, assistant

    notification_store = NotificationStore(DATABASE_PATH)
    notifications = NotificationReader(
        notification_store,
        audit=audit,
        poll_seconds=settings.notification_poll_seconds,
        enabled=settings.notifications_enabled,
    )
    whatsapp = WhatsAppDesktop(settings.whatsapp_exe_path or None, audit=audit)
    assistant = AssistantRouter(
        whatsapp=whatsapp,
        notifications=notifications,
        llm=llm,
        audit=audit,
        memory=memory,
    )


def configure(*, audit: AuditLog, memory: ConversationMemory, llm: Any) -> None:
    """Point the desktop routes at the objects main.py already built.

    Called once, at import time, before the lifespan starts the notification
    reader, so no polling thread is left behind by the rebuild.
    """
    globals()["audit"] = audit
    globals()["memory"] = memory
    globals()["llm"] = llm
    _build(audit, memory, llm)


audit = AuditLog(DATABASE_PATH)
memory = ConversationMemory(DATABASE_PATH)
llm: Any = OllamaProvider(settings.ollama_base_url, settings.ollama_model or "qwen2.5:3b")
_build(audit, memory, llm)
