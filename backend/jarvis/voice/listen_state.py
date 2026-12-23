"""The listener's state machine, its event bus, and the SSE wire format.

Kept apart from the audio code so the interface can be built and tested
against the real state machine without a microphone: the routes and the
background listener both talk to one ``ListenStore``, and the store is the only
thing that decides which state follows which.

States, and what the interface shows for each:

    off        the listener is not running
    starting   loading the wake-word model and the speech model, opening the mic
    idle       the mic is open, waiting for "Hey JARVIS"
    listening  the wake word fired, recording the sentence
    thinking   the sentence was transcribed, waiting for the answer
    speaking   the answer is being spoken
    error      something is missing or failed; ``last_error`` says what

Events on the stream, so the interface can animate on what actually happened
instead of on a timer:

    state       {state, device, last_transcript, last_error, missing, ...}
    wake        {model, at, threshold}  the wake word fired, before any transcript
    level       {level}  microphone loudness while listening, ~12 times a second
    partial     {text}  a partial transcript, if the speech model streams one
    transcript  {text, language}  the sentence that was recognised
    heartbeat   a comment line every 15 s, so a proxy keeps the connection open

``wake`` is the one the interface animates on: it arrives the instant the wake
word is recognised, while the sentence is still being recorded, so the orb can
burst before there is anything to show.
"""
from __future__ import annotations

import json
import queue
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

HEARTBEAT_SECONDS = 15.0
SUBSCRIBER_QUEUE_SIZE = 64


class ListenState(str, Enum):
    OFF = "off"
    STARTING = "starting"
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    ERROR = "error"


# off -> starting -> idle <-> listening -> thinking -> speaking -> idle, and
# error is reachable from anywhere because a device can disappear mid-sentence.
ALLOWED_TRANSITIONS: dict[ListenState, frozenset[ListenState]] = {
    ListenState.OFF: frozenset({ListenState.STARTING, ListenState.ERROR}),
    ListenState.STARTING: frozenset({ListenState.IDLE, ListenState.ERROR, ListenState.OFF}),
    # A question can also arrive without a wake word (typed in the interface), so
    # idle may go straight to thinking; every other edge is the spoken path.
    ListenState.IDLE: frozenset(
        {
            ListenState.LISTENING,
            ListenState.THINKING,
            ListenState.STARTING,
            ListenState.OFF,
            ListenState.ERROR,
        }
    ),
    ListenState.LISTENING: frozenset(
        {ListenState.THINKING, ListenState.IDLE, ListenState.ERROR, ListenState.OFF}
    ),
    ListenState.THINKING: frozenset(
        {ListenState.SPEAKING, ListenState.IDLE, ListenState.ERROR, ListenState.OFF}
    ),
    ListenState.SPEAKING: frozenset({ListenState.IDLE, ListenState.ERROR, ListenState.OFF}),
    ListenState.ERROR: frozenset({ListenState.STARTING, ListenState.OFF, ListenState.ERROR}),
}

UI_STATES = (ListenState.IDLE, ListenState.LISTENING, ListenState.THINKING, ListenState.SPEAKING)


