"""The wake-word frame contract: what goes in, and what happens when it is wrong.

The failure this file exists for, from the user's machine:

    The wake-word model failed: [ONNXRuntimeError] : 2 : INVALID_ARGUMENT :
    Non-zero status code returned while running Conv node. Name:'Conv_3'
    Status Message: Invalid input shape: {1}

A sounddevice block is (frames, channels) - (1280, 1) for one mono 80 ms block -
and openWakeWord treats any array of rank 2 or more as already batched, so the
mel-spectrogram model received 1,280 rows of one sample and its Conv node
refused the channel axis: the {1}. The tests below pin both halves of the fix:
the block is flattened before anything sees it, and a frame that is still wrong
raises an error that names the shape it got and the shape it needs.
"""
from __future__ import annotations

import queue
import unittest

try:  # numpy is a required module on his machine; the suite also runs without it
    import numpy as np
except ImportError:  # pragma: no cover - the environment without it
    np = None

from jarvis.voice.listen_state import ListenState, ListenStore
from jarvis.voice.listener import (
    FRAME_SAMPLES,
    ListenerConfig,
    ListenerUnavailable,
    OpenWakeWordSpotter,
    WakeFrameError,
    WakeWordListener,
    describe_frame,
    prepare_frame,
)

RATE = 16000
needs_numpy = unittest.skipUnless(np is not None, "numpy is not installed here; the audio path runs where it is")


class FakeModel:
    """The part of an openWakeWord Model the spotter touches."""

    def __init__(self, score=0.9):
        self.models = {"hey_jarvis_v0.1": object()}
        self.score = score
        self.seen = []
        self.reset_calls = 0

    def predict(self, frame):
        self.seen.append(frame)
        return {"hey_jarvis_v0.1": self.score}

    def reset(self):
        self.reset_calls += 1


def spotter_with(score=0.9):
    """A real OpenWakeWordSpotter with a stand-in model, no ONNX session needed."""
    spotter = object.__new__(OpenWakeWordSpotter)
    spotter._model = FakeModel(score=score)
    spotter.threshold = 0.5
    spotter.model_name = "hey_jarvis_v0.1.onnx"
    spotter._keys = list(spotter._model.models.keys())
    return spotter


class FakeAudit:
    def __init__(self):
        self.events = []

    def record(self, event_type, details):
        self.events.append((event_type, details))

    @property
    def types(self):
        return [event_type for event_type, _ in self.events]

    def details_for(self, event_type):
        return [details for name, details in self.events if name == event_type]


class FakeStream:
    def start(self):
        return None

    def stop(self):
        return None

    def close(self):
        return None


@needs_numpy
class PrepareFrameTests(unittest.TestCase):
    def test_the_block_sounddevice_hands_over_is_flattened(self):
        block = np.zeros((FRAME_SAMPLES, 1), dtype=np.int16)
        block[:, 0] = np.arange(FRAME_SAMPLES, dtype=np.int16)

        frame = prepare_frame(block)

        self.assertEqual(frame.shape, (FRAME_SAMPLES,))
        self.assertEqual(frame.dtype, np.int16)
        self.assertEqual(int(frame[-1]), FRAME_SAMPLES - 1)

    def test_a_stereo_block_is_mixed_to_one_channel(self):
        block = np.zeros((FRAME_SAMPLES, 2), dtype=np.int16)
        block[:, 0] = 1000
        block[:, 1] = 3000

        frame = prepare_frame(block)

        self.assertEqual(frame.shape, (FRAME_SAMPLES,))
        self.assertTrue(np.all(frame == 2000))

    def test_float_samples_are_scaled_to_int16_not_clipped_to_a_square_wave(self):
        block = np.linspace(-1.0, 1.0, FRAME_SAMPLES, dtype=np.float32)

        frame = prepare_frame(block)

        self.assertEqual(frame.dtype, np.int16)
        self.assertLessEqual(int(frame.min()), -32000)
        self.assertGreaterEqual(int(frame.max()), 32000)
        self.assertGreater(len(set(int(value) for value in frame)), 1000)

    def test_an_already_flat_frame_is_left_alone(self):
        frame = np.ones(FRAME_SAMPLES, dtype=np.int16)

        self.assertEqual(prepare_frame(frame).shape, (FRAME_SAMPLES,))

    def test_a_plain_list_becomes_an_int16_array(self):
        frame = prepare_frame([0.0] * FRAME_SAMPLES)

        self.assertEqual(frame.shape, (FRAME_SAMPLES,))
        self.assertEqual(frame.dtype, np.int16)


@needs_numpy
class DescribeFrameTests(unittest.TestCase):
    def test_it_reports_shape_dtype_and_samples(self):
        described = describe_frame(np.zeros((FRAME_SAMPLES, 1), dtype=np.int16))

        self.assertEqual(described["shape"], (FRAME_SAMPLES, 1))
        self.assertEqual(described["dtype"], "int16")
        self.assertEqual(described["samples"], FRAME_SAMPLES)


