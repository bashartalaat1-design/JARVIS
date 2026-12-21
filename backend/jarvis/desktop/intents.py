"""Deterministic Arabic/English intent parsing for the desktop commands.

The commonest requests ("افتح واتساب", "ابعت لأحمد: أنا جاي", "مين بعتلي")
are resolved here in code, before the model is involved. A 3B model mangles
Arabic names and verbs, and a mis-sent message is not something the user should
have to catch. The model is only asked about messages this module cannot place.

Matching is tolerant: Arabic diacritics and tatweel are dropped, أ/إ/آ fold to
ا, ى to ي, ة to ه, and English is lowercased. Every match keeps a map back to
the original text so names and message bodies keep their real spelling.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

NOTIFICATIONS_RECENT = "notifications_recent"
WHATSAPP_OPEN = "whatsapp_open"
WHATSAPP_OPEN_CHAT = "whatsapp_open_chat"
WHATSAPP_READ_MESSAGES = "whatsapp_read_messages"
WHATSAPP_SEND_MESSAGE = "whatsapp_send_message"
CONFIRM = "confirm"
CANCEL = "cancel"
CAPABILITIES = "capabilities"
NONE = "none"

_DIACRITICS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
_FOLD = str.maketrans({
    "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا",
    "ى": "ي", "ئ": "ي", "ؤ": "و", "ة": "ه",
})
_PUNCT = "؟?!.،,؛;:~"

CONFIRM_WORDS = {
    "ايوه", "ايوة", "ايوا", "تمام", "ماشي", "نعم", "اكيد", "ابعت", "ابعتها",
    "يلا", "اه", "موافق", "confirm", "confirmed", "yes", "y", "ok", "okay",
    "send", "send it", "go ahead", "do it", "sure",
}

CANCEL_WORDS = {
    "لا", "لأ", "لاء", "بلاش", "الغاء", "الغي", "استني", "استنى", "مش دلوقتي",
    "بطّل", "بطل", "cancel", "no", "n", "stop", "never mind", "forget it",
}


class Normalized:
    """Normalized text plus a map back to the original character positions."""

    __slots__ = ("original", "text", "_index")

    def __init__(self, original: str):
        self.original = original
        chars: list[str] = []
        index: list[int] = []
        for position, char in enumerate(original):
            if _DIACRITICS.match(char):
                continue
            folded = char.translate(_FOLD).lower()
            for piece in folded:
                chars.append(piece)
                index.append(position)
        self.text = "".join(chars)
        self._index = index

    def original_slice(self, start: int, end: int) -> str:
        if start >= end or not self._index:
            return ""
        return self.original[self._index[start]: self._index[end - 1] + 1].strip()

    def group(self, match: re.Match, name: str) -> str:
        start, end = match.span(name)
        if start < 0:
            return ""
        return self.original_slice(start, end)


@dataclass(frozen=True)
class Intent:
    kind: str
    chat: str = ""
    message: str = ""
    confident: bool = True
    matched: str = ""

    @property
    def is_action(self) -> bool:
        return self.kind not in {NONE, CONFIRM, CANCEL}


_VERB = r"(?:ابعت|ابعتها|ابعتله|اكتب|قول|بلغ|send|text|message|write)"

# Pronouns and particles that would otherwise be read as a chat name.
_NOT_A_NAME = {"لي", "ليا", "له", "لها", "لهم", "me", "him", "her", "them"}
_TO = r"(?:ل|لـ|الى|إلى|to)"

_SEND_WITH_SEPARATOR = re.compile(
    rf"^\s*{_VERB}\s+{_TO}?\s*(?P<chat>.+?)"
    r"(?:\s*:\s*|\s+(?:ان|يقول|وقول|saying|that|message)\s+)(?P<msg>.+?)\s*$",
    re.IGNORECASE | re.DOTALL,
)

_SEND_NO_SEPARATOR = re.compile(
    rf"^\s*{_VERB}\s+{_TO}?\s*(?P<chat>[^\s,،:]+)\s+(?P<msg>.+?)\s*$",
    re.IGNORECASE | re.DOTALL,
)

_SEND_TO_HIM = re.compile(rf"^\s*(?:ابعتله|ابعتها|قول له|قولها له)\s+(?P<msg>.+?)\s*$", re.DOTALL)

# "اكتب" is both "write to someone" and "type". JARVIS now has a real keyboard,
# so "اكتب hello world" is a typing request, not a message to a chat called
# "hello": only the form that names a recipient ("اكتب لأحمد: أنا جاي") is a send.
_WRITE_VERB = re.compile(r"^\s*اكتب\s+(?P<rest>.+)$", re.DOTALL)
_RECIPIENT_MARKER = re.compile(r"^(?:ل|الى|إلى|to\b)", re.IGNORECASE)


def _is_typing_request(flat: str) -> bool:
    match = _WRITE_VERB.match(flat)
    if match is None:
        return False
    return _RECIPIENT_MARKER.match(match.group("rest").strip()) is None


_OPEN_CHAT = re.compile(
    r"^\s*(?:افتح|روح|خش|دخل|open|go to|switch to)\s+"
    r"(?:ال|لل|ل)?(?:شات|محادثه|محادثة|chat|conversation|dm)\s*"
    r"(?:مع|with|ل|to)?\s*(?P<chat>.+?)\s*$",
    re.IGNORECASE,
)

_OPEN_APP = re.compile(
    r"^\s*(?:افتح|شغل|open|launch|start)\s+(?:ال)?(?:واتس|واتساب|واتس اب|whats\s?app)"
    r"(?:\s+(?:ديسكتوب|desktop|app))?\s*$",
    re.IGNORECASE,
)

_READ = re.compile(
    r"(?:اقرا|اقرأ|هات|وريني|read|show)"
    r"(?:\s+لي|\s+me)?\s+(?:the\s+)?(?:ال)?(?:اخر|اخيره|آخر|last|latest|recent)\s+"
    r"(?:ال)?(?:رسايل|رسائل|messages|msgs|شات|chat)",
    re.IGNORECASE,
)

_NOTIFICATIONS = re.compile(
    r"(?:مين\s+(?:بعتلي|كلمني|راسلني|بعت\s+لي)|"
    r"(?:في\s+)?حد\s+بعت|"
    r"اخر\s+(?:ال)?(?:اشعارات|رسايل\s+الاشعارات)|"
    r"who\s+(?:messaged|texted|wrote\s+to)\s+me|"
    r"any\s+new\s+messages|new\s+messages|my\s+notifications)",
    re.IGNORECASE,
)

_CAPABILITIES = re.compile(
    r"(?:بتعرف|تقدر|تعرف|ممكن)\s+(?:تعمل|تعملوا)\s+(?:ايه|إيه)|"
    r"what\s+can\s+you\s+do|your\s+capabilities",
    re.IGNORECASE,
)


def _clean(word: str) -> str:
    return word.strip().strip(_PUNCT).strip()


def normalize(text: str) -> str:
    return Normalized(text).text


def is_confirmation(text: str) -> bool:
    return _clean(normalize(text)) in CONFIRM_WORDS


def is_cancellation(text: str) -> bool:
    return _clean(normalize(text)) in CANCEL_WORDS


def parse_intent(text: str) -> Intent:
    if not text or not text.strip():
        return Intent(NONE)

    normalized = Normalized(text)
    flat = normalized.text

    if is_confirmation(text):
        return Intent(CONFIRM, matched="confirmation")
    if is_cancellation(text):
        return Intent(CANCEL, matched="cancellation")

    # Order matters: notifications before "read messages", and the app name
    # before "open chat", so "افتح واتساب" is not read as a chat named "واتساب".
    if _NOTIFICATIONS.search(flat):
        return Intent(NOTIFICATIONS_RECENT, matched="notifications")

    if _OPEN_APP.match(flat):
        return Intent(WHATSAPP_OPEN, matched="open app")

    match = _SEND_WITH_SEPARATOR.match(flat)
    if match:
        chat = normalized.group(match, "chat")
        message = normalized.group(match, "msg")
        if chat and message:
            if _is_typing_request(flat):
                return Intent(NONE)
            return Intent(WHATSAPP_SEND_MESSAGE, chat=chat, message=message, matched="send with separator")

    match = _SEND_TO_HIM.match(flat)
    if match:
        message = normalized.group(match, "msg")
        if message:
            return Intent(WHATSAPP_SEND_MESSAGE, chat="", message=message, confident=False, matched="send to last chat")

    match = _OPEN_CHAT.match(flat)
    if match:
        chat = normalized.group(match, "chat")
        if chat:
            return Intent(WHATSAPP_OPEN_CHAT, chat=chat, matched="open chat")

    match = _SEND_NO_SEPARATOR.match(flat)
    if match:
        chat = normalized.group(match, "chat")
        message = normalized.group(match, "msg")
        if len(normalize(chat).strip()) < 2 or normalize(chat) in _NOT_A_NAME:
            return Intent(NONE)
        if chat and message:
            if _is_typing_request(flat):
                return Intent(NONE)
            return Intent(WHATSAPP_SEND_MESSAGE, chat=chat, message=message, confident=False, matched="send without separator")

    if _READ.search(flat):
        return Intent(WHATSAPP_READ_MESSAGES, matched="read messages")

    if _CAPABILITIES.search(flat):
        return Intent(CAPABILITIES, matched="capabilities")

    return Intent(NONE)
