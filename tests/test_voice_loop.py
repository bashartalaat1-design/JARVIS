"""The always-on loop, proven without a microphone.

Wake -> listen -> transcribe -> chat -> speak -> idle, with the wake word stopping
the speech when he talks over it, a short spoken answer, and a state the interface
can show at every step. Every part that would touch a device is injected here.
"""
from __future__ import annotations

import unittest

from jarvis.voice.listener import SPOKEN_REPLY_CHARS, WakeWordListener, spoken_part
from jarvis.voice.listen_state import ListenState


class FakeSpotter:
    def __init__(self, hits):
        self.hits = list(hits)
        self.model_name = "fake"

    def feed(self, frame):
        return bool(self.hits.pop(0)) if self.hits else False

    def reset(self):
        return None


class LoopCase(unittest.TestCase):
    def build(self, *, hits=None, reply="الموديل جاهز وفيه 15 جزء.", fail_speak=False):
        spoken: list[str] = []
        asked: list[str] = []
        listener = WakeWordListener.__new__(WakeWordListener)

        class Config:
            sample_rate = 16000
            vad_silence_ms = 1200
            max_utterance_ms = 15000
            wake_model = "fake"
            wake_threshold = 0.5
            stt_model = "small"
            conversation_id = "voice"
            speak_reply = True
            api_base = "http://127.0.0.1:8765"

        from jarvis.voice.listen_state import ListenStore

        listener.config = Config()
        listener.store = ListenStore()
        # The real loop is already idle when a sentence arrives; a fresh store is off.
        listener.store.transition(ListenState.STARTING, detail="test")
        listener.store.transition(ListenState.IDLE, detail="test")
        listener.audit = lambda event, detail=None: None
        listener._spotter = FakeSpotter(hits if hits is not None else [False])
        listener._transcriber = type("T", (), {"transcribe": lambda self, audio, sample_rate=16000: ("اعمل موديل للذرة", "ar")})()
        listener._chat = lambda text: (asked.append(text), reply)[1]

        def speak(text):
            if fail_speak:
                raise RuntimeError("no speaker")
            spoken.append(text)
            return True

        listener._speak_text = speak
        listener._to = lambda state, detail="": listener.store.transition(state, detail=detail)
        listener._next_frame = lambda timeout=0.2: None
        listener._stop = __import__("threading").Event()
        listener._speaking = __import__("threading").Event()
        listener._stop_speech = None
        listener.barged_in = 0
        listener._noise_frames = 0
        listener._noise_floor = 0.0
        listener._audit = listener.audit
        return listener, spoken, asked


class CycleTests(LoopCase):
    def test_a_transcript_runs_the_turn_and_speaks_the_answer(self):
        listener, spoken, asked = self.build()

        reply = listener.handle_utterance([0.2] * 8000)

        self.assertEqual(reply, "الموديل جاهز وفيه 15 جزء.")
        self.assertEqual(asked, ["اعمل موديل للذرة"])
        self.assertEqual(spoken, ["الموديل جاهز وفيه 15 جزء."])
        self.assertEqual(listener.store.state, ListenState.IDLE)

    def test_the_states_walk_from_thinking_to_speaking_and_back(self):
        listener, _spoken, _asked = self.build()
        seen: list[str] = []
        original = listener.store.transition

        def record(state, detail=""):
            seen.append(state.value)
            return original(state, detail=detail)

        listener.store.transition = record
        listener._to = record

        listener.handle_utterance([0.2] * 8000)

        self.assertEqual(seen[-3:], ["thinking", "speaking", "idle"])

    def test_a_long_answer_is_spoken_short_and_the_full_one_is_kept(self):
        long_reply = "أول جملة عن الموديل. " + ("تفصيل طويل جدا " * 60)
        listener, spoken, _asked = self.build(reply=long_reply)

        reply = listener.handle_utterance([0.2] * 8000)

        self.assertEqual(reply, long_reply)
        self.assertLessEqual(len(spoken[0]), SPOKEN_REPLY_CHARS)
        self.assertIn("أول جملة", spoken[0])

    def test_no_speech_after_the_wake_word_returns_to_idle_without_asking_anything(self):
        listener, spoken, asked = self.build()

        listener.handle_utterance([0.0] * 100)

        self.assertEqual(asked, [])
        self.assertEqual(spoken, [])
        self.assertEqual(listener.store.state, ListenState.IDLE)

    def test_a_dead_speaker_still_returns_the_answer(self):
        listener, _spoken, _asked = self.build(fail_speak=True)

        reply = listener.handle_utterance([0.2] * 8000)

        self.assertEqual(reply, "الموديل جاهز وفيه 15 جزء.")
        self.assertEqual(listener.store.state, ListenState.IDLE)


class BargeInTests(LoopCase):
    def test_the_wake_word_over_the_answer_stops_the_speech_and_listens(self):
        import threading

        listener, spoken, _asked = self.build(hits=[True, False])
        release = threading.Event()
        stopped: list[bool] = []

        def speak(text):
            # Real playback takes seconds; this holds it open so a frame can arrive.
            release.wait(2)
            spoken.append(text)
            return True

        listener._speak_text = speak
        listener._next_frame = lambda timeout=0.2: [0.1] * 1600

        def stop():
            stopped.append(True)
            release.set()

        listener._stop_speech = stop

        interrupted = listener._speak_and_watch("جملة طويلة تتقال")

        self.assertTrue(interrupted)
        self.assertTrue(stopped)
        self.assertEqual(listener._speaking.is_set(), False)

    def test_without_an_interruption_the_answer_plays_out(self):
        listener, _spoken, _asked = self.build(hits=[False, False, False])

        interrupted = listener._speak_and_watch("جملة")

        self.assertFalse(interrupted)


class SpokenPartTests(unittest.TestCase):
    def test_a_short_answer_is_said_whole(self):
        self.assertEqual(spoken_part("أهلاً"), "أهلاً")

    def test_a_long_answer_is_cut_at_a_sentence(self):
        text = "الجملة الأولى. " + "كلام كتير " * 80
        cut = spoken_part(text)
        self.assertLessEqual(len(cut), SPOKEN_REPLY_CHARS)
        self.assertTrue(cut.startswith("الجملة الأولى."))


if __name__ == "__main__":
    unittest.main()
