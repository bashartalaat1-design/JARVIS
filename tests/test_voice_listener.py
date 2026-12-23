"""The listener itself, with every heavy piece replaced by a fake.

No microphone, no openWakeWord, no faster-whisper, no numpy: the fakes stand in
for all of them, which is also the proof that this module imports and runs on a
machine where none of them is installed.
"""
import io
import threading
import time
import unittest
import wave
from unittest.mock import patch

from jarvis.security.permissions import ActionTier, decide, tier_for
from jarvis.voice import listener as listener_module
from jarvis.voice.listener import (
    DEFAULT_WAKE_MODEL,
    FRAME_SAMPLES,
    ListenerConfig,
    ListenerUnavailable,
    WakeWordListener,
    decode_audio,
    missing_dependencies,
    module_available,
    optional_dependencies,
    read_sse_reply,
    resolve_chat_endpoint,
    resolve_input_device,
    wake_engine,
)
from jarvis.voice.listen_state import ListenState, ListenStore
from jarvis.voice.vad import silence, tone

RATE = 16000


class FakeAudit:
    def __init__(self):
        self.events: list[tuple[str, dict]] = []

    def record(self, event_type, details):
        self.events.append((event_type, details))

    @property
    def types(self):
        return [event_type for event_type, _ in self.events]

    def details_for(self, event_type):
        return [details for name, details in self.events if name == event_type]


class FakeSpotter:
    name = "openwakeword"

    def __init__(self, hits=0, model="hey_jarvis_v0.1.onnx"):
        self.model_name = model
        self.remaining = hits
        self.feeds = 0
        self.resets = 0

    def feed(self, frame):
        self.feeds += 1
        if self.remaining > 0:
            self.remaining -= 1
            return True
        return False

    def reset(self):
        self.resets += 1


class FakeTranscriber:
    def __init__(self, text="افتح واتساب", language="ar"):
        self.text = text
        self.language = language
        self.calls = 0
        self.last_length = 0

    def transcribe(self, audio, *, sample_rate=RATE):
        self.calls += 1
        self.last_length = len(audio)
        return self.text, self.language


class FakeStream:
    def __init__(self):
        self.stopped = False
        self.closed = False

    def start(self):
        return None

    def stop(self):
        self.stopped = True

    def close(self):
        self.closed = True


def build(*, audit=None, store=None, config=None, spotter=None, transcriber=None, stream=None, chat=None, speak=None):
    return WakeWordListener(
        config=config or ListenerConfig(sample_rate=RATE, vad_silence_ms=1200, max_utterance_ms=15000),
        audit=audit if audit is not None else FakeAudit(),
        store=store or ListenStore(),
        spotter_factory=lambda cfg: spotter or FakeSpotter(),
        transcriber_factory=lambda cfg: transcriber or FakeTranscriber(),
        stream_factory=lambda cfg: stream or FakeStream(),
        chat=chat or (lambda text: "فتحت واتساب"),
        speak=speak or (lambda text: True),
    )