@needs_numpy
class SpotterFrameCheckTests(unittest.TestCase):
    def test_a_flat_int16_frame_is_accepted_and_scored(self):
        spotter = spotter_with(score=0.9)

        self.assertTrue(spotter.feed(np.zeros(FRAME_SAMPLES, dtype=np.int16)))
        self.assertEqual(spotter._model.seen[0].shape, (FRAME_SAMPLES,))

    def test_a_quiet_frame_is_not_a_hit(self):
        spotter = spotter_with(score=0.1)

        self.assertFalse(spotter.feed(np.zeros(FRAME_SAMPLES, dtype=np.int16)))

    def test_the_two_dimensional_block_from_the_microphone_is_refused_with_both_shapes(self):
        # The exact regression: this is what produced "Invalid input shape: {1}".
        spotter = spotter_with()

        with self.assertRaises(WakeFrameError) as caught:
            spotter.feed(np.zeros((FRAME_SAMPLES, 1), dtype=np.int16))

        error = caught.exception
        self.assertEqual(error.actual["shape"], (FRAME_SAMPLES, 1))
        self.assertEqual(error.expected["shape"], (FRAME_SAMPLES,))
        self.assertIn(str((FRAME_SAMPLES, 1)), str(error))
        self.assertIn(str((FRAME_SAMPLES,)), str(error))
        self.assertEqual(spotter._model.seen, [])  # never reached the model

    def test_float_audio_is_refused_by_dtype(self):
        spotter = spotter_with()

        with self.assertRaises(WakeFrameError) as caught:
            spotter.feed(np.zeros(FRAME_SAMPLES, dtype=np.float32))

        self.assertIn("float32", str(caught.exception))
        self.assertIn("int16", str(caught.exception))

    def test_a_partial_frame_is_refused_by_length(self):
        spotter = spotter_with()

        with self.assertRaises(WakeFrameError) as caught:
            spotter.feed(np.zeros(1000, dtype=np.int16))

        self.assertEqual(caught.exception.actual["samples"], 1000)
        self.assertEqual(caught.exception.expected["samples"], FRAME_SAMPLES)

    def test_an_empty_frame_is_refused(self):
        spotter = spotter_with()

        with self.assertRaises(WakeFrameError):
            spotter.feed(np.zeros(0, dtype=np.int16))

    def test_a_longer_frame_of_whole_blocks_is_still_accepted(self):
        # 240 ms in one call is legal for openWakeWord; it buffers by 80 ms.
        spotter = spotter_with()

        self.assertTrue(spotter.feed(np.zeros(FRAME_SAMPLES * 3, dtype=np.int16)))


class WakeFrameErrorContractTests(unittest.TestCase):
    """The named error itself, which needs no audio array to check."""

    def test_it_is_a_listener_unavailable_so_the_route_can_report_it(self):
        self.assertTrue(issubclass(WakeFrameError, ListenerUnavailable))

    def test_the_message_names_the_shape_that_arrived_and_the_one_that_is_needed(self):
        error = WakeFrameError(
            engine="openwakeword",
            actual={"shape": (1280, 1), "dtype": "int16", "samples": 1280},
            expected={"shape": (1280,), "dtype": "int16", "samples": 1280},
        )

        self.assertIn("(1280, 1)", str(error))
        self.assertIn("(1280,)", str(error))
        self.assertIn("int16", str(error))
        self.assertEqual(error.actual["shape"], (1280, 1))
        self.assertEqual(error.expected["shape"], (1280,))

    def test_a_plain_list_is_described(self):
        self.assertEqual(describe_frame([0] * 10)["shape"], (10,))
        self.assertEqual(describe_frame([0] * 10)["samples"], 10)


@needs_numpy
class ListenerFramePathTests(unittest.TestCase):
    def build(self, spotter, audit=None):
        listener = WakeWordListener(
            config=ListenerConfig(sample_rate=RATE),
            audit=audit if audit is not None else FakeAudit(),
            store=ListenStore(),
            spotter_factory=lambda config: spotter,
            transcriber_factory=lambda config: None,
            stream_factory=lambda config: FakeStream(),
            chat=lambda text: "تمام",
            speak=lambda text: True,
        )
        listener._spotter = spotter
        listener.store.transition(ListenState.STARTING)
        listener.store.transition(ListenState.IDLE)
        return listener

    def test_a_two_dimensional_block_comes_out_of_the_queue_flat(self):
        listener = self.build(spotter_with())

        listener._frames.put(np.zeros((FRAME_SAMPLES, 1), dtype=np.int16))
        frame = listener._next_frame(timeout=0.2)

        self.assertEqual(frame.shape, (FRAME_SAMPLES,))
        self.assertEqual(frame.dtype, np.int16)

    def test_the_pump_feeds_a_flat_frame_and_keeps_listening(self):
        audit = FakeAudit()
        spotter = spotter_with(score=0.1)
        listener = self.build(spotter, audit=audit)

        listener._frames.put(np.zeros((FRAME_SAMPLES, 1), dtype=np.int16))
        listener._pump()

        self.assertEqual(spotter._model.seen[0].shape, (FRAME_SAMPLES,))
        self.assertNotIn("voice_listen_error", audit.types)
        self.assertEqual(listener.store.state, ListenState.IDLE)

    def test_a_bad_frame_stops_the_listener_with_a_named_reason_and_an_audit_line(self):
        audit = FakeAudit()
        listener = self.build(spotter_with(), audit=audit)
        # A block that nobody flattened, straight past the queue.
        listener._next_frame = lambda timeout=0.5: np.zeros((FRAME_SAMPLES, 1), dtype=np.int16)

        listener._pump()

        self.assertEqual(listener.store.state, ListenState.ERROR)
        self.assertIn("voice_wake_frame_error", audit.types)
        details = audit.details_for("voice_wake_frame_error")[0]
        self.assertEqual(details["actual"], [FRAME_SAMPLES, 1])
        self.assertEqual(details["expected"], [FRAME_SAMPLES])
        message = listener.status()["last_error"]
        self.assertIn("wake-word model was given a frame", message)


if __name__ == "__main__":
    unittest.main()
