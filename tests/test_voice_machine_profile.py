"""The voice he hears, and the reason the listener will not start.

The voice: the machine's own offline voice by default, shaped into something built
rather than born. edge-tts is no longer on the default path; it is reachable only
by asking for it (JARVIS_VOICE_PROVIDER=edge), which is what these tests hold.

The 503: three different failures used to arrive as one bare status. A missing
package, a model that is not where the code looks, and a microphone that will not
open are now three different one-line reasons, in the body and in the log.
"""

import io
import math
import os
import struct
import unittest
import wave

from jarvis.api.voice_listen_api import refusal_line
from jarvis.voice import machine_voice, tts
from jarvis.voice import local_tts


def tone_wav(seconds: float = 0.4, rate: int = 22050, freq: float = 220.0) -> bytes:
    buffer = io.BytesIO()
    frames = b"".join(
        struct.pack("<h", int(12000 * math.sin(2 * math.pi * freq * index / rate)))
        for index in range(int(rate * seconds))
    )
    with wave.open(buffer, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(rate)
        target.writeframes(frames)
    return buffer.getvalue()


def read_wav(data: bytes) -> tuple[list[int], int]:
    with wave.open(io.BytesIO(data), "rb") as source:
        rate = source.getframerate()
        raw = source.readframes(source.getnframes())
    return list(struct.unpack(f"<{len(raw) // 2}h", raw)), rate


class MachineVoiceTests(unittest.TestCase):
    def test_the_shaped_voice_is_deeper_than_the_one_that_went_in(self):
        original = tone_wav(freq=220.0)
        shaped = machine_voice.shape(original)
        before, rate_before = read_wav(original)
        after, rate_after = read_wav(shaped)
        self.assertEqual(rate_before, rate_after)

        def magnitude(samples, rate, freq):
            real = sum(sample * math.cos(2 * math.pi * freq * i / rate) for i, sample in enumerate(samples))
            imag = sum(sample * math.sin(2 * math.pi * freq * i / rate) for i, sample in enumerate(samples))
            return math.hypot(real, imag)

        # 220 Hz went in. After the drop, the energy at the new lower pitch
        # (220 x 0.85 = 187 Hz) is the one that dominates, and the original tone
        # is weaker than it was.
        lowered = magnitude(after, rate_after, 187.0) / max(1.0, magnitude(after, rate_after, 220.0))
        original_ratio = magnitude(before, rate_before, 187.0) / max(1.0, magnitude(before, rate_before, 220.0))
        self.assertGreater(lowered, original_ratio)
        self.assertGreater(len(after), 0)

    def test_it_comes_back_as_a_wav_the_browser_can_play(self):
        shaped = machine_voice.shape(tone_wav())
        with wave.open(io.BytesIO(shaped), "rb") as source:
            self.assertEqual(source.getsampwidth(), 2)
            self.assertGreater(source.getnframes(), 0)

    def test_it_does_not_clip(self):
        shaped = machine_voice.shape(tone_wav())
        samples, _ = read_wav(shaped)
        self.assertLessEqual(max(abs(sample) for sample in samples), 32767)

    def test_audio_it_cannot_read_is_reported(self):
        with self.assertRaises(machine_voice.VoiceShapeError):
            machine_voice.shape(b"not a wav at all")


class LocalVoiceTests(unittest.TestCase):
    def test_the_command_asks_windows_for_its_own_voice(self):
        command = local_tts.build_command("in.txt", "out.wav", "Microsoft David Desktop")
        script = command[-1]
        self.assertIn("System.Speech", script)
        self.assertIn("Microsoft David Desktop", script)
        self.assertIn("SetOutputToWaveFile('out.wav')", script)
        self.assertIn("ReadAllText('in.txt'", script)

    def test_the_voice_pick_is_the_machine_s_own(self):
        self.assertEqual(local_tts.pick_voice("Hello"), "Microsoft David Desktop")
        self.assertEqual(local_tts.pick_voice("أهلاً"), "Microsoft Shakir")

    def test_his_choice_wins(self):
        self.assertEqual(local_tts.pick_voice("Hello", wanted="Microsoft Mark"), "Microsoft Mark")


class VoiceProfileTests(unittest.TestCase):
    def setUp(self):
        for key in ("JARVIS_VOICE_PROVIDER", "JARVIS_VOICE_PROFILE"):
            os.environ.pop(key, None)
        self.addCleanup(os.environ.pop, "JARVIS_VOICE_PROVIDER", None)
        self.addCleanup(os.environ.pop, "JARVIS_VOICE_PROFILE", None)

    def test_the_default_is_the_machine_voice_offline(self):
        self.assertEqual(tts.voice_provider(), "local")
        self.assertEqual(tts.voice_profile(), "machine")

    def test_the_plain_profile_is_the_same_voice_without_the_shaping(self):
        os.environ["JARVIS_VOICE_PROFILE"] = "plain"
        self.assertEqual(tts.voice_profile(), "plain")
        self.assertFalse(tts.VOICE_PROFILES["plain"]["shape"])

    def test_an_unknown_profile_falls_back_to_the_machine_one(self):
        os.environ["JARVIS_VOICE_PROFILE"] = "something-else"
        self.assertEqual(tts.voice_profile(), "machine")

    def test_the_profiles_are_listed_with_the_one_in_use(self):
        listed = tts.profiles()
        self.assertEqual({item["name"] for item in listed}, {"machine", "plain"})
        self.assertTrue([item for item in listed if item["in_use"]][0]["name"] == "machine")


class ListenRefusalTests(unittest.TestCase):
    """The 503 body says which failure it was, in one line."""

    def test_a_missing_dependency_names_the_dependency(self):
        status = {"state": "error", "missing": ["sounddevice (microphone capture and playback)"],
                  "cause": "missing dependency or model: sounddevice (microphone capture and playback)"}
        line = refusal_line(status)
        self.assertIn("sounddevice", line)
        self.assertIn("missing dependency or model", line)

    def test_a_microphone_that_will_not_open_says_so(self):
        status = {"state": "error", "missing": [],
                  "cause": "microphone: the microphone 3 did not open: Invalid device"}
        self.assertEqual(refusal_line(status), "microphone: the microphone 3 did not open: Invalid device")

    def test_an_old_status_without_a_cause_still_says_something_useful(self):
        self.assertEqual(refusal_line({"state": "error", "missing": [], "error": "boom"}), "boom")
        self.assertIn("no reason", refusal_line({"state": "error"}))

    def test_the_route_answers_503_with_the_cause_in_the_body(self):
        from fastapi import HTTPException

        from jarvis.api.voice_listen_api import build_listen_router

        class Refusing:
            def start(self):
                return {"state": "error", "missing": [], "cause": "microphone: nothing to open"}

            def status(self):
                return self.start()

        routes = {}
        for entry in build_listen_router(Refusing()).routes:
            for method in entry.methods:
                routes[(entry.path, method)] = entry.endpoint
        with self.assertRaises(HTTPException) as caught:
            routes[("/api/voice/listen/start", "POST")]()
        self.assertEqual(caught.exception.status_code, 503)
        detail = caught.exception.detail
        self.assertIn("microphone", detail["cause"])
        self.assertEqual(detail["reason"], "device_unavailable")


class DeviceCheckTests(unittest.TestCase):
    def test_the_device_check_never_swaps_the_microphone(self):
        from jarvis.voice.listener import device_problem

        # On this machine sounddevice is absent, which the dependency check owns;
        # the device check stays quiet rather than reporting a second cause.
        self.assertEqual(device_problem(""), "")


if __name__ == "__main__":
    unittest.main()
