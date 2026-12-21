import platform
import unittest
from io import BytesIO
from unittest.mock import patch

from PIL import Image

from jarvis.screen.capture import (
    MAX_CAPTURE_HEIGHT,
    MAX_CAPTURE_WIDTH,
    ScreenCaptureError,
    capture_screen_png,
)


class ScreenCaptureTests(unittest.TestCase):
    @patch("jarvis.screen.capture.platform.system", return_value="Linux")
    def test_rejects_non_windows(self, _system):
        with self.assertRaises(ScreenCaptureError):
            capture_screen_png()

    @patch("jarvis.screen.capture.ImageGrab.grab")
    @patch("jarvis.screen.capture.platform.system", return_value="Windows")
    def test_returns_png_bytes_and_bounded_dimensions(self, _system, grab):
        grab.return_value = Image.new("RGB", (2400, 1400), "navy")
        content, dimensions = capture_screen_png()
        self.assertTrue(content.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertLessEqual(dimensions["width"], MAX_CAPTURE_WIDTH)
        self.assertLessEqual(dimensions["height"], MAX_CAPTURE_HEIGHT)
        with Image.open(BytesIO(content)) as result:
            self.assertEqual(result.size, (dimensions["width"], dimensions["height"]))

    @patch("jarvis.screen.capture.ImageGrab.grab", side_effect=OSError("desktop unavailable"))
    @patch("jarvis.screen.capture.platform.system", return_value="Windows")
    def test_reports_capture_failure_safely(self, _system, _grab):
        with self.assertRaises(ScreenCaptureError):
            capture_screen_png()


if __name__ == "__main__":
    unittest.main()
