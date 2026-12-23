"""Speech from the machine's own voice, offline, with no key and no service.

Windows ships voices. They are on disk, they work with the network unplugged, and
they cost nothing: ``System.Speech.Synthesis`` (SAPI 5) has been part of Windows
since Vista, and on Windows 11 the same interface reaches the OneCore neural
voices Narrator uses. That is what this module speaks with, through PowerShell,
so nothing has to be installed and no package is added to requirements.txt.

The voice it picks is the machine's, not a person's: a male SAPI voice where one
is installed, and the caller then runs it through ``machine_voice`` to take the
human warmth out. If Windows has no voice for the language, this raises and the
caller says so in one line instead of falling back to an online service.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

# SAPI voice names, most machine-sounding first. Windows installs a subset of
# these depending on the language packs; the picker takes the first one present.
SAPI_VOICES: dict[str, tuple[str, ...]] = {
    "ar": ("Microsoft Shakir", "Microsoft Naayf", "Microsoft Hoda"),
    "en": ("Microsoft David Desktop", "Microsoft Mark", "Microsoft George", "Microsoft Zira Desktop"),
}
# What to use when the requested language has no voice installed.
SAPI_FALLBACK = ("Microsoft David Desktop", "Microsoft Zira Desktop")

ENV_VOICE = "JARVIS_VOICE"

# -53 hundredths of a percent is SAPI's floor; slower also reads as more deliberate.
RATE = -2
VOLUME = 100


class LocalVoiceUnavailable(RuntimeError):
    """Raised when the machine has no voice this module can use."""


def _powershell() -> str | None:
    return shutil.which("powershell") or shutil.which("pwsh")


def available() -> bool:
    return _powershell() is not None


def installed_voices() -> list[str]:
    """The SAPI voices on this machine, by name. Empty when PowerShell is missing."""
    binary = _powershell()
    if binary is None:
        return []
    script = (
        "Add-Type -AssemblyName System.Speech;"
        "(New-Object System.Speech.Synthesis.SpeechSynthesizer).GetInstalledVoices()"
        " | ForEach-Object { $_.VoiceInfo.Name }"
    )
    try:
        done = subprocess.run([binary, "-NoProfile", "-Command", script],
                              capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return []
    text = done.stdout.decode("utf-8", "replace")
    return [line.strip() for line in text.splitlines() if line.strip()]


def pick_voice(text: str, wanted: str = "") -> str:
    """The voice name to speak ``text`` with: his choice, else the machine's own."""
    asked = (wanted or os.environ.get(ENV_VOICE, "")).strip()
    if asked:
        return asked
    language = "ar" if re.search(r"[\u0600-\u06FF]", text or "") else "en"
    return SAPI_VOICES.get(language, SAPI_FALLBACK)[0]


def build_command(text_file: str, wav_file: str, voice: str) -> list[str]:
    """The PowerShell that turns one text file into one WAV file.

    Kept as a pure function so the command can be tested without a microphone, a
    speaker, or Windows.
    """
    binary = _powershell() or "powershell"
    script = (
        "Add-Type -AssemblyName System.Speech;"
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        f"try {{ $s.SelectVoice('{voice}') }} catch {{ }};"
        f"$s.Rate = {RATE}; $s.Volume = {VOLUME};"
        f"$s.SetOutputToWaveFile('{wav_file}');"
        f"$s.Speak([IO.File]::ReadAllText('{text_file}', [Text.Encoding]::UTF8));"
        "$s.Dispose()"
    )
    return [binary, "-NoProfile", "-Command", script]


def speak_wav(text: str, voice: str = "") -> bytes:
    """Speak the text with the machine's own voice and return the WAV bytes."""
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if not clean:
        raise LocalVoiceUnavailable("There is no text to speak.")
    if not available():
        raise LocalVoiceUnavailable("Windows speech is not reachable: no powershell on this machine.")
    chosen = pick_voice(clean, voice)
    with tempfile.TemporaryDirectory(prefix="jarvis-voice-") as folder:
        text_file = Path(folder) / "say.txt"
        wav_file = Path(folder) / "say.wav"
        # A BOM keeps PowerShell's ReadAllText on UTF-8 for Arabic.
        text_file.write_text(clean[:2000], encoding="utf-8-sig")
        try:
            done = subprocess.run(build_command(str(text_file), str(wav_file), chosen),
                                  capture_output=True, timeout=60)
        except (OSError, subprocess.SubprocessError) as exc:
            raise LocalVoiceUnavailable(f"The local voice could not run: {exc}") from exc
        if done.returncode != 0 or not wav_file.exists():
            detail = (done.stderr or b"").decode("utf-8", "replace").strip().splitlines()
            raise LocalVoiceUnavailable(
                "The local voice failed"
                + (f": {detail[-1][:160]}" if detail else "")
                + f" (voice {chosen!r})."
            )
        audio = wav_file.read_bytes()
    if not audio:
        raise LocalVoiceUnavailable("The local voice produced no audio.")
    return audio
