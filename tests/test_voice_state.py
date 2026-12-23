"""The listener's state machine, its event bus and the SSE wire format."""
import json
import queue
import unittest

from jarvis.voice.listen_state import (
    ALLOWED_TRANSITIONS,
    InvalidTransition,
    ListenEvent,
    ListenState,
    ListenStore,
    UI_STATES,
    format_sse,
    heartbeat_sse,
)


class TransitionTests(unittest.TestCase):
    def test_a_whole_turn_is_allowed(self):
        store = ListenStore()
        for state in (
            ListenState.STARTING,
            ListenState.IDLE,
            ListenState.LISTENING,
            ListenState.THINKING,
            ListenState.SPEAKING,
            ListenState.IDLE,
            ListenState.OFF,
        ):
            with self.subTest(state=state):
                self.assertIs(store.transition(state), state)
                self.assertIs(store.state, state)

    def test_cannot_speak_before_listening(self):
        store = ListenStore()
        store.transition(ListenState.STARTING)
        store.transition(ListenState.IDLE)
        with self.assertRaises(InvalidTransition):
            store.transition(ListenState.SPEAKING)
        self.assertIs(store.state, ListenState.IDLE)

    def test_cannot_listen_from_off(self):
        store = ListenStore()
        with self.assertRaises(InvalidTransition):
            store.transition(ListenState.LISTENING)

    def test_error_is_reachable_from_every_state(self):
        for state in ListenState:
            with self.subTest(state=state):
                self.assertIn(ListenState.ERROR, ALLOWED_TRANSITIONS[state])

    def test_off_is_reachable_from_every_running_state(self):
        for state in ListenState:
            if state is ListenState.OFF:
                continue
            with self.subTest(state=state):
                self.assertIn(ListenState.OFF, ALLOWED_TRANSITIONS[state])

    def test_the_four_ui_states_are_idle_listening_thinking_speaking(self):
        self.assertEqual([state.value for state in UI_STATES], ["idle", "listening", "thinking", "speaking"])

    def test_every_state_is_a_plain_string_for_the_interface(self):
        for state in ListenState:
            with self.subTest(state=state):
                self.assertIsInstance(state.value, str)
                self.assertEqual(ListenState(state.value), state)

    def test_repeating_the_current_state_refreshes_it(self):
        store = ListenStore()
        store.transition(ListenState.ERROR, error="first")
        store.transition(ListenState.ERROR, error="second")
        self.assertEqual(store.snapshot()["last_error"], "second")

    def test_moving_on_clears_the_last_error(self):
        store = ListenStore()
        store.transition(ListenState.STARTING)
        store.transition(ListenState.ERROR, error="the microphone is missing")
        store.transition(ListenState.STARTING)
        self.assertEqual(store.snapshot()["last_error"], "")

    def test_fail_names_the_problem_and_keeps_it(self):
        store = ListenStore()
        state = store.fail("Missing: sounddevice (microphone capture)")
        self.assertIs(state, ListenState.ERROR)
        self.assertIn("sounddevice", store.snapshot()["last_error"])

    def test_unknown_state_name_is_rejected(self):
        store = ListenStore()
        with self.assertRaises(ValueError):
            store.transition("dancing")  # type: ignore[arg-type]


class SnapshotTests(unittest.TestCase):
    def test_snapshot_has_everything_the_interface_draws(self):
        store = ListenStore()
        store.set_device("Microphone (Realtek)", 2)
        store.set_missing(["faster_whisper (local speech-to-text)"])
        store.transcript("افتح واتساب", language="ar")
        snapshot = store.snapshot()
        self.assertEqual(snapshot["state"], "off")
        self.assertEqual(snapshot["device"], "Microphone (Realtek)")
        self.assertEqual(snapshot["device_index"], 2)
        self.assertEqual(snapshot["last_transcript"], "افتح واتساب")
        self.assertEqual(snapshot["language"], "ar")
        self.assertTrue(snapshot["last_transcript_at"])
        self.assertEqual(snapshot["missing"], ["faster_whisper (local speech-to-text)"])

    def test_snapshot_is_a_copy(self):
        store = ListenStore()
        snapshot = store.snapshot()
        snapshot["missing"].append("tampering")
        self.assertEqual(store.snapshot()["missing"], [])


