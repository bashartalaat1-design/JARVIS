"""His standing instructions, kept in his own words, in one small JSON file.

Two rules decide everything here.

**The sentence, not the meaning.** What is stored is what he said: "من دلوقتي لو
قلتلك افتح يوتيوب افتحه في كروم". Nothing rewrites it, summarises it, or turns
it into a rule with fields. A preference this module invented would be a
preference he never gave, and the prompt would carry it as if he had.

**Local only.** The file sits in the data folder beside the audit log and the
conversation memory. Nothing is sent anywhere: the preferences reach the model
only as part of the prompt he already sends, to the provider he already chose.

The store is a plain list so it can be read and edited by hand:

    [{"key": "...", "value": "...", "source_text": "...", "created_at": "..."}]

A new preference goes to the front. The prompt takes the newest 15, which is
what keeps a long history from crowding out the tools it sits next to.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# The prompt carries at most this many preferences, newest first.
MAX_PROMPT_LINES = 15
# One standing instruction is a sentence or two. A pasted page is not one.
MAX_VALUE_CHARS = 400
# Where it came from: the message he sent, kept so a saved line can be traced back.
MAX_SOURCE_CHARS = 1000
# A cap on the file itself, so a bug in a loop cannot grow it without end.
MAX_ENTRIES = 200

_SLUG_DROP = re.compile(r"[^\w\u0600-\u06ff\s-]", re.UNICODE)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _slug(sentence: str) -> str:
    """A short stable key from the sentence: the first words, joined by dashes.

    Whole words only, so a key reads as the start of what he said instead of
    stopping in the middle of one.
    """
    cleaned = _SLUG_DROP.sub(" ", sentence).strip()
    parts: list[str] = []
    for word in cleaned.split():
        if len(parts) >= 10 or len("-".join([*parts, word])) > 60:
            break
        parts.append(word)
    return "-".join(parts) or "preference"


@dataclass(frozen=True)
class Preference:
    """One standing instruction, exactly as it was saved."""

    key: str
    value: str
    source_text: str
    created_at: str

    def as_dict(self) -> dict[str, str]:
        return {
            "id": self.key,
            "key": self.key,
            "value": self.value,
            "source_text": self.source_text,
            "created_at": self.created_at,
        }


def _parse(item: Any) -> Preference | None:
    if not isinstance(item, dict):
        return None
    value = str(item.get("value") or "").strip()
    if not value:
        return None
    key = str(item.get("key") or "").strip() or _slug(value)
    return Preference(
        key=key,
        value=value[:MAX_VALUE_CHARS],
        source_text=str(item.get("source_text") or value)[:MAX_SOURCE_CHARS],
        created_at=str(item.get("created_at") or ""),
    )


class PreferenceStore:
    """The preferences file: read it, add to it, delete from it, format it."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    # -- reading ----------------------------------------------------------
    def all(self) -> list[Preference]:
        """Every saved preference, newest first."""
        with self._lock:
            return self._read()

    def _read(self) -> list[Preference]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            # A missing file is an empty list. A file that will not parse is left
            # alone rather than overwritten: his sentences are not ours to lose.
            return []
        if isinstance(raw, dict):  # a hand-written {"preferences": [...]}
            raw = raw.get("preferences")
        if not isinstance(raw, list):
            return []
        items = [preference for preference in (_parse(item) for item in raw) if preference is not None]
        return items[:MAX_ENTRIES]

    def _write(self, items: list[Preference]) -> None:
        payload = [
            {
                "key": item.key,
                "value": item.value,
                "source_text": item.source_text,
                "created_at": item.created_at,
            }
            for item in items[:MAX_ENTRIES]
        ]
        text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        # Write beside the file and move it into place, so a crash mid-write
        # leaves the old file whole instead of a half-written one.
        handle, temporary = tempfile.mkstemp(dir=str(self.path.parent), prefix=".preferences-", suffix=".json")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                stream.write(text)
            os.replace(temporary, self.path)
        except OSError:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise

    # -- writing ----------------------------------------------------------
    def add(self, value: str, *, source_text: str = "", key: str = "") -> Preference:
        """Save one sentence, at the front. Saving the same sentence twice keeps one."""
        sentence = " ".join(str(value or "").split())[:MAX_VALUE_CHARS].strip()
        if not sentence:
            raise ValueError("There is nothing to remember.")
        source = " ".join(str(source_text or sentence).split())[:MAX_SOURCE_CHARS]
        with self._lock:
            items = self._read()
            chosen = (key or _slug(sentence)).strip()[:60] or _slug(sentence)
            # The same instruction said again replaces the old copy and moves to
            # the front, so the newest wording is the one the prompt carries.
            kept = [item for item in items if item.key != chosen and item.value != sentence]
            saved = Preference(key=chosen, value=sentence, source_text=source, created_at=_now())
            self._write([saved, *kept])
        return saved

    def delete(self, reference: str) -> bool:
        """Remove one preference by its key, or by the sentence itself."""
        wanted = str(reference or "").strip()
        if not wanted:
            return False
        with self._lock:
            items = self._read()
            kept = [item for item in items if item.key != wanted and item.value != wanted]
            if len(kept) == len(items):
                return False
            self._write(kept)
        return True

    def clear(self) -> int:
        """Forget all of them. Returns how many were removed."""
        with self._lock:
            items = self._read()
            if items:
                self._write([])
        return len(items)

    # -- the prompt -------------------------------------------------------
    def prompt_lines(self, limit: int = MAX_PROMPT_LINES) -> list[str]:
        """The newest few, one line each, as the prompt prints them."""
        return [item.value for item in self.all()[: max(0, int(limit))]]
