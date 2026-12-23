from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from io import BytesIO
from pathlib import Path

from jarvis.voice import local_tts, machine_voice

try:  # edge-tts is only needed by the online profile now
    import edge_tts
except Exception:  # noqa: BLE001 - the default voice does not need it
    edge_tts = None


class VoiceUnavailable(RuntimeError):
    """Raised when no voice could produce audio."""


# Two profiles, one place to change the voice.
#
# "machine" is the default and the one he asked for: the machine's own offline
# voice, pushed down and processed into something built rather than born.
# "plain" is the same offline voice untouched, for when the machine one is too
# much on a given day.
VOICE_PROFILES: dict[str, dict[str, object]] = {
    "machine": {"local": True, "shape": True, "label": "machine voice (offline)"},
    "plain": {"local": True, "shape": False, "label": "plain local voice (offline)"},
}
DEFAULT_PROFILE = "machine"

# The online neural voice is still here, but only when he asks for it by name:
# JARVIS_VOICE_PROVIDER=edge. It is not the default path any more.
EDGE_VOICES: dict[str, dict[str, str]] = {
    "ar": {"voice": "ar-EG-ShakirNeural", "rate": "-8%", "pitch": "-8Hz"},
    "en": {"voice": "en-GB-RyanNeural", "rate": "-8%", "pitch": "-6Hz"},
}

ENV_PROFILE = "JARVIS_VOICE_PROFILE"
ENV_PROVIDER = "JARVIS_VOICE_PROVIDER"
ENV_VOICE = local_tts.ENV_VOICE
ENV_RATE = "JARVIS_VOICE_RATE"
ENV_PITCH = "JARVIS_VOICE_PITCH"
ENV_FX = "JARVIS_VOICE_FX"


def _language(text: str) -> str:
    return "ar" if re.search(r"[\u0600-\u06FF]", text) else "en"


def voice_provider() -> str:
    """``local`` (the default) or ``edge``, when he asked for the online voice."""
    return (os.environ.get(ENV_PROVIDER, "local").strip().lower() or "local")


def voice_profile() -> str:
    """Which of the built profiles to speak with. The machine voice by default."""
    wanted = (os.environ.get(ENV_PROFILE, "").strip().lower() or DEFAULT_PROFILE)
    return wanted if wanted in VOICE_PROFILES else DEFAULT_PROFILE


def choose_voice(text: str) -> str:
    """The name of the voice that will speak this text."""
    if voice_provider() == "edge":
        profile = EDGE_VOICES[_language(text)]
        return os.environ.get(ENV_VOICE, "").strip() or profile["voice"]
    return local_tts.pick_voice(text)


def profiles() -> list[dict[str, object]]:
    """What the interface can offer, and which one is in use."""
    current = voice_profile()
    return [
        {"name": name, "label": str(settings.get("label") or name), "in_use": name == current}
        for name, settings in VOICE_PROFILES.items()
    ]


# -- the online voice, opt-in only -----------------------------------------
def _rate(text: str) -> str:
    return os.environ.get(ENV_RATE, "").strip() or EDGE_VOICES[_language(text)]["rate"]


def _pitch(text: str) -> str:
    return os.environ.get(ENV_PITCH, "").strip() or EDGE_VOICES[_language(text)]["pitch"]


def _fx_enabled() -> bool:
    return os.environ.get(ENV_FX, "1").strip().lower() not in {"0", "off", "false", "no"}


def _ffmpeg() -> str | None:
    return shutil.which("ffmpeg")


def _shape_audio(raw: bytes) -> bytes:
    binary = _ffmpeg()
    if binary is None or not _fx_enabled():
        return raw
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "in.mp3"
        target = Path(tmp) / "out.mp3"
        source.write_bytes(raw)
        command = [
            binary, "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(source),
            "-af", "highpass=f=110,acompressor=threshold=-18dB:ratio=3:attack=8:release=120,"
                   "aecho=0.7:0.5:18:0.12,volume=1.05",
            "-codec:a", "libmp3lame", "-b:a", "96k",
            str(target),
        ]
        try:
            subprocess.run(command, check=True, capture_output=True, timeout=25)
        except Exception:
            return raw
        shaped = target.read_bytes()
        return shaped or raw


async def _edge_speech(text: str) -> tuple[bytes, str]:
    if edge_tts is None:
        raise VoiceUnavailable("The online voice was asked for, but edge-tts is not installed.")
    voice = choose_voice(text)
    audio = BytesIO()
    try:
        communicate = edge_tts.Communicate(
            text[:2000], voice, rate=_rate(text), pitch=_pitch(text), volume="+0%"
        )
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio":
                audio.write(chunk["data"])
    except Exception as exc:
        raise VoiceUnavailable("The online speech service could not generate audio.") from exc
    data = audio.getvalue()
    if not data:
        raise VoiceUnavailable("The speech service returned no audio.")
    return _shape_audio(data), voice


# -- the one place a reply becomes audio -----------------------------------
async def synthesize_speech(text: str) -> tuple[bytes, str]:
    """The audio for one reply, and the name of the voice that made it.

    Default path: the machine's own offline voice, shaped into the machine
    profile. No network, no key, nothing to install.
    """
    clean_text = re.sub(r"\s+", " ", text).strip()
    if not clean_text:
        raise VoiceUnavailable("There is no text to speak.")

    if voice_provider() == "edge":
        return await _edge_speech(clean_text)

    voice = choose_voice(clean_text)
    try:
        audio = local_tts.speak_wav(clean_text, voice=voice)
    except local_tts.LocalVoiceUnavailable as exc:
        raise VoiceUnavailable(str(exc)) from exc

    if VOICE_PROFILES[voice_profile()].get("shape"):
        try:
            audio = machine_voice.shape(audio)
        except machine_voice.VoiceShapeError:
            # The voice still speaks; it just speaks plainly rather than not at all.
            return audio, voice
    return audio, voice
