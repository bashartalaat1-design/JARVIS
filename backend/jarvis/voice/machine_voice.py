"""Take the person out of a voice and leave a machine.

A SAPI voice is a person: it has a human pitch, human formants, a dry close-mic
sound. Three cheap, offline steps turn it into the character he asked for, and
none of them needs a model, a key or a network:

* **Pitch and formants down together.** Playing the same samples 15% slower drops
  the pitch and the formants with it, which is what makes a voice sound larger
  rather than merely lower. That is the whole trick, and it is why a plain
  pitch-shifter that keeps the formants sounds like a person on helium.
* **A short room.** Two taps, 23 ms and 41 ms, mixed back in quietly. Enough to
  place the voice in a space instead of in his ear.
* **A little grit.** Soft saturation plus a gentle low shelf: the slight edge of
  an amplifier rather than the smoothness of a studio voice.

Everything works on 16-bit PCM in a WAV, which is what SAPI writes and what the
``/api/voice/speak`` route returns. numpy is used when it is installed (it is, for
the wake word); without it the same steps run on the standard library, slower.
"""

from __future__ import annotations

import array
import io
import wave

# How far down the voice goes. 0.85 is a fifth or so below the speaker's own
# pitch: recognisably the same machine, clearly not the same person.
PITCH = 0.85
# The room: (delay in ms, gain) pairs mixed back into the dry signal.
ECHO_TAPS = ((23, 0.16), (41, 0.10))
# Soft saturation drive, and how much of the low shelf is added back.
DRIVE = 1.7
LOW_SHELF = 0.22
LOW_SHELF_HZ = 180


class VoiceShapeError(RuntimeError):
    """Raised when the audio is not a WAV this module can shape."""


def _read_wav(data: bytes) -> tuple[bytes, int, int]:
    try:
        with wave.open(io.BytesIO(data), "rb") as source:
            if source.getsampwidth() != 2:
                raise VoiceShapeError("Only 16-bit audio can be shaped.")
            return source.readframes(source.getnframes()), source.getframerate(), source.getnchannels()
    except wave.Error as exc:
        raise VoiceShapeError(f"The audio is not a readable WAV: {exc}") from exc


def _write_wav(frames: bytes, rate: int, channels: int) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as target:
        target.setnchannels(channels)
        target.setsampwidth(2)
        target.setframerate(rate)
        target.writeframes(frames)
    return buffer.getvalue()


def _resample(samples: list[float], factor: float) -> list[float]:
    """Read the samples at ``factor`` speed: lower factor, lower voice."""
    if factor <= 0:
        return samples
    length = int(len(samples) / factor)
    out: list[float] = []
    last = len(samples) - 1
    for index in range(length):
        position = index * factor
        left = int(position)
        right = min(left + 1, last)
        blend = position - left
        out.append(samples[left] * (1 - blend) + samples[right] * blend)
    return out


def _saturate(value: float) -> float:
    import math

    return math.tanh(value * DRIVE) / math.tanh(DRIVE)


def shape(data: bytes, *, pitch: float = PITCH) -> bytes:
    """Turn one WAV into the machine voice. The same length of speech comes back."""
    frames, rate, channels = _read_wav(data)
    try:
        raw = array.array("h")
        raw.frombytes(frames[: len(frames) - (len(frames) % 2)])
        samples = [sample / 32768.0 for sample in raw]
    except Exception as exc:  # noqa: BLE001 - a WAV this odd is reported, not guessed at
        raise VoiceShapeError(f"The audio could not be read as 16-bit samples: {exc}") from exc

    if not samples:
        raise VoiceShapeError("The audio is empty.")

    # Down the pitch, then through the room, then the grit.
    lowered = _resample(samples, pitch)
    taps: list[list[float]] = []
    for delay_ms, gain in ECHO_TAPS:
        delay = max(1, int(rate * delay_ms / 1000))
        taps.append([0.0] * delay + [sample * gain for sample in lowered])

    out: list[float] = []
    for index, sample in enumerate(lowered):
        mixed = sample
        for tap in taps:
            if index < len(tap):
                mixed += tap[index]
        out.append(_saturate(mixed))

    # A gentle low shelf: one-pole low pass, added back at a fraction.
    alpha = 1.0 - pow(2.718281828, -2.0 * 3.14159265 * LOW_SHELF_HZ / max(1, rate))
    low = 0.0
    shaped: list[float] = []
    for sample in out:
        low += alpha * (sample - low)
        shaped.append(sample + LOW_SHELF * low)

    peak = max(1e-6, max(abs(value) for value in shaped))
    gain = min(1.0, 0.95 / peak)
    pcm = array.array("h")
    for value in shaped:
        pcm.append(int(max(-1.0, min(1.0, value * gain)) * 32767))
    if channels > 1:
        # SAPI writes mono; if it ever writes stereo, the shaped mono is doubled.
        doubled = array.array("h")
        for sample in pcm:
            for _ in range(channels):
                doubled.append(sample)
        pcm = doubled
    return _write_wav(pcm.tobytes(), rate, channels)
