"""Actions he told JARVIS to do once, kept so the next time it just does them.

The rule is narrow on purpose. What is stored is the sentence he said, exactly,
next to the tool call that sentence produced. A later message is only matched
when it is the same request, word for word after normalising case, spacing and
punctuation - not when it is merely similar. A near match is a different
instruction, and a different instruction is his to give, not the store's to
override.

Nothing in the never tier is learned: a sentence that would have been refused
cannot become a habit. Nothing is learned until the action actually ran, so a
tool that failed or asked a question leaves no habit behind.

The file is `data/learned_actions.json`, beside `preferences.json` and with the
same discipline: a plain JSON list, newest first, written whole through a
temporary file, and a file that will not parse is left alone rather than
overwritten.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

MAX_ENTRIES = 200
MAX_SENTENCE_CHARS = 400
MAX_ARGUMENT_CHARS = 120
MAX_TEXT_CHARS = 2000
MAX_STEPS = 4

_SPACES = re.compile(r"\s+")
_DROP = re.compile(r"[^\w\u0600-\u06ff ]+", re.UNICODE)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _key(sentence: str) -> str:
    """The sentence as it is compared: same words, same order, nothing else."""
    flat = _DROP.sub(" ", str(sentence or "")).casefold()
    return _SPACES.sub(" ", flat).strip()


@dataclass(frozen=True)
class LearnedAction:
    """One sentence he said, and the call it ran."""

    key: str
    sentence: str
    tool: str
    tool_argument: str = ""
    chat: str = ""
    text: str = ""
    steps: tuple[Mapping[str, str], ...] = field(default_factory=tuple)
    created_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.key,
            "key": self.key,
            "sentence": self.sentence,
            "tool": self.tool,
            "tool_argument": self.tool_argument,
            "chat": self.chat,
            "text": self.text,
            "steps": [dict(step) for step in self.steps],
            "created_at": self.created_at,
        }

    @property
    def tools(self) -> list[str]:
        if self.steps:
            return [str(step.get("tool") or "") for step in self.steps]
        return [self.tool] if self.tool not in {"", "none"} else []

    def turn(self) -> dict[str, Any]:
        """The stored call, in the shape a model turn has, so the same branches run it."""
        if self.steps:
            return {
                "reply": "تمام.",
                "tool": "none",
                "tool_argument": "",
                "chat": "",
                "text": "",
                "steps": [dict(step) for step in self.steps[:MAX_STEPS]],
            }
        return {
            "reply": "تمام.",
            "tool": self.tool,
            "tool_argument": self.tool_argument,
            "chat": self.chat,
            "text": self.text,
            "steps": [],
        }


def _parse_steps(raw: Any) -> tuple[Mapping[str, str], ...]:
    steps: list[dict[str, str]] = []
    if isinstance(raw, (list, tuple)):
        for item in raw:
            if not isinstance(item, Mapping):
                continue
            tool = str(item.get("tool") or "").strip()
            if not tool or tool == "none":
                continue
            steps.append(
                {
                    "tool": tool,
                    "tool_argument": str(item.get("tool_argument") or "")[:MAX_ARGUMENT_CHARS],
                    "chat": str(item.get("chat") or "")[:MAX_ARGUMENT_CHARS],
                    "text": str(item.get("text") or "")[:MAX_TEXT_CHARS],
                }
            )
            if len(steps) >= MAX_STEPS:
                break
    return tuple(steps)


def _parse(item: Any) -> LearnedAction | None:
    if not isinstance(item, dict):
        return None
    sentence = str(item.get("sentence") or "").strip()
    tool = str(item.get("tool") or "").strip()
    steps = _parse_steps(item.get("steps"))
    # A plan keeps its tools in the steps and leaves "tool" as "none".
    if not sentence or not steps and (not tool or tool == "none"):
        return None
    return LearnedAction(
        key=str(item.get("key") or _key(sentence)),
        sentence=sentence[:MAX_SENTENCE_CHARS],
        tool=tool,
        tool_argument=str(item.get("tool_argument") or "")[:MAX_ARGUMENT_CHARS],
        chat=str(item.get("chat") or "")[:MAX_ARGUMENT_CHARS],
        text=str(item.get("text") or "")[:MAX_TEXT_CHARS],
        steps=steps,
        created_at=str(item.get("created_at") or ""),
    )


class LearnedActionStore:
    """The learned actions: read, add, forget, and match a sentence."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    # -- reading ----------------------------------------------------------
    def all(self) -> list[LearnedAction]:
        with self._lock:
            return self._read()

    def _read(self) -> list[LearnedAction]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if isinstance(raw, dict):
            raw = raw.get("learned_actions")
        if not isinstance(raw, list):
            return []
        items = [item for item in (_parse(entry) for entry in raw) if item is not None]
        return items[:MAX_ENTRIES]

    def _write(self, items: list[LearnedAction]) -> None:
        payload = [
            {
                "key": item.key,
                "sentence": item.sentence,
                "tool": item.tool,
                "tool_argument": item.tool_argument,
                "chat": item.chat,
                "text": item.text,
                "steps": [dict(step) for step in item.steps],
                "created_at": item.created_at,
            }
            for item in items[:MAX_ENTRIES]
        ]
        text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        handle, temporary = tempfile.mkstemp(dir=str(self.path.parent), prefix=".learned-", suffix=".json")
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
    def learn(
        self,
        sentence: str,
        *,
        tool: str,
        tool_argument: str = "",
        chat: str = "",
        text: str = "",
        steps: Iterable[Mapping[str, str]] = (),
    ) -> LearnedAction:
        """Remember one sentence and the call it ran. The same sentence keeps one row."""
        said = _SPACES.sub(" ", str(sentence or "")).strip()[:MAX_SENTENCE_CHARS]
        name = str(tool or "").strip()
        parsed = _parse_steps(list(steps))
        if not said or not parsed and (not name or name == "none"):
            raise ValueError("There is nothing to learn.")
        key = _key(said)
        if not key:
            raise ValueError("There is nothing to learn.")
        with self._lock:
            kept = [item for item in self._read() if item.key != key]
            saved = LearnedAction(
                key=key,
                sentence=said,
                tool=name,
                tool_argument=str(tool_argument or "")[:MAX_ARGUMENT_CHARS],
                chat=str(chat or "")[:MAX_ARGUMENT_CHARS],
                text=str(text or "")[:MAX_TEXT_CHARS],
                steps=parsed,
                created_at=_now(),
            )
            self._write([saved, *kept])
        return saved

    def forget(self, reference: str) -> bool:
        wanted = str(reference or "").strip()
        if not wanted:
            return False
        with self._lock:
            items = self._read()
            kept = [item for item in items if item.key != wanted and item.sentence != wanted]
            if len(kept) == len(items):
                return False
            self._write(kept)
        return True

    def clear(self) -> int:
        with self._lock:
            items = self._read()
            if items:
                self._write([])
        return len(items)

    # -- using ------------------------------------------------------------
    def match(self, sentence: str) -> LearnedAction | None:
        """The learned action for this exact request, or None.

        Only the same request matches. "افتح يوتيوب" and "افتح يوتيوب في كروم" are
        two different instructions, and the second one is his to give.
        """
        wanted = _key(sentence)
        if not wanted:
            return None
        for item in self.all():
            if item.key == wanted:
                return item
        return None