def wait_for(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


class DependencyTests(unittest.TestCase):
    def test_missing_packages_are_named_with_what_they_are_for(self):
        with patch.object(listener_module, "module_available", lambda name: False):
            missing = missing_dependencies()
        joined = " ".join(missing)
        self.assertIn("sounddevice (microphone capture and playback)", joined)
        self.assertIn("faster_whisper (local speech-to-text)", joined)
        self.assertIn("openwakeword", joined)
        self.assertIn("vosk", joined)

    def test_each_package_is_named_once(self):
        with patch.object(listener_module, "module_available", lambda name: False):
            missing = missing_dependencies()
        self.assertEqual(len(missing), len(set(missing)))
        self.assertEqual(sum("sounddevice" in item for item in missing), 1)

    def test_the_spoken_reply_has_its_own_list(self):
        with patch.object(listener_module, "module_available", lambda name: name != "miniaudio"):
            self.assertEqual(missing_dependencies(), [])
            self.assertIn("miniaudio", optional_dependencies()[0])

    def test_nothing_missing_when_everything_is_there(self):
        with patch.object(listener_module, "module_available", lambda name: True):
            self.assertEqual(missing_dependencies(), [])

    def test_the_vosk_fallback_names_its_model_when_openwakeword_is_absent(self):
        with patch.object(listener_module, "module_available", lambda name: name in {"numpy", "sounddevice", "faster_whisper", "miniaudio", "vosk"}):
            missing = missing_dependencies()
        self.assertEqual(len(missing), 1)
        self.assertIn("JARVIS_VOSK_MODEL", missing[0])

    def test_the_vosk_fallback_is_complete_with_a_model_folder(self):
        with patch.object(listener_module, "module_available", lambda name: name in {"numpy", "sounddevice", "faster_whisper", "miniaudio", "vosk"}):
            self.assertEqual(missing_dependencies(vosk_model=r"D:\models\vosk-ar"), [])

    def test_engine_prefers_openwakeword(self):
        with patch.object(listener_module, "module_available", lambda name: name in {"openwakeword", "vosk"}):
            self.assertEqual(wake_engine(), "openwakeword")

    def test_engine_falls_back_to_vosk(self):
        with patch.object(listener_module, "module_available", lambda name: name == "vosk"):
            self.assertEqual(wake_engine(), "vosk")

    def test_engine_is_empty_when_neither_is_installed(self):
        with patch.object(listener_module, "module_available", lambda name: False):
            self.assertEqual(wake_engine(), "")

    def test_a_forced_engine_wins(self):
        with patch.object(listener_module, "module_available", lambda name: True):
            self.assertEqual(wake_engine(prefer="vosk"), "vosk")

    def test_the_real_check_does_not_import_the_module(self):
        # find_spec only looks; importing sounddevice would open PortAudio.
        self.assertIn(module_available("sys"), (True,))
        self.assertFalse(module_available("a_module_that_does_not_exist_anywhere"))


class StatusTests(unittest.TestCase):
    def test_status_is_off_and_local_by_default(self):
        listener = build()
        status = listener.status()
        self.assertEqual(status["state"], "off")
        self.assertTrue(status["local_only"])
        self.assertFalse(status["audio_persisted"])
        self.assertFalse(status["running"])
        self.assertEqual(status["stt_language"], "auto")
        self.assertEqual(status["sample_rate"], 16000)
        self.assertEqual(status["stt_model"], "small")

    def test_status_names_the_wake_engine_in_use(self):
        with patch.object(listener_module, "module_available", lambda name: True):
            status = build().status()
        self.assertEqual(status["wake_word"]["engine"], "openwakeword")
        self.assertEqual(status["wake_word"]["model"], DEFAULT_WAKE_MODEL)

    def test_status_separates_what_blocks_a_start_from_what_only_mutes_the_reply(self):
        with patch.object(listener_module, "module_available", lambda name: name != "miniaudio"):
            status = build().status()
        self.assertEqual(status["missing"], [])
        self.assertIn("miniaudio", status["missing_optional"][0])

    def test_status_lists_what_is_missing(self):
        with patch.object(listener_module, "module_available", lambda name: False):
            status = build().status()
        self.assertTrue(status["missing"])
        self.assertIn("sounddevice", " ".join(status["missing"]))

    def test_status_carries_the_last_transcript(self):
        store = ListenStore()
        store.transcript("إيه الأخبار", language="ar")
        status = build(store=store).status()
        self.assertEqual(status["last_transcript"], "إيه الأخبار")
        self.assertEqual(status["language"], "ar")
        self.assertEqual(status["stt_language"], "auto")


class StartStopTests(unittest.TestCase):
    def test_start_refuses_with_the_missing_names_and_keeps_jarvis_running(self):
        audit = FakeAudit()
        with patch.object(listener_module, "module_available", lambda name: False):
            listener = build(audit=audit)
            status = listener.start()
        self.assertEqual(status["state"], "error")
        self.assertIn("sounddevice", status["last_error"])
        self.assertIn("voice_listen_unavailable", audit.types)
        self.assertFalse(status["running"])

    def test_start_then_stop_walks_the_state_machine(self):
        with patch.object(listener_module, "module_available", lambda name: True):
            listener = build()
            status = listener.start()
            self.assertIn(status["state"], ("starting", "idle"))
            self.assertTrue(wait_for(lambda: listener.status()["state"] == "idle"))
            stopped = listener.stop()
        self.assertEqual(stopped["state"], "off")
        self.assertFalse(stopped["running"])

    def test_start_is_recorded_in_the_audit(self):
        audit = FakeAudit()
        with patch.object(listener_module, "module_available", lambda name: True):
            listener = build(audit=audit)
            listener.start()
            wait_for(lambda: listener.status()["state"] == "idle")
            listener.stop()
        self.assertIn("voice_listen_start", audit.types)
        self.assertIn("voice_listen_stop", audit.types)
        self.assertTrue(audit.details_for("voice_listen_start")[0]["local_only"])

    def test_start_twice_does_not_open_two_threads(self):
        with patch.object(listener_module, "module_available", lambda name: True):
            listener = build()
            listener.start()
            wait_for(lambda: listener.status()["state"] == "idle")
            second = listener.start()
            self.assertEqual(second["state"], "idle")
            self.assertTrue(second["running"])
            listener.stop()

    def test_stop_when_never_started_is_harmless(self):
        self.assertEqual(build().stop()["state"], "off")

    def test_a_failing_model_is_reported_not_raised(self):
        def explode(config):
            raise ListenerUnavailable("The openWakeWord model 'hey_jarvis_v0.1.onnx' is not available")

        listener = WakeWordListener(
            config=ListenerConfig(sample_rate=RATE),
            audit=FakeAudit(),
            spotter_factory=explode,
            transcriber_factory=lambda cfg: FakeTranscriber(),
            stream_factory=lambda cfg: FakeStream(),
            chat=lambda text: "",
            speak=lambda text: True,
        )
        with patch.object(listener_module, "module_available", lambda name: True):
            listener.start()
            self.assertTrue(wait_for(lambda: listener.status()["state"] == "error"))
        self.assertIn("openWakeWord", listener.status()["last_error"])

    def test_a_refused_permission_never_opens_the_microphone(self):
        with patch("jarvis.voice.listener.decide") as decide_mock:
            decide_mock.return_value.allowed = False
            decide_mock.return_value.reason = "This action is in the never tier."
            listener = build()
            status = listener.start()
        self.assertEqual(status["state"], "error")
        self.assertIn("never tier", status["last_error"])


class WakePathTests(unittest.TestCase):
    def test_one_sentence_goes_all_the_way_through(self):
        audit = FakeAudit()
        transcriber = FakeTranscriber("افتح واتساب", "ar")
        spoken: list[str] = []
        stream = FakeStream()
        with patch.object(listener_module, "module_available", lambda name: True), patch.object(
            listener_module, "WAKE_COOLDOWN_MS", 0
        ):
            listener = build(
                audit=audit,
                spotter=FakeSpotter(hits=1),
                transcriber=transcriber,
                stream=stream,
                chat=lambda text: "فتحت واتساب",
                speak=lambda text: spoken.append(text) or True,
            )
            listener.start()
            self.assertTrue(wait_for(lambda: listener.status()["state"] == "idle"))

            # What the microphone would have handed over: the sentence, then quiet.
            for start in range(0, int(0.8 * RATE), FRAME_SAMPLES):
                listener._frames.put([int(value * 32767) for value in tone(FRAME_SAMPLES / RATE, amplitude=0.3)[:FRAME_SAMPLES]])
            for _ in range(20):
                listener._frames.put([0] * FRAME_SAMPLES)

            self.assertTrue(wait_for(lambda: listener.status()["last_transcript"] == "افتح واتساب"))
            self.assertTrue(wait_for(lambda: spoken == ["فتحت واتساب"]))
            self.assertEqual(listener.status()["state"], "idle")
            listener.stop()

        self.assertEqual(transcriber.calls, 1)
        self.assertGreater(transcriber.last_length, 0)
        self.assertTrue(stream.stopped)
        self.assertTrue(stream.closed)
        self.assertIn("voice_wake_word", audit.types)
        self.assertIn("voice_transcript", audit.types)


class WakeEventOrderTests(unittest.TestCase):
    def test_the_wake_event_arrives_before_the_listening_state(self):
        store = ListenStore()
        subscriber = store.subscribe()
        with patch.object(listener_module, "module_available", lambda name: True), patch.object(
            listener_module, "WAKE_COOLDOWN_MS", 0
        ):
            listener = build(store=store, spotter=FakeSpotter(hits=1))
            listener.start()
            self.assertTrue(wait_for(lambda: listener.status()["state"] == "idle"))
            for _ in range(10):
                listener._frames.put([int(value * 32767) for value in tone(FRAME_SAMPLES / RATE, amplitude=0.3)])
            for _ in range(20):
                listener._frames.put([0] * FRAME_SAMPLES)
            self.assertTrue(wait_for(lambda: listener.status()["last_transcript"]))
            listener.stop()

        events = []
        while True:
            try:
                events.append(subscriber.get_nowait())
            except Exception:
                break

        names = [event.name for event in events]
        self.assertIn("wake", names)
        # The orb gets real loudness while the sentence is recorded.
        self.assertIn("level", names)
        wake_at = names.index("wake")
        listening_at = next(
            index for index, event in enumerate(events) if event.name == "state" and event.data["state"] == "listening"
        )
        self.assertLess(wake_at, listening_at)
        # The burst fires on an event that carries no transcript yet.
        self.assertNotIn("text", events[wake_at].data)
        self.assertEqual(events[wake_at].data["model"], "hey_jarvis_v0.1.onnx")


class HandleUtteranceTests(unittest.TestCase):
    def test_a_transcript_is_kept_and_audited_without_the_audio(self):
        audit = FakeAudit()
        store = ListenStore()
        store.transition(ListenState.STARTING)
        store.transition(ListenState.IDLE)
        listener = build(audit=audit, store=store)
        reply = listener.handle_utterance(tone(1.0, amplitude=0.3))
        self.assertEqual(reply, "فتحت واتساب")
        self.assertEqual(store.snapshot()["last_transcript"], "افتح واتساب")
        self.assertIs(store.state, ListenState.IDLE)

        details = audit.details_for("voice_transcript")[0]
        self.assertEqual(details["text"], "افتح واتساب")
        self.assertFalse(details["audio_persisted"])
        self.assertEqual(details["language"], "ar")
        for name, payload in audit.events:
            for value in payload.values():
                self.assertNotIsInstance(value, (bytes, bytearray), f"{name} stored audio")
                self.assertNotIsInstance(value, list, f"{name} stored a sample buffer")

    def test_silence_after_the_wake_word_is_not_sent_to_the_model(self):
        audit = FakeAudit()
        called: list[str] = []
        listener = build(audit=audit, chat=lambda text: called.append(text) or "")
        self.assertIsNone(listener.handle_utterance([0.0] * 100))
        self.assertEqual(called, [])
        self.assertIn("voice_transcript_empty", audit.types)

    def test_an_empty_transcript_goes_no_further(self):
        audit = FakeAudit()
        called: list[str] = []
        listener = build(audit=audit, transcriber=FakeTranscriber("   ", ""), chat=lambda text: called.append(text) or "x")
        self.assertIsNone(listener.handle_utterance(tone(0.8, amplitude=0.3)))
        self.assertEqual(called, [])
        self.assertIn("voice_transcript_empty", audit.types)

    def test_the_transcript_reaches_the_chat_route_verbatim(self):
        seen: list[str] = []
        listener = build(chat=lambda text: seen.append(text) or "تمام")
        listener.handle_utterance(tone(0.8, amplitude=0.3))
        self.assertEqual(seen, ["افتح واتساب"])

    def test_a_failed_chat_request_is_reported_and_leaves_it_listening(self):
        audit = FakeAudit()
        store = ListenStore()
        store.transition(ListenState.STARTING)
        store.transition(ListenState.IDLE)

        def explode(text):
            raise ListenerUnavailable("connection refused")

        listener = build(audit=audit, store=store, chat=explode)
        self.assertIsNone(listener.handle_utterance(tone(0.8, amplitude=0.3)))
        self.assertIn("voice_chat_failed", audit.types)
        self.assertIs(store.state, ListenState.IDLE)
        self.assertIn("chat request failed", store.snapshot()["detail"])

    def test_a_failed_playback_still_keeps_the_answer(self):
        audit = FakeAudit()
        store = ListenStore()
        store.transition(ListenState.STARTING)
        store.transition(ListenState.IDLE)

        def explode(text):
            raise ListenerUnavailable("no output device")

        listener = build(audit=audit, store=store, speak=explode)
        reply = listener.handle_utterance(tone(0.8, amplitude=0.3))
        self.assertEqual(reply, "فتحت واتساب")
        self.assertIn("voice_playback_failed", audit.types)
        self.assertIs(store.state, ListenState.IDLE)

    def test_the_four_ui_states_are_walked_in_order(self):
        seen: list[str] = []
        store = ListenStore()
        store.transition(ListenState.STARTING)
        store.transition(ListenState.IDLE)
        subscriber = store.subscribe()

        listener = build(store=store)
        listener.handle_utterance(tone(0.8, amplitude=0.3))

        while True:
            try:
                event = subscriber.get_nowait()
            except Exception:
                break
            if event.name == "state":
                seen.append(event.data["state"])
        self.assertEqual(seen, ["thinking", "speaking", "idle"])

    def test_a_stop_mid_turn_does_not_raise(self):
        store = ListenStore()
        store.transition(ListenState.STARTING)
        store.transition(ListenState.IDLE)

        def stop_during(text):
            store.transition(ListenState.OFF)
            return "تمام"

        listener = build(store=store, chat=stop_during)
        self.assertEqual(listener.handle_utterance(tone(0.8, amplitude=0.3)), "تمام")
        self.assertIs(store.state, ListenState.OFF)


class DeviceTests(unittest.TestCase):
    class FakeSoundDevice:
        def __init__(self, devices, default_index=0):
            self._devices = devices
            self.default = type("Default", (), {"device": (default_index, 1)})()

        def query_devices(self):
            return self._devices

    DEVICES = [
        {"name": "Speakers (Realtek)", "max_input_channels": 0},
        {"name": "Microphone (Realtek)", "max_input_channels": 2},
        {"name": "USB Microphone", "max_input_channels": 1},
    ]

    def test_the_system_default_is_used(self):
        module = self.FakeSoundDevice(self.DEVICES, default_index=1)
        self.assertEqual(resolve_input_device(module, ""), (1, "Microphone (Realtek)"))

    def test_a_default_output_device_falls_back_to_the_first_input(self):
        module = self.FakeSoundDevice(self.DEVICES, default_index=0)
        self.assertEqual(resolve_input_device(module, "")[0], 1)

    def test_an_index_is_honoured(self):
        self.assertEqual(resolve_input_device(self.FakeSoundDevice(self.DEVICES), "2"), (2, "USB Microphone"))

    def test_a_name_is_matched_case_insensitively(self):
        self.assertEqual(resolve_input_device(self.FakeSoundDevice(self.DEVICES), "usb micro")[0], 2)

    def test_an_output_device_index_is_refused_by_name(self):
        with self.assertRaises(ListenerUnavailable) as caught:
            resolve_input_device(self.FakeSoundDevice(self.DEVICES), "0")
        self.assertIn("not an input device", str(caught.exception))

    def test_an_unknown_name_says_which_setting_is_wrong(self):
        with self.assertRaises(ListenerUnavailable) as caught:
            resolve_input_device(self.FakeSoundDevice(self.DEVICES), "Blue Yeti")
        self.assertIn("JARVIS_MIC_DEVICE", str(caught.exception))

    def test_no_microphone_at_all_is_explained(self):
        module = self.FakeSoundDevice([{"name": "Speakers", "max_input_channels": 0}])
        with self.assertRaises(ListenerUnavailable) as caught:
            resolve_input_device(module, "")
        self.assertIn("No microphone", str(caught.exception))


class AudioDecodeTests(unittest.TestCase):
    def wav_bytes(self, samples, rate=24000):
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(rate)
            handle.writeframes(b"".join(int(sample * 32767).to_bytes(2, "little", signed=True) for sample in samples))
        return buffer.getvalue()

    def test_wav_is_decoded_with_the_standard_library(self):
        samples, rate = decode_audio(self.wav_bytes([0.0, 0.5, -0.5, 1.0]))
        self.assertEqual(rate, 24000)
        self.assertEqual(len(samples), 4)
        self.assertAlmostEqual(samples[1], 0.5, places=3)

    def test_stereo_is_mixed_down_to_mono(self):
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as handle:
            handle.setnchannels(2)
            handle.setsampwidth(2)
            handle.setframerate(RATE)
            frames = b"".join(int(0.5 * 32767).to_bytes(2, "little", signed=True) for _ in range(8))
            handle.writeframes(frames)
        samples, rate = decode_audio(buffer.getvalue())
        self.assertEqual(rate, RATE)
        self.assertEqual(len(samples), 4)

    def test_mp3_needs_miniaudio_and_says_so_when_it_is_missing(self):
        with patch.dict("sys.modules", {"miniaudio": None}):
            with self.assertRaises(Exception):
                decode_audio(b"\xff\xfb\x90\x00not really an mp3")


class ChatWireTests(unittest.TestCase):
    def test_a_json_reply_is_read(self):
        listener = build()
        body = '{"reply": "تمام", "status": "ok"}'
        with patch("urllib.request.urlopen") as open_mock:
            open_mock.return_value.__enter__.return_value.headers = {"Content-Type": "application/json"}
            open_mock.return_value.__enter__.return_value.read.return_value = body.encode("utf-8")
            self.assertEqual(listener._post_chat("إيه الأخبار"), "تمام")

    def test_a_streaming_reply_is_read(self):
        body = 'data: {"delta": "أهلاً"}\n\ndata: {"delta": " بيك"}\n\ndata: [DONE]\n\n'
        self.assertEqual(read_sse_reply(body), "أهلاً بيك")

    def test_a_final_streaming_reply_wins(self):
        body = 'data: {"delta": "أه"}\n\ndata: {"reply": "أهلاً بيك"}\n\n'
        self.assertEqual(read_sse_reply(body), "أهلاً بيك")

    def test_an_empty_stream_is_empty(self):
        self.assertEqual(read_sse_reply(""), "")
        self.assertEqual(read_sse_reply(": ping\n\n"), "")

    def test_the_endpoint_is_chosen_from_the_openapi_document(self):
        spec = b'{"paths": {"/api/chat": {}, "/api/chat/stream": {}}}'
        with patch("urllib.request.urlopen") as open_mock:
            open_mock.return_value.__enter__.return_value.read.return_value = spec
            self.assertEqual(resolve_chat_endpoint("http://127.0.0.1:8765"), "http://127.0.0.1:8765/api/chat/stream")

    def test_without_a_streaming_route_the_plain_chat_route_is_used(self):
        spec = b'{"paths": {"/api/chat": {}}}'
        with patch("urllib.request.urlopen") as open_mock:
            open_mock.return_value.__enter__.return_value.read.return_value = spec
            self.assertEqual(resolve_chat_endpoint("http://127.0.0.1:8765"), "http://127.0.0.1:8765/api/chat")

    def test_an_unreachable_api_falls_back_to_the_plain_route(self):
        with patch("urllib.request.urlopen", side_effect=OSError("refused")):
            self.assertEqual(resolve_chat_endpoint("http://127.0.0.1:8765"), "http://127.0.0.1:8765/api/chat")


class PermissionTests(unittest.TestCase):
    def test_listening_is_auto_tier(self):
        self.assertIs(tier_for("voice.listen"), ActionTier.AUTO)
        self.assertTrue(decide("voice.listen").allowed)

    def test_listening_is_not_an_unregistered_action(self):
        self.assertNotEqual(tier_for("voice.listen"), ActionTier.NEVER)


if __name__ == "__main__":
    unittest.main()
