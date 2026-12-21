"""The tool registry: what JARVIS can actually do, in one short list.

The registry is the contract between three things:
  * the system prompt (so the model knows the tools exist),
  * the structured tool request (so the model can only pick a registered name),
  * the permission boundary (every capability maps to a registered action).

It is deliberately short. A 3B model chooses badly from a long catalogue, and
a short catalogue is also a short list of permissions.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from jarvis.security.permissions import ActionTier, tier_for


@dataclass(frozen=True)
class Capability:
    tool: str
    action: str
    what_ar: str
    what_en: str
    example_ar: str
    arguments: tuple[str, ...] = field(default_factory=tuple)

    @property
    def tier(self) -> ActionTier:
        return tier_for(self.action)


CAPABILITIES: tuple[Capability, ...] = (
    Capability(
        tool="notifications_recent",
        action="notifications.read",
        what_ar="يقرا إشعارات واتساب اللي وصلت على ويندوز ويقول مين بعت وإيه الرسالة",
        what_en="reads the WhatsApp notifications that arrived on Windows and reports who wrote and what",
        example_ar="مين بعتلي؟",
    ),
    Capability(
        tool="whatsapp_open",
        action="whatsapp.open",
        what_ar="يفتح تطبيق واتساب على الجهاز",
        what_en="opens the WhatsApp Desktop app",
        example_ar="افتح واتساب",
    ),
    Capability(
        tool="whatsapp_open_chat",
        action="whatsapp.open_chat",
        what_ar="يفتح محادثة باسم شخص في واتساب",
        what_en="opens a named chat in WhatsApp",
        example_ar="افتح شات أحمد",
        arguments=("chat",),
    ),
    Capability(
        tool="whatsapp_read_messages",
        action="whatsapp.read_messages",
        what_ar="يقرا آخر الرسايل في المحادثة المفتوحة",
        what_en="reads the last messages in the open chat",
        example_ar="اقرا آخر الرسايل",
    ),
    Capability(
        tool="whatsapp_send_message",
        action="whatsapp.send_message",
        what_ar="يبعت رسالة في واتساب بعد تأكيد واحد، ويقوله نص الرسالة بالظبط",
        what_en="sends a WhatsApp message after one confirmation that shows the exact text",
        example_ar="ابعت لأحمد: أنا جاي",
        arguments=("chat", "text"),
    ),
)


TOOL_NAMES: tuple[str, ...] = tuple(item.tool for item in CAPABILITIES) + ("answer",)


def capability(tool: str) -> Capability | None:
    for item in CAPABILITIES:
        if item.tool == tool:
            return item
    return None


def registry_rows() -> list[dict[str, str]]:
    return [
        {
            "tool": item.tool,
            "action": item.action,
            "tier": item.tier.value,
            "what_ar": item.what_ar,
            "what_en": item.what_en,
            "example_ar": item.example_ar,
        }
        for item in CAPABILITIES
    ]


def prompt_lines() -> list[str]:
    """One line per tool, short enough for a small model to keep in context."""
    lines = []
    for item in CAPABILITIES:
        arguments = f" (arguments: {', '.join(item.arguments)})" if item.arguments else ""
        lines.append(f"- {item.tool} [{item.tier.value}]{arguments}: {item.what_en}")
    return lines