class EventTests(unittest.TestCase):
    def test_state_change_reaches_a_subscriber(self):
        store = ListenStore()
        subscriber = store.subscribe()
        store.transition(ListenState.STARTING)
        event = subscriber.get_nowait()
        self.assertEqual(event.name, "state")
        self.assertEqual(event.data["state"], "starting")
        self.assertTrue(event.event_id)

    def test_transcript_event_carries_the_text(self):
        store = ListenStore()
        subscriber = store.subscribe()
        store.transcript("صباح الخير", language="ar")
        event = subscriber.get_nowait()
        self.assertEqual(event.name, "transcript")
        self.assertEqual(event.data, {"text": "صباح الخير", "language": "ar"})

    def test_the_wake_word_has_its_own_event_before_the_transcript(self):
        store = ListenStore()
        subscriber = store.subscribe()
        store.wake(model="hey_jarvis_v0.1.onnx", threshold=0.5)
        event = subscriber.get_nowait()
        self.assertEqual(event.name, "wake")
        self.assertEqual(event.data["model"], "hey_jarvis_v0.1.onnx")
        self.assertEqual(event.data["threshold"], 0.5)
        self.assertIn("at", event.data)
        self.assertNotIn("text", event.data)

    def test_level_events_are_clamped_to_the_unit_range(self):
        store = ListenStore()
        subscriber = store.subscribe()
        store.level(0.42)
        store.level(9.0)
        store.level(-3.0)
        self.assertEqual(subscriber.get_nowait().data, {"level": 0.42})
        self.assertEqual(subscriber.get_nowait().data, {"level": 1.0})
        self.assertEqual(subscriber.get_nowait().data, {"level": 0.0})

    def test_partial_event_is_emitted_for_the_ui(self):
        store = ListenStore()
        subscriber = store.subscribe()
        store.partial("افتح")
        self.assertEqual(subscriber.get_nowait().name, "partial")

    def test_unsubscribe_stops_delivery(self):
        store = ListenStore()
        subscriber = store.subscribe()
        self.assertEqual(store.subscriber_count, 1)
        store.unsubscribe(subscriber)
        self.assertEqual(store.subscriber_count, 0)
        store.transition(ListenState.STARTING)
        with self.assertRaises(queue.Empty):
            subscriber.get_nowait()

    def test_a_stalled_tab_cannot_grow_the_queue(self):
        store = ListenStore()
        subscriber = store.subscribe()
        for _ in range(200):
            store.partial("نص")
        self.assertLessEqual(subscriber.qsize(), 64)
        # The newest event is the one kept.
        newest = None
        while True:
            try:
                newest = subscriber.get_nowait()
            except queue.Empty:
                break
        self.assertEqual(newest.name, "partial")

    def test_publishing_with_no_subscribers_is_silent(self):
        ListenStore().transition(ListenState.STARTING)


class SseFormatTests(unittest.TestCase):
    def test_block_has_the_event_line_and_a_blank_line(self):
        block = format_sse(ListenEvent("state", {"state": "idle"}))
        self.assertTrue(block.startswith("event: state\n"))
        self.assertTrue(block.endswith("\n\n"))
        self.assertIn('data: {"state":"idle"}', block)

    def test_event_id_is_written_when_present(self):
        block = format_sse(ListenEvent("state", {"state": "idle"}, event_id="7"))
        self.assertIn("id: 7\n", block)

    def test_arabic_is_not_escaped(self):
        block = format_sse(ListenEvent("transcript", {"text": "افتح واتساب"}))
        self.assertIn("افتح واتساب", block)
        self.assertNotIn("\\u", block)

    def test_a_transcript_cannot_inject_a_second_event(self):
        hostile = "a\nevent: state\ndata: forged"
        block = format_sse(ListenEvent("transcript", {"text": hostile}))
        # Exactly one event line, and the hostile text stays inside the JSON payload.
        self.assertEqual([line for line in block.splitlines() if line.startswith("event: ")], ["event: transcript"])
        data_lines = [line for line in block.splitlines() if line.startswith("data: ")]
        self.assertEqual(len(data_lines), 1)
        self.assertEqual(json.loads(data_lines[0][6:]), {"text": hostile})

    def test_payload_is_single_line_json(self):
        block = format_sse(ListenEvent("state", {"state": "idle", "missing": ["a", "b"]}))
        data_lines = [line for line in block.splitlines() if line.startswith("data: ")]
        self.assertEqual(len(data_lines), 1)
        self.assertEqual(json.loads(data_lines[0][6:]), {"state": "idle", "missing": ["a", "b"]})

    def test_heartbeat_is_a_comment(self):
        self.assertEqual(heartbeat_sse(), ": heartbeat\n\n")


if __name__ == "__main__":
    unittest.main()
