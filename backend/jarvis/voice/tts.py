from __future__ import annotations

import re
from io import BytesIO

import edge_tts


class VoiceUnavailable(RuntimeError):
    """Raised when the online neural voice service cannot create audio."""


def choose_voice(text: str) -> str:
    if re.search(r"[\u0600-\u06FF]", text):
        return "ar-EG-ShakirNeural"
    return "en-US-GuyNeural"


async def synthesize_speech(text: str) -> tuple[bytes, str]:
    clean_text = re.sub(r"\s+", " ", text).strip()
    if not clean_text:
        raise VoiceUnavailable("There is no text to speak.")

    voice = choose_voice(clean_text)
    audio = BytesIO()
    try:
        communicate = edge_tts.Communicate(
            clean_text[:2000],
            voice,
            rate="+0%",
            volume="+0%",
        )
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio":
                audio.write(chunk["data"])
    except Exception as exc:
        raise VoiceUnavailable("The online speech service could not generate audio.") from exc

    data = audio.getvalue()
    if not data:
        raise VoiceUnavailable("The speech service returned no audio.")
    return data, voice
