"""Making the file: where it goes, what it is called, and what the reply says.

A document is written once, into the app's own documents folder, under a name
that is never already taken: creating a file is auto tier because nothing is
destroyed, and the one thing that would break that is overwriting something he
already had. So a second deck about the same subject becomes "الطاقة 2.pptx",
never a replacement.

The file is only built from an outline he has already agreed to: his own points,
or the headings we offered him in one question and he accepted. A request with a
topic and nothing else comes back as that question instead of a half-empty deck.
"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jarvis.core.config import settings
from jarvis.documents.build import PACKAGES, build, is_arabic
from jarvis.documents.outline import (
    DOCUMENT,
    KINDS,
    PRESENTATION,
    SPREADSHEET,
    SUFFIXES,
    Outline,
    kind_word,
    plan_for,
)

DOCUMENTS_FOLDER = "documents"
PENDING_TTL_SECONDS = 900
MAX_PENDING = 32


def documents_dir() -> Path:
    """Where JARVIS writes what it makes for him: data/documents."""
    return Path(settings.data_dir) / DOCUMENTS_FOLDER


def _slug(text: str, *, limit: int = 48) -> str:
    cleaned = "".join(character if character.isalnum() or character in " -_." else " " for character in str(text or ""))
    cleaned = " ".join(cleaned.split()).strip(" .")
    return cleaned[:limit] or "document"


def unique_path(title: str, suffix: str, *, directory: Path | None = None) -> Path:
    """A path that is not already taken. Never overwrites, never asks."""
    folder = Path(directory) if directory is not None else documents_dir()
    folder.mkdir(parents=True, exist_ok=True)
    base = _slug(title)
    candidate = folder / f"{base}{suffix}"
    counter = 2
    while candidate.exists():
        candidate = folder / f"{base} {counter}{suffix}"
        counter += 1
    return candidate


def count_label(kind: str, arabic: bool) -> str:
    if kind == PRESENTATION:
        return "سلايد" if arabic else "slides"
    if kind == SPREADSHEET:
        return "صف" if arabic else "rows"
    return "سطر" if arabic else "lines"


def _counts(kind: str, info: dict[str, Any]) -> int:
    if kind == PRESENTATION:
        return int(info.get("slides") or 0)
    if kind == SPREADSHEET:
        return int(info.get("rows") or 0)
    return int(info.get("lines") or 0)


def question_for(outline: Outline, arabic: bool) -> str:
    """One short question, with the structure we would use as the default."""
    headings = "، ".join(outline.headings()[:6]) if arabic else ", ".join(outline.headings()[:6])
    word = kind_word(outline.instruction, outline.kind)
    if arabic:
        return (
            f"عايز أعمل {word} عن «{outline.title}». "
            f"هعمله بالعناوين دي: {headings}. "
            "ابعتلي النقاط اللي عايزها، أو قولي «اعمله» وأنا أعمله بالعناوين دي."
        )
    return (
        f"I can build a {word} about \"{outline.title}\". "
        f"I would use these headings: {headings}. "
        "Send me the points you want, or say \"go ahead\" and I will use these headings."
    )


@dataclass(frozen=True)
class Pending:
    """A document waiting on one answer: build it, or open the one just built."""

    mode: str  # "create" | "open"
    kind: str = ""
    outline: Outline | None = None
    path: str = ""
    created_at: float = 0.0


class PendingDocuments:
    """One pending document per conversation, dropped when it goes stale."""

    def __init__(self, ttl: float = PENDING_TTL_SECONDS):
        self._ttl = ttl
        self._items: dict[str, Pending] = {}
        self._lock = threading.Lock()

    def remember(self, conversation_id: str, pending: Pending) -> None:
        with self._lock:
            if len(self._items) >= MAX_PENDING:
                oldest = min(self._items, key=lambda key: self._items[key].created_at)
                self._items.pop(oldest, None)
            self._items[conversation_id] = Pending(
                mode=pending.mode,
                kind=pending.kind,
                outline=pending.outline,
                path=pending.path,
                created_at=pending.created_at or time.time(),
            )

    def peek(self, conversation_id: str) -> Pending | None:
        with self._lock:
            pending = self._items.get(conversation_id)
        if pending is None:
            return None
        if time.time() - pending.created_at > self._ttl:
            with self._lock:
                self._items.pop(conversation_id, None)
            return None
        return pending

    def take(self, conversation_id: str) -> Pending | None:
        pending = self.peek(conversation_id)
        with self._lock:
            self._items.pop(conversation_id, None)
        return pending

    def forget(self, conversation_id: str) -> None:
        with self._lock:
            self._items.pop(conversation_id, None)


def create(kind: str, instruction: str, *, directory: Path | None = None) -> dict[str, Any]:
    """Build one file from his instruction, or ask the one question first.

    The result is the shape every tool answers in: ``status`` plus the facts the
    reply needs. ``needs_detail`` is not a failure - it is the request coming back
    with the structure it would use, so nothing half-empty is written.
    """
    if kind not in KINDS:
        return {"status": "failed", "reason": "unknown_kind", "message": f"Unknown document kind: {kind}"}
    text = " ".join(str(instruction or "").split()).strip()
    arabic = is_arabic(text)
    if not text:
        return {
            "status": "failed",
            "reason": "empty",
            "kind": kind,
            "message": "قولي إيه اللي عايزه في الملف." if arabic else "Tell me what the file should contain.",
        }

    outline = plan_for(kind, text)
    if not outline.enough:
        return {
            "status": "needs_detail",
            "kind": kind,
            "topic": outline.topic,
            "title": outline.title,
            "proposed": list(outline.headings()),
            "question": question_for(outline, arabic),
            "outline": outline,
        }

    path = unique_path(outline.title, SUFFIXES[kind], directory=directory)
    try:
        info = build(outline, path)
    except ImportError as exc:  # the package this file type needs is not installed
        package = PACKAGES.get(kind, "")
        return {
            "status": "failed",
            "reason": "missing_package",
            "kind": kind,
            "package": package,
            "message": f"محتاج باكدج {package}: pip install {package}",
        }
    except Exception as exc:  # noqa: BLE001 - a broken template must not crash the turn
        return {"status": "failed", "reason": "build_failed", "kind": kind, "message": str(exc)[:300]}

    return {
        "status": "ok",
        "kind": kind,
        "path": str(path),
        "title": outline.title,
        "count": _counts(kind, info),
        "unit_ar": count_label(kind, True),
        "unit_en": count_label(kind, False),
        "notes": int(info.get("notes") or 0),
        "slides": int(info.get("slides") or 0),
        "sections": int(info.get("sections") or 0),
        "detail": {"outline_headings": outline.headings(), **info},
    }


def build_pending(pending: Pending) -> dict[str, Any]:
    """Build the file for an outline he has just approved."""
    if pending.outline is None:
        return {"status": "failed", "reason": "nothing_pending"}
    outline = pending.outline
    path = unique_path(outline.title, SUFFIXES[outline.kind])
    try:
        info = build(outline, path)
    except ImportError:
        package = PACKAGES.get(outline.kind, "")
        return {
            "status": "failed",
            "reason": "missing_package",
            "kind": outline.kind,
            "package": package,
            "message": f"محتاج باكدج {package}: pip install {package}",
        }
    except Exception as exc:  # noqa: BLE001
        return {"status": "failed", "reason": "build_failed", "kind": outline.kind, "message": str(exc)[:300]}
    return {
        "status": "ok",
        "kind": outline.kind,
        "path": str(path),
        "title": outline.title,
        "count": _counts(outline.kind, info),
        "unit_ar": count_label(outline.kind, True),
        "unit_en": count_label(outline.kind, False),
        "notes": int(info.get("notes") or 0),
        "slides": int(info.get("slides") or 0),
        "sections": int(info.get("sections") or 0),
        "detail": {"outline_headings": outline.headings(), **info},
    }


def inside_documents(path: str | Path) -> bool:
    """True only for a file in the folder JARVIS writes into."""
    try:
        resolved = Path(path).expanduser().resolve()
        root = documents_dir().resolve()
    except (OSError, RuntimeError):
        return False
    return resolved == root or root in resolved.parents


def open_path(path: str | Path) -> dict[str, Any]:
    """Open the file JARVIS just made, and nothing else.

    Only a path inside the documents folder is opened: a tool that opens any path
    it is handed is a tool that opens anything the model was told to open.
    """
    if not path:
        return {"status": "failed", "reason": "no_path"}
    if not inside_documents(path):
        return {"status": "refused", "reason": "outside_documents", "path": str(path)}
    target = Path(path).expanduser().resolve()
    if not target.exists():
        return {"status": "failed", "reason": "missing", "path": str(target)}
    opener = getattr(os, "startfile", None)
    if opener is None:
        return {"status": "failed", "reason": "not_windows", "path": str(target)}
    try:
        opener(str(target))
    except OSError as exc:
        return {"status": "failed", "reason": str(exc)[:200], "path": str(target)}
    return {"status": "ok", "path": str(target)}


def describe(result: dict[str, Any], *, arabic: bool = True) -> str:
    """The sentence he reads after a document request. Written by code, not the model."""
    status = str(result.get("status") or "")
    kind = str(result.get("kind") or "")
    if status == "needs_detail":
        question = str(result.get("question") or "")
        if question:
            return question
        return "قولي النقاط اللي عايزها في الملف." if arabic else "Tell me the points you want in it."

    if status == "failed":
        reason = str(result.get("reason") or "")
        if reason == "missing_package":
            package = str(result.get("package") or "")
            if arabic:
                return f"محتاج باكدج {package} قبل ما أقدر أعمل الملف: pip install {package}"
            return f"I need the {package} package before I can build that: pip install {package}"
        if reason == "empty":
            return str(result.get("message") or ("قولي إيه اللي عايزه في الملف." if arabic else "Tell me what it should contain."))
        if arabic:
            return f"حاولت أعمل الملف بس ماقدرتش: {str(result.get('message') or '')[:160]}"
        return f"I tried to build the file but could not: {str(result.get('message') or '')[:160]}"

    if status == "ok":
        count = int(result.get("count") or 0)
        unit = str(result.get("unit_ar") if arabic else result.get("unit_en") or "")
        path = str(result.get("path") or "")
        notes = int(result.get("notes") or 0)
        if arabic:
            sentence = f"عملت {_kind_label(kind, True)}: {count} {unit}."
            if notes:
                sentence += " وحطيت ملاحظات المتحدث في السلايدات."
            sentence += f"\n{path}\nأفتحه؟"
            return sentence
        sentence = f"Built the {_kind_label(kind, False)}: {count} {unit}."
        if notes:
            sentence += " Speaker notes are on the slides."
        sentence += f"\n{path}\nWant me to open it?"
        return sentence

    return "تم." if arabic else "Done."


def _kind_label(kind: str, arabic: bool) -> str:
    if arabic:
        return {PRESENTATION: "العرض", DOCUMENT: "المستند", SPREADSHEET: "الشيت"}.get(kind, "الملف")
    return {PRESENTATION: "presentation", DOCUMENT: "document", SPREADSHEET: "spreadsheet"}.get(kind, "file")
