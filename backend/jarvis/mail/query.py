"""What a mail search actually asks the server for.

His sentence is not an IMAP search string, and the words that carry the asking
("هاتلي", "من فضلك", "please") are not in the mail. The terms come from the same
builder the web search uses - ``search_query.terms_of`` - so one filter decides what
the words of a question are, in both places.

Two things a mailbox search has that a web search does not: a sender and a subject.
"من أحمد" and "موضوع الفاتورة" (and their English forms) are read here and become a
``FROM`` or a ``SUBJECT`` criterion instead of loose words, because a search for the
word "أحمد" in every body returns his newsletters.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from jarvis.intelligence.search_query import MAX_TERMS, fold, terms_of

SENDER_MARKERS = ("from:", "from ", "من:", "من ", "sender:", "المرسل ")
SUBJECT_MARKERS = ("subject:", "subject ", "موضوع:", "موضوع ", "الموضوع ", "عنوان ")

MAX_MAIL_TERMS = 5


def _quote(value: str) -> str:
    """An IMAP quoted string: no quote or backslash can end it early."""
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _strip_marker(text: str, markers: tuple[str, ...]) -> tuple[str, str]:
    folded = fold(text)
    for marker in markers:
        position = folded.find(fold(marker))
        if position == 0:
            return text[len(marker):].strip(), "found"
    return text, ""


@dataclass(frozen=True)
class MailQuery:
    """The words, the sender, the subject, and the criteria they become."""

    raw: str
    terms: tuple[str, ...] = ()
    sender: str = ""
    subject: str = ""
    notes: tuple[str, ...] = field(default_factory=tuple)

    def criteria(self) -> str:
        """One IMAP search string. Empty parts contribute nothing; nothing left is ALL."""
        parts: list[str] = []
        if self.sender:
            parts.append(f'FROM "{_quote(self.sender)}"')
        if self.subject:
            parts.append(f'SUBJECT "{_quote(self.subject)}"')
        for term in self.terms:
            quoted = _quote(term)
            parts.append(f'OR (SUBJECT "{quoted}") (TEXT "{quoted}")')
        return " ".join(parts) or "ALL"

    def line(self, *, arabic: bool = True) -> str:
        shown = []
        if self.sender:
            shown.append(("من " if arabic else "from ") + self.sender)
        if self.subject:
            shown.append(("موضوع " if arabic else "subject ") + self.subject)
        shown.extend(self.terms)
        if not shown:
            return ""
        return ("بحثت في الميل بـ: " if arabic else "Searched the mail for: ") + " | ".join(shown)

    def public(self) -> dict[str, object]:
        return {
            "terms": list(self.terms),
            "sender": self.sender,
            "subject": self.subject,
            "criteria": self.criteria(),
        }


def build(text: str, *, limit: int = MAX_MAIL_TERMS) -> MailQuery:
    """His sentence as the mailbox search it becomes."""
    raw = " ".join(str(text or "").split())
    notes: list[str] = []
    working = raw
    sender = ""
    subject = ""

    stripped, marker = _strip_marker(working, SENDER_MARKERS)
    if marker and stripped:
        # "من أحمد" - the rest of that phrase is the sender, up to the next marker.
        head, _, tail = stripped.partition(" عن ")
        sender = head.strip()[:80]
        working = tail or ""
        notes.append("the sender was read as a sender, not as loose words")
    if not sender:
        stripped, marker = _strip_marker(working, SUBJECT_MARKERS)
        if marker and stripped:
            head, _, tail = stripped.partition(" من ")
            subject = head.strip()[:80]
            working = tail or ""
            notes.append("the subject was read as a subject")

    terms = terms_of(working, limit=min(limit, MAX_TERMS))
    if not terms and not sender and not subject:
        fallback = terms_of(raw, limit=min(limit, MAX_TERMS))
        terms = fallback
        notes.append("no terms survived the filler filter; the sentence was searched as written")
    return MailQuery(raw=raw, terms=tuple(terms), sender=sender, subject=subject, notes=tuple(notes))


def looks_like_uid(value: str) -> bool:
    """A message id from a listing is digits only, which is what IMAP calls it."""
    return bool(re.fullmatch(r"\d{1,12}", str(value or "").strip()))
