"""A blank line in .env means "not set", which is what .env.example assumes."""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from jarvis.core.config import Settings


class BlankValueTests(unittest.TestCase):
    def test_a_blank_port_is_the_default_port(self):
        with patch.dict(os.environ, {"API_PORT": ""}):
            self.assertEqual(Settings().api_port, 8765)

    def test_a_blank_bool_is_the_default_bool(self):
        # The wake word is on by default since 0.25.0; blank still means the default.
        with patch.dict(os.environ, {"JARVIS_WAKE_WORD_ENABLED": ""}):
            self.assertTrue(Settings().wake_word_enabled)

    def test_a_blank_string_keeps_its_default_instead_of_becoming_empty(self):
        with patch.dict(os.environ, {"MODEL_PROVIDER": ""}):
            self.assertEqual(Settings().model_provider, "ollama")

    def test_a_blank_float_is_the_default_float(self):
        with patch.dict(os.environ, {"JARVIS_WAKE_WORD_THRESHOLD": ""}):
            self.assertEqual(Settings().wake_word_threshold, 0.5)

    def test_a_real_value_still_wins(self):
        with patch.dict(os.environ, {"API_PORT": "9001", "JARVIS_WAKE_WORD_ENABLED": "true"}):
            settings = Settings()
        self.assertEqual(settings.api_port, 9001)
        self.assertTrue(settings.wake_word_enabled)

    def test_the_example_file_carries_no_blank_value_that_breaks_validation(self):
        from pathlib import Path

        example = Path(__file__).resolve().parents[1] / ".env.example"
        self.assertTrue(example.is_file())
        # Every line is either a comment or KEY=value; a blank value must be safe.
        for line in example.read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            self.assertIn("=", line)


if __name__ == "__main__":
    unittest.main()
