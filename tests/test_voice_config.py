"""The JARVIS_* settings for the wake-word listener, and the listener config."""
import os
import unittest
from unittest.mock import patch

from jarvis.core.config import Settings
from jarvis.voice.listener import DEFAULT_WAKE_MODEL, ListenerConfig


def build_settings(**env):
    """Settings from a clean environment plus exactly these variables."""
    with patch.dict(os.environ, env, clear=False):
        return Settings(_env_file=None)


class SettingsTests(unittest.TestCase):
    def test_on_by_default_since_the_always_on_loop(self):
        # The loop is the product now: the listener starts with the app, and the
        # switch in the interface stops it.
        settings = Settings(_env_file=None)
        self.assertTrue(settings.wake_word_enabled)
        self.assertEqual(settings.wake_word_model, "hey_jarvis_v0.1.onnx")
        self.assertEqual(settings.wake_word_model, DEFAULT_WAKE_MODEL)
        self.assertEqual(settings.stt_model, "small")
        self.assertEqual(settings.mic_device, "")
        self.assertEqual(settings.vad_silence_ms, 1200)

    def test_every_documented_name_is_read_with_its_prefix(self):
        settings = build_settings(
            JARVIS_WAKE_WORD_ENABLED="true",
            JARVIS_WAKE_WORD_MODEL="hey_jarvis_custom.onnx",
            JARVIS_STT_MODEL="base",
            JARVIS_MIC_DEVICE="2",
            JARVIS_VAD_SILENCE_MS="900",
        )
        self.assertTrue(settings.wake_word_enabled)
        self.assertEqual(settings.wake_word_model, "hey_jarvis_custom.onnx")
        self.assertEqual(settings.stt_model, "base")
        self.assertEqual(settings.mic_device, "2")
        self.assertEqual(settings.vad_silence_ms, 900)

    def test_the_bare_name_still_works(self):
        settings = build_settings(WAKE_WORD_ENABLED="1", STT_MODEL="tiny")
        self.assertTrue(settings.wake_word_enabled)
        self.assertEqual(settings.stt_model, "tiny")

    def test_a_typo_in_a_boolean_is_rejected_rather_than_guessed(self):
        with self.assertRaises(Exception):
            build_settings(JARVIS_WAKE_WORD_ENABLED="sometimes")

    def test_the_other_settings_are_untouched(self):
        settings = build_settings(JARVIS_WAKE_WORD_ENABLED="true")
        self.assertEqual(settings.api_host, "127.0.0.1")
        self.assertEqual(settings.api_port, 8765)
        self.assertEqual(settings.app_name, "JARVIS")


class ListenerConfigTests(unittest.TestCase):
    def test_from_settings_carries_the_documented_values(self):
        settings = build_settings(
            JARVIS_WAKE_WORD_ENABLED="true",
            JARVIS_WAKE_WORD_MODEL="hey_jarvis_v0.1.onnx",
            JARVIS_STT_MODEL="small",
            JARVIS_MIC_DEVICE="USB Microphone",
            JARVIS_VAD_SILENCE_MS="1500",
        )
        config = ListenerConfig.from_settings(settings)
        self.assertTrue(config.enabled)
        self.assertEqual(config.wake_model, "hey_jarvis_v0.1.onnx")
        self.assertEqual(config.stt_model, "small")
        self.assertEqual(config.mic_device, "USB Microphone")
        self.assertEqual(config.vad_silence_ms, 1500)
        self.assertEqual(config.max_utterance_ms, 15000)
        self.assertEqual(config.sample_rate, 16000)

    def test_urls_point_at_the_local_api(self):
        config = ListenerConfig.from_settings(build_settings(API_PORT="9000"))
        self.assertEqual(config.api_base, "http://127.0.0.1:9000")
        self.assertEqual(config.chat_url, "http://127.0.0.1:9000/api/chat")
        self.assertEqual(config.speak_url, "http://127.0.0.1:9000/api/voice/speak")

    def test_defaults_when_the_object_has_nothing(self):
        config = ListenerConfig.from_settings(object())
        self.assertFalse(config.enabled)
        self.assertEqual(config.wake_model, DEFAULT_WAKE_MODEL)
        self.assertEqual(config.stt_model, "small")
        self.assertEqual(config.vad_silence_ms, 1200)
        self.assertEqual(config.api_base, "http://127.0.0.1:8765")


if __name__ == "__main__":
    unittest.main()
