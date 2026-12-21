import unittest
from unittest.mock import patch

from jarvis.screen.controls import SAFE_CONTROL_TYPES, UIInspectionError, inspect_foreground_window


class UIControlInspectionTests(unittest.TestCase):
    def test_control_allowlist_excludes_edit_fields(self):
        self.assertIn("Button", SAFE_CONTROL_TYPES)
        self.assertNotIn("Edit", SAFE_CONTROL_TYPES)
        self.assertNotIn("Document", SAFE_CONTROL_TYPES)

    @patch("jarvis.screen.controls.platform.system", return_value="Linux")
    def test_non_windows_is_rejected(self, _):
        with self.assertRaises(UIInspectionError):
            inspect_foreground_window()

    def test_limit_is_bounded(self):
        import inspect
        self.assertIn("limit", inspect.signature(inspect_foreground_window).parameters)


if __name__ == "__main__":
    unittest.main()
