"""Energy voice-activity detection, with no third-party imports.

The listener records after the wake word until the speaker stops talking. That
decision is made here, on plain Python floats, so it can be tested with
synthetic arrays and so nothing in this module needs numpy, a microphone or a
model to import.

Two ways in:

* ``UtteranceTracker`` consumes audio in small chunks and reports when the
  utterance is finished. The listener uses this one, because it must decide
  while the microphone is still running.
* ``segment_speech`` runs the same tracker over a whole array at once, which is
  what the tests use.

Energy is RMS per frame. The threshold adapts to the room: it is a multiple of
the quiet floor measured during the first frames, with a floor of its own so a
silent room does not make the detector trigger on a mouse click.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Sequence

FRAME_MS = 30
MIN_SPEECH_MS = 200
NOISE_FLOOR_FACTOR = 3.0
MIN_THRESHOLD = 0.006


def to_float(samples: Sequence[float] | Sequence[int]) -> list[float]:
    """Return mono float samples in -1..1 from int16 or float input.

    ``sounddevice`` hands over int16, numpy hands over its own scalars, tests
    hand over lists. int16 is divided by 32768, anything already fractional is
    passed through, and a float array that happens to exceed 1.0 (some drivers
    do this) is scaled down instead of being clipped to a square wave.
    """
    values = [float(value) for value in samples]
    if not values:
        return []
    peak = max(abs(value) for value in values)
    if peak > 1.5:  # int16 range seen as floats
        return [value / 32768.0 for value in values]
    return values


def rms(samples: Iterable[float]) -> float:
    total = 0.0
    count = 0
    for value in samples:
        total += value * value
        count += 1
    if not count:
        return 0.0
    return math.sqrt(total / count)


def estimate_noise_floor(samples: Sequence[float], *, sample_rate: int, frame_ms: int = FRAME_MS) -> float:
    """Median-ish quiet level of a buffer: the 20th percentile of frame energy."""
    frame_samples = max(1, sample_rate * frame_ms // 1000)
    energies = [
        rms(samples[start : start + frame_samples])
        for start in range(0, max(0, len(samples) - frame_samples + 1), frame_samples)
    ]
    if not energies:
        return 0.0
    energies.sort()
    return energies[max(0, int(len(energies) * 0.2) - 1)]


def threshold_for(noise_floor: float, *, factor: float = NOISE_FLOOR_FACTOR, minimum: float = MIN_THRESHOLD) -> float:
    """Speech threshold: loud enough compared with the room, never near zero."""
    return max(minimum, noise_floor * factor)


@dataclass
class UtteranceStatus:
    """What the tracker concluded after one chunk."""

    done: bool = False
    reason: str = ""  # "silence" | "max" | "nospeech" | "stopped"
    speech_ms: int = 0
    silence_ms: int = 0
    elapsed_ms: int = 0


class UtteranceTracker:
    """Consume audio chunk by chunk; say when the speaker has finished.

    The rule the listener promises: keep recording until ``silence_ms`` of
    quiet follows speech, and never longer than ``max_ms``. Two extra stops
    keep a false wake from hanging the microphone: nothing said at all within
    ``speech_start_timeout_ms``, and an explicit ``stop()`` from the caller.
    """

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        threshold: float = MIN_THRESHOLD,
        silence_ms: int = 1200,
        max_ms: int = 15000,
        frame_ms: int = FRAME_MS,
        min_speech_ms: int = MIN_SPEECH_MS,
        speech_start_timeout_ms: int = 4000,
    ):
        self.sample_rate = sample_rate
        self.threshold = max(0.0, float(threshold))
        self.silence_ms = max(0, int(silence_ms))
        self.max_ms = max(self.silence_ms + frame_ms, int(max_ms))
        self.frame_ms = max(1, int(frame_ms))
        self.min_speech_ms = max(0, int(min_speech_ms))
        self.speech_start_timeout_ms = max(0, int(speech_start_timeout_ms))

        self._frame_samples = max(1, self.sample_rate * self.frame_ms // 1000)
        self._samples: list[float] = []
        self._pending: list[float] = []
        self._speech_ms = 0
        self._silence_ms = 0
        self._elapsed_ms = 0
        self._last_speech_end = 0
        self._started = False
        self._status = UtteranceStatus()

    # -- state ------------------------------------------------------------
    @property
    def status(self) -> UtteranceStatus:
        return self._status

    @property
    def has_speech(self) -> bool:
        return self._speech_ms >= self.min_speech_ms

    def stop(self) -> UtteranceStatus:
        """Close the utterance from outside (the listener is shutting down)."""
        self._status = UtteranceStatus(True, "stopped", self._speech_ms, self._silence_ms, self._elapsed_ms)
        return self._status

    # -- audio ------------------------------------------------------------
    def audio(self) -> list[float]:
        """The utterance so far, with the trailing silence trimmed off.

        Nothing that never became speech is returned: a click, a door, or the
        tail of the wake word is not something to transcribe.
        """
        if not self._started or not self.has_speech:
            return []
        return list(self._samples[: self._last_speech_end])

    def feed(self, chunk: Sequence[float] | Sequence[int]) -> UtteranceStatus:
        """Add audio and return the running decision."""
        if self._status.done:
            return self._status

        self._pending.extend(to_float(chunk))

        while len(self._pending) >= self._frame_samples:
            frame = self._pending[: self._frame_samples]
            del self._pending[: self._frame_samples]
            self._consume_frame(frame)
            if self._status.done:
                return self._status

        return self._status

    def _consume_frame(self, frame: Sequence[float]) -> None:
        self._samples.extend(frame)
        self._elapsed_ms += self.frame_ms
        level = rms(frame)

        if level >= self.threshold:
            self._speech_ms += self.frame_ms
            self._silence_ms = 0
            self._started = True
            self._last_speech_end = len(self._samples)
        else:
            if self._started:
                self._silence_ms += self.frame_ms

        if self._elapsed_ms >= self.max_ms:
            self._status = UtteranceStatus(True, "max", self._speech_ms, self._silence_ms, self._elapsed_ms)
            return

        if self.has_speech and self._silence_ms >= self.silence_ms:
            self._status = UtteranceStatus(True, "silence", self._speech_ms, self._silence_ms, self._elapsed_ms)
            return

        if not self.has_speech and self._elapsed_ms >= self.speech_start_timeout_ms:
            self._status = UtteranceStatus(True, "nospeech", self._speech_ms, self._silence_ms, self._elapsed_ms)


def segment_speech(
    samples: Sequence[float] | Sequence[int],
    *,
    sample_rate: int = 16000,
    threshold: float = MIN_THRESHOLD,
    silence_ms: int = 1200,
    max_ms: int = 15000,
    frame_ms: int = FRAME_MS,
) -> tuple[list[float], str]:
    """Split a finished buffer into the utterance and the reason it ended."""
    tracker = UtteranceTracker(
        sample_rate=sample_rate,
        threshold=threshold,
        silence_ms=silence_ms,
        max_ms=max_ms,
        frame_ms=frame_ms,
    )
    tracker.feed(samples)
    if not tracker.status.done:
        tracker.stop()
    reason = tracker.status.reason
    if reason == "stopped" and not tracker.has_speech:
        # The buffer ran out before the start timeout, and it never held speech.
        reason = "nospeech"
    return tracker.audio(), reason


def tone(seconds: float, *, sample_rate: int = 16000, amplitude: float = 0.3, frequency: float = 220.0) -> list[float]:
    """A sine burst, for tests and for the listener's own self-check."""
    count = int(seconds * sample_rate)
    return [amplitude * math.sin(2 * math.pi * frequency * index / sample_rate) for index in range(count)]


def silence(seconds: float, *, sample_rate: int = 16000) -> list[float]:
    return [0.0] * int(seconds * sample_rate)