class InvalidTransition(RuntimeError):
    """Raised when a state change would make the machine lie about itself."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class ListenEvent:
    name: str
    data: dict[str, Any]
    event_id: str = ""
    at: float = field(default_factory=time.time)


def format_sse(event: ListenEvent) -> str:
    """One server-sent event block: ``event:``, optional ``id:``, ``data:``.

    ``json.dumps`` already escapes newlines, so a transcript can never break out
    of its ``data:`` line and inject a second event. The block ends with the
    blank line the format requires.
    """
    lines = [f"event: {event.name}"]
    if event.event_id:
        lines.append(f"id: {event.event_id}")
    payload = json.dumps(event.data, ensure_ascii=False, separators=(",", ":"), sort_keys=False)
    for line in payload.splitlines() or ["{}"]:
        lines.append(f"data: {line}")
    return "\n".join(lines) + "\n\n"


def heartbeat_sse() -> str:
    """A comment line: ignored by EventSource, keeps proxies from closing."""
    return ": heartbeat\n\n"


class ListenStore:
    """One listener's state, its subscribers, and the events they receive."""

    def __init__(self, *, state: ListenState = ListenState.OFF):
        self._lock = threading.Lock()
        self._state = state
        self._device = ""
        self._device_index: int | None = None
        self._last_transcript = ""
        self._last_transcript_at = ""
        self._last_language = ""
        self._last_error = ""
        self._missing: list[str] = []
        self._detail = ""
        self._since = _now_iso()
        self._subscribers: set[queue.Queue] = set()
        self._sequence = 0

    # -- reads ------------------------------------------------------------
    @property
    def state(self) -> ListenState:
        with self._lock:
            return self._state

    @property
    def last_error(self) -> str:
        with self._lock:
            return self._last_error

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "state": self._state.value,
                "since": self._since,
                "device": self._device,
                "device_index": self._device_index,
                "last_transcript": self._last_transcript,
                "last_transcript_at": self._last_transcript_at,
                "language": self._last_language,
                "last_error": self._last_error,
                "missing": list(self._missing),
                "detail": self._detail,
            }

    # -- writes -----------------------------------------------------------
    def set_device(self, name: str, index: int | None = None) -> None:
        with self._lock:
            self._device = name
            self._device_index = index

    def set_missing(self, missing: list[str]) -> None:
        with self._lock:
            self._missing = list(missing)

    def set_transcript(self, text: str, *, language: str = "") -> None:
        with self._lock:
            self._last_transcript = text
            self._last_language = language
            self._last_transcript_at = _now_iso()
            self._last_error = ""

    def transition(self, new_state: ListenState, *, detail: str = "", error: str = "") -> ListenState:
        """Move to ``new_state``, or raise if the machine does not allow it.

        Moving to the state it is already in refreshes the detail (a new error
        message while already in error) and is not an error itself.
        """
        if not isinstance(new_state, ListenState):
            new_state = ListenState(str(new_state))

        with self._lock:
            if new_state is not self._state:
                allowed = ALLOWED_TRANSITIONS.get(self._state, frozenset())
                if new_state not in allowed:
                    raise InvalidTransition(f"{self._state.value} -> {new_state.value} is not allowed")
                self._state = new_state
                self._since = _now_iso()
            if detail:
                self._detail = detail
            if error:
                self._last_error = error
            elif new_state is not ListenState.ERROR:
                self._last_error = ""
            event_data = {
                "state": self._state.value,
                "since": self._since,
                "device": self._device,
                "device_index": self._device_index,
                "last_transcript": self._last_transcript,
                "last_error": self._last_error,
                "missing": list(self._missing),
                "detail": self._detail,
            }
            self._sequence += 1
            event_id = str(self._sequence)

        self._publish(ListenEvent("state", event_data, event_id))
        return new_state

    def fail(self, message: str, *, missing: list[str] | None = None) -> ListenState:
        """Put the listener in error with a message that names the problem."""
        if missing is not None:
            self.set_missing(missing)
        try:
            return self.transition(ListenState.ERROR, detail=message, error=message)
        except InvalidTransition:  # pragma: no cover - every state allows error
            with self._lock:
                self._last_error = message
            return self._state

    def wake(self, *, model: str = "", threshold: float = 0.0) -> None:
        """Announce the wake word on its own event, ahead of the state change.

        The interface triggers the burst on this event, not on ``listening``:
        it names the moment the word was heard, which is what the animation is
        for.
        """
        self._publish(
            ListenEvent(
                "wake",
                {"model": model, "threshold": threshold, "at": _now_iso()},
            )
        )

    def level(self, value: float) -> None:
        """One microphone loudness reading, 0..1, for the listening waveform.

        Sent from the listener's thread about twelve times a second: enough for
        a smooth orb, cheap enough to send over a local socket.
        """
        self._publish(ListenEvent("level", {"level": round(max(0.0, min(1.0, float(value))), 4)}))

    def partial(self, text: str) -> None:
        self._publish(ListenEvent("partial", {"text": text}))

    def transcript(self, text: str, *, language: str = "") -> None:
        self.set_transcript(text, language=language)
        self._publish(ListenEvent("transcript", {"text": text, "language": language}))

    # -- subscribers ------------------------------------------------------
    def subscribe(self) -> queue.Queue:
        subscriber: queue.Queue = queue.Queue(maxsize=SUBSCRIBER_QUEUE_SIZE)
        with self._lock:
            self._subscribers.add(subscriber)
        return subscriber

    def unsubscribe(self, subscriber: queue.Queue) -> None:
        with self._lock:
            self._subscribers.discard(subscriber)

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    def _publish(self, event: ListenEvent) -> None:
        with self._lock:
            subscribers = list(self._subscribers)
        for subscriber in subscribers:
            try:
                subscriber.put_nowait(event)
            except queue.Full:
                # A browser tab that stopped reading must not grow the listener's
                # memory: drop its oldest event and keep the newest one.
                try:
                    subscriber.get_nowait()
                    subscriber.put_nowait(event)
                except (queue.Empty, queue.Full):
                    pass
