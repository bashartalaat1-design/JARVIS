"""The VAD segmentation, on synthetic arrays. No microphone, no models."""
import unittest

from jarvis.voice.vad import (
    MIN_THRESHOLD,
    UtteranceTracker,
    estimate_noise_floor,
    rms,
    segment_speech,
    silence,
    threshold_for,
    to_float,
    tone,
)

RATE = 16000


class SampleConversionTests(unittest.TestCase):
    def test_int16_is_scaled_to_unit_range(self):
        self.assertAlmostEqual(to_float([16384, -16384])[0], 0.5, places=4)

    def test_float_samples_pass_through(self):
        self.assertEqual(to_float([0.1, -0.2]), [0.1, -0.2])

    def test_int16_seen_as_floats_is_scaled_too(self):
        values = to_float([12000.0, -12000.0])
        self.assertAlmostEqual(values[0], 12000.0 / 32768.0, places=6)

    def test_empty_is_empty(self):
        self.assertEqual(to_float([]), [])
        self.assertEqual(rms([]), 0.0)


class ThresholdTests(unittest.TestCase):
    def test_quiet_room_keeps_the_floor(self):
        self.assertEqual(threshold_for(0.0), MIN_THRESHOLD)

    def test_noisy_room_raises_the_threshold(self):
        self.assertGreater(threshold_for(0.02), MIN_THRESHOLD)
        self.assertAlmostEqual(threshold_for(0.02), 0.06, places=6)

    def test_noise_floor_of_silence_is_zero(self):
        self.assertAlmostEqual(estimate_noise_floor(silence(0.3), sample_rate=RATE), 0.0, places=6)

    def test_noise_floor_tracks_a_quiet_room(self):
        floor = estimate_noise_floor(tone(0.5, amplitude=0.01), sample_rate=RATE)
        self.assertGreater(floor, 0.0)
        self.assertLess(floor, 0.05)


class SegmentationTests(unittest.TestCase):
    def test_speech_then_silence_ends_the_utterance(self):
        audio = tone(1.0, amplitude=0.3) + silence(2.0)
        speech, reason = segment_speech(audio, sample_rate=RATE, silence_ms=1200)
        self.assertEqual(reason, "silence")
        # The trailing silence is trimmed; the sentence itself is kept.
        self.assertGreater(len(speech), RATE * 0.9)
        self.assertLess(len(speech), RATE * 1.2)

    def test_endless_speech_is_cut_at_the_cap(self):
        audio = tone(20.0, amplitude=0.3)
        speech, reason = segment_speech(audio, sample_rate=RATE, silence_ms=1200, max_ms=15000)
        self.assertEqual(reason, "max")
        self.assertLessEqual(len(speech), RATE * 15.1)

    def test_no_speech_gives_nothing(self):
        audio = silence(5.0)
        speech, reason = segment_speech(audio, sample_rate=RATE, silence_ms=1200)
        self.assertEqual(reason, "nospeech")
        self.assertEqual(speech, [])

    def test_short_noise_blip_is_not_speech(self):
        # 90 ms of noise is under the 200 ms minimum, so it is not a sentence.
        audio = silence(0.3) + tone(0.09, amplitude=0.4) + silence(2.0)
        speech, reason = segment_speech(audio, sample_rate=RATE, silence_ms=1200)
        self.assertEqual(reason, "nospeech")
        self.assertEqual(speech, [])

    def test_pauses_shorter_than_the_silence_window_continue_the_sentence(self):
        audio = tone(0.4, amplitude=0.3) + silence(0.6) + tone(0.4, amplitude=0.3) + silence(2.0)
        speech, reason = segment_speech(audio, sample_rate=RATE, silence_ms=1200)
        self.assertEqual(reason, "silence")
        self.assertGreater(len(speech), RATE * 1.3)

    def test_silence_window_is_honoured(self):
        audio = tone(0.5, amplitude=0.3) + silence(3.0)
        short, _ = segment_speech(audio, sample_rate=RATE, silence_ms=500)
        long, _ = segment_speech(audio, sample_rate=RATE, silence_ms=2000)
        self.assertEqual(short, long)  # trailing silence is trimmed either way

    def test_chunked_feed_matches_a_single_feed(self):
        audio = tone(0.6, amplitude=0.3) + silence(2.0)
        whole, whole_reason = segment_speech(audio, sample_rate=RATE, silence_ms=1200)

        tracker = UtteranceTracker(sample_rate=RATE, silence_ms=1200)
        for start in range(0, len(audio), 1280):
            tracker.feed(audio[start : start + 1280])
        self.assertTrue(tracker.status.done)
        self.assertEqual(tracker.status.reason, whole_reason)
        self.assertEqual(tracker.audio(), whole)

    def test_tracker_reports_progress(self):
        tracker = UtteranceTracker(sample_rate=RATE, silence_ms=1000)
        tracker.feed(tone(0.5, amplitude=0.3))
        self.assertFalse(tracker.status.done)
        self.assertTrue(tracker.has_speech)
        self.assertEqual(tracker.status.silence_ms, 0)
        tracker.feed(silence(1.2))
        self.assertTrue(tracker.status.done)
        self.assertEqual(tracker.status.reason, "silence")

    def test_stop_closes_an_open_utterance(self):
        tracker = UtteranceTracker(sample_rate=RATE, silence_ms=1200)
        tracker.feed(tone(0.5, amplitude=0.3))
        status = tracker.stop()
        self.assertTrue(status.done)
        self.assertEqual(status.reason, "stopped")
        self.assertGreater(len(tracker.audio()), 0)

    def test_feed_after_done_is_ignored(self):
        tracker = UtteranceTracker(sample_rate=RATE, silence_ms=300)
        tracker.feed(tone(0.4, amplitude=0.3) + silence(1.0))
        before = list(tracker.audio())
        tracker.feed(tone(0.4, amplitude=0.3))
        self.assertEqual(tracker.audio(), before)

    def test_threshold_above_the_room_ignores_a_fan(self):
        # A steady quiet hum at 0.01 with a threshold of 0.05 is not speech.
        audio = tone(3.0, amplitude=0.01, frequency=100.0)
        speech, reason = segment_speech(audio, sample_rate=RATE, threshold=0.05)
        self.assertEqual(reason, "nospeech")
        self.assertEqual(speech, [])

    def test_int16_audio_works_the_same(self):
        audio = [int(value * 32767) for value in tone(0.5, amplitude=0.3)] + [0] * (RATE * 2)
        speech, reason = segment_speech(audio, sample_rate=RATE, silence_ms=1200)
        self.assertEqual(reason, "silence")
        self.assertGreater(len(speech), RATE * 0.4)


if __name__ == "__main__":
    unittest.main()
