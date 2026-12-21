"""Test doubles for the WhatsApp controller, the notification store and the model."""
from __future__ import annotations


class FakeWhatsApp:
    def __init__(self, sent: bool = True, error: Exception | None = None):
        self.calls: list[tuple] = []
        self.sent = sent
        self.error = error

    def ensure_open(self):
        self.calls.append(("ensure_open",))
        return object()

    def open_chat(self, name):
        self.calls.append(("open_chat", name))
        return {"status": "opened", "chat": name, "header": name, "verified": True, "search_results": [name]}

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


class FakeNotifications:
    def __init__(self, items=None, access="allowed", error=""):
        self.items = items or []
        self.access = access
        self.error = error

    def recent(self, limit=10):
        return self.items[:limit]

    def status(self):
        return {"access": self.access, "last_error": self.error}


class FakeLLM:
    def __init__(self, decision=None, error: Exception | None = None):
        self.decision = decision
        self.error = error
        self.calls = 0
        self.last_messages: list[dict] = []

    def structured_chat(self, messages, schema, options=None):
        self.calls += 1
        self.last_messages = messages
        if self.error is not None:
            raise self.error
        return self.decision
