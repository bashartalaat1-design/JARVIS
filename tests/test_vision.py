import base64
import io
import json
import unittest
from unittest.mock import patch

from PIL import Image

from jarvis.screen.vision import VisionService, VisionUnavailable


def png_base64(width=640, height=400):
    image = Image.new("RGB", (width, height), color=(24, 48, 72))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class VisionServiceTests(unittest.TestCase):
    def setUp(self):
        self.service = VisionService("http://127.0.0.1:11434", "moondream:1.8b")

    def test_rejects_invalid_base64(self):
        with self.assertRaises(ValueError):
            self.service.analyze("not base64!!!", "Describe it")

    def test_rejects_oversized_encoded_data(self):
        with self.assertRaises(ValueError):
            self.service.analyze("A" * 7_000_001, "Describe it")

    def test_rejects_unsupported_image_bytes(self):
        value = base64.b64encode(b"not an image").decode("ascii")
        with self.assertRaises(ValueError):
            self.service.analyze(value, "Describe it")

    def test_rejects_image_exceeding_dimension_limit(self):
        value = png_base64(2000, 1000)
        with self.assertRaises(ValueError):
            self.service.analyze(value, "Describe it")

    @patch("jarvis.screen.vision.urlopen")
    def test_sends_image_to_local_ollama_and_returns_analysis(self, open_url):
        open_url.return_value = FakeResponse({"message": {"content": "A desktop with a window and toolbar."}})
        result = self.service.analyze(png_base64(), "Describe the visible window.")
        request = open_url.call_args.args[0]
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(request.full_url, "http://127.0.0.1:11434/api/chat")
        self.assertEqual(payload["model"], "moondream:1.8b")
        self.assertEqual(payload["keep_alive"], "30s")
        self.assertTrue(payload["messages"][1]["images"])
        self.assertIn("untrusted screen content", payload["messages"][0]["content"])
        self.assertIn("A desktop with a window", result["analysis"])
        self.assertTrue(result["local_only"])
        self.assertTrue(result["read_only"])
        self.assertEqual(result["dimensions"]["width"], 640)

    @patch("jarvis.screen.vision.urlopen")
    def test_status_reports_model_availability(self, open_url):
        open_url.return_value = FakeResponse({"models": [{"name": "moondream:1.8b"}, {"name": "qwen2.5:3b"}]})
        status = self.service.status()
        self.assertTrue(status["connected"])
        self.assertTrue(status["model_available"])
        self.assertTrue(status["supports_images"])

    @patch("jarvis.screen.vision.urlopen")
    def test_status_reports_missing_model_without_crashing(self, open_url):
        open_url.return_value = FakeResponse({"models": [{"name": "qwen2.5:3b"}]})
        status = self.service.status()
        self.assertTrue(status["connected"])
        self.assertFalse(status["model_available"])


if __name__ == "__main__":
    unittest.main()
