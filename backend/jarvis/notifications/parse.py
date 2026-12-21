"""Turn one Windows toast into a sender and a message body.

Kept separate from the WinRT calls so it can be tested without Windows.
WhatsApp Desktop toasts carry the chat name as the first text element and the
message as the second. In a group, the chat name is the group and the sender
appears inside the message, so the raw title is preserved instead of guessed.
"""
from __future__ import annotations

import re

WHATSAPP_MARKERS = ("whatsapp", "whats app", "واتساب", "واتس")

_UNREAD = re.compile(r"^\s*\d+\s+(?:new\s+)?messages?\s*$", re.IGNORECASE)
_TIME_ONLY = re.compile(r"^\s*\d{1,2}:\d{2}(?:\s*[APap][Mm])?\s*$")


def is_whatsapp(app_name: str, app_id: str = "") -> bool:
    haystack = f"{app_name} {app_id}".casefold()
    return any(marker in haystack for marker in WHATSAPP_MARKERS)


def parse_toast(texts: list[str]) -> dict[str, str]:
    """Map WhatsApp toast text elements to {sender, body, kind}."""
    cleaned = [str(item).strip() for item in texts if str(item).strip()]
    cleaned = [item for item in cleaned if not _UNREAD.match(item) and not _TIME_ONLY.match(item)]

    if not cleaned:
        return {"sender": "", "body": "", "kind": "empty"}
    if len(cleaned) == 1:
        return {"sender": "", "body": cleaned[0], "kind": "single"}

    sender = cleaned[0]
    body = " ".join(cleaned[1:]).strip()
    kind = "group" if " @ " in sender or "@" in sender else "direct"
    return {"sender": sender, "body": body, "kind": kind}


def summarize(notifications: list[dict], limit: int = 5) -> list[dict]:
    """Newest first, de-duplicated per sender+body, bounded."""
    seen: set[tuple[str, str]] = set()
    output: list[dict] = []
    for item in notifications:
        key = (item.get("sender", ""), item.get("body", ""))
        if key in seen:
            continue
        seen.add(key)
        output.append(item)
        if len(output) >= limit:
            break
    return output
