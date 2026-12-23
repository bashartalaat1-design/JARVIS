"""Test doubles for the WhatsApp controller, the notification store and the model."""
from __future__ import annotations

from jarvis.whatsapp.desktop import ChatNotVerified


class FakeWhatsApp:
    """The controller, with the same gate the real one has.

    ``send_message`` refuses a chat it cannot confirm exactly the way
    ``WhatsAppDesktop`` does: it raises ``ChatNotVerified`` before anything is
    typed. So a test can ask "what happens when the chat is not the one he named"
    and get the real answer instead of a fake that always sends.
    """

    def __init__(self, sent: bool = True, error: Exception | None = None, verified: bool = True):
        self.calls: list[tuple] = []
        self.sent = sent
        self.error = error
        self.verified = verified

    def ensure_open(self):
        self.calls.append(("ensure_open",))
        return object()

    def open_chat(self, name):
        self.calls.append(("open_chat", name))
        return {
            "status": "opened" if self.verified else "opened_unverified",
            "chat": name,
            "header": name if self.verified else "نتايج البحث",
            "verified": self.verified,
            "search_results": [name],
        }

    def read_messages(self, limit=10):
        self.calls.append(("read_messages", limit))
        return {
            "status": "ok",
            "chat": "أحمد",
            "messages": [{"text": "أهلاً", "direction": "unknown"}],
            "source": "uia",
            "count": 1,
        }

    def send_message(self, text, chat=None):
        if chat and not self.verified:
            self.calls.append(("send_blocked", chat))
            raise ChatNotVerified(
                "The chat could not be confirmed, so nothing was typed or sent. "
                'Opened header was "نتايج البحث".'
            )
        self.calls.append(("send_message", chat, text))
        if self.error is not None:
            raise self.error
        return {
            "status": "sent" if self.sent else "not_confirmed",
            "sent": self.sent,
            "chat": chat or "",
            "verified_by": "message_box_cleared" if self.sent else "none",
        }

    def sent_messages(self):
        return [call for call in self.calls if call[0] == "send_message"]

    def typed_anything(self):
        """True when a message reached the composer, even one that was then blocked."""
        return any(call[0] in {"send_message", "send_blocked"} for call in self.calls)


class FakeNotifications:
    def __init__(self, items=None, access="allowed", error=""):
        self.items = items or []
        self.access = access
        self.error = error

    def recent(self, limit=10):
        return self.items[:limit]

    def status(self):
        return {"access": self.access, "last_error": self.error}


class FakeAudit:
    """The audit log, as a list: the events, in the order they were written."""

    def __init__(self):
        self.events: list[tuple[str, dict]] = []

    def record(self, event_type, details):
        self.events.append((event_type, dict(details or {})))

    def names(self):
        return [name for name, _ in self.events]

    def find(self, name):
        return [details for event, details in self.events if event == name]


class FakeLLM:
    def __init__(self, decision=None, error: Exception | None = None):
        self.decision = decision
        self.error = error
        self.calls = 0
        self.last_messages: list[dict] = []

    def structured_chat(self, messages, schema, options=None, **kwargs):
        self.calls += 1
        self.last_messages = messages
        if self.error is not None:
            raise self.error
        return self.decision
