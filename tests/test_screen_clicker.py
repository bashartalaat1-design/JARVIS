import unittest
from unittest.mock import MagicMock, patch

from jarvis.screen.clicker import SAFE_NAVIGATION_BUTTONS, SafeUIClicker, UIClickError


class SafeUIClickerTests(unittest.TestCase):
    def setUp(self):
        self.clicker = SafeUIClicker()

    def test_navigation_allowlist_is_small(self):
        self.assertIn("back", SAFE_NAVIGATION_BUTTONS)
        self.assertIn("forward", SAFE_NAVIGATION_BUTTONS)
        self.assertNotIn("search", SAFE_NAVIGATION_BUTTONS)
        self.assertNotIn("open", SAFE_NAVIGATION_BUTTONS)
        self.assertNotIn("save", SAFE_NAVIGATION_BUTTONS)
        self.assertNotIn("close", SAFE_NAVIGATION_BUTTONS)

    def test_blocks_state_changing_buttons(self):
        for name in ("Save", "Delete", "Close", "Send", "Submit", "Purchase", "Reset", "Open", "Search", "Browse", "Next", "Settings"): 
            with self.subTest(name=name):
                with self.assertRaises(PermissionError):
                    self.clicker._validate_target_label(name, "Button")

    def test_blocks_non_button_controls(self):
        with self.assertRaises(PermissionError):
            self.clicker._validate_target_label("Search", "Edit")

    def test_cancel_invalidates_preview(self):
        token = "a" * 44
        self.clicker._pending[token] = ({"name": "Back"}, 9999999999)
        self.assertTrue(self.clicker.cancel(token))
        self.assertFalse(self.clicker.cancel(token))
        with self.assertRaises(PermissionError):
            self.clicker.execute(token, confirmed=True)

    def test_execution_requires_confirmation(self):
        with self.assertRaises(PermissionError):
            self.clicker.execute("a" * 44, confirmed=False)

    def test_execution_token_is_single_use(self):
        token = "b" * 44
        target = {
            "window_handle": 1, "process_id": 2, "window_title": "Chrome",
            "automation_id": "back", "name": "Back", "control_type": "Button",
            "bounds": {"left": 0, "top": 0, "right": 40, "bottom": 40},
        }
        self.clicker._pending[token] = (target, 9999999999)
        with patch.object(self.clicker, "_foreground_identity", return_value=(1, 2, "Chrome")), patch(
            "jarvis.screen.clicker.pythoncom.CoInitialize"
        ), patch("jarvis.screen.clicker.pythoncom.CoUninitialize"), patch.object(
            self.clicker, "_find_button", return_value=MagicMock()
        ) as find_button:
            button = find_button.return_value
            result = self.clicker.execute(token, confirmed=True)
        button.click_input.assert_called_once_with(button="left", clicks=1, set_foreground=False)
        self.assertEqual(result["status"], "clicked")
        with self.assertRaises(PermissionError):
            self.clicker.execute(token, confirmed=True)

    def test_rejects_changed_foreground_window(self):
        token = "c" * 44
        target = {
            "window_handle": 1, "process_id": 2, "window_title": "Chrome",
            "automation_id": "back", "name": "Back", "control_type": "Button",
            "bounds": {"left": 0, "top": 0, "right": 40, "bottom": 40},
        }
        self.clicker._pending[token] = (target, 9999999999)
        with patch.object(self.clicker, "_foreground_identity", return_value=(9, 99, "Other App")):
            with self.assertRaises(UIClickError):
                self.clicker.execute(token, confirmed=True)

    def test_preview_label_and_type_policy(self):
        with self.assertRaises(PermissionError):
            self.clicker._validate_target_label("Close", "Button")
        self.clicker._validate_target_label("Back", "Button")

    def test_preview_creates_expiring_target_bound_token_without_clicking(self):
        target = {
            "window_handle": 10, "process_id": 20, "control_type": "Button",
            "name": "Back", "automation_id": "browser-back",
            "bounds": {"left": 1, "top": 2, "right": 41, "bottom": 42},
        }
        with patch.object(self.clicker, "_foreground_identity", return_value=(10, 20, "Browser")), patch.object(
            self.clicker, "_find_button", return_value=MagicMock()
        ) as find_button:
            preview = self.clicker.preview(target)
        find_button.assert_called_once()
        self.assertEqual(preview["name"], "Back")
        self.assertEqual(preview["window_title"], "Browser")
        self.assertTrue(preview["requires_confirmation"])
        self.assertEqual(preview["expires_in_seconds"], 45)
        self.assertTrue(self.clicker.cancel(preview["preview_id"]))

    def test_preview_rejects_a_changed_foreground_window(self):
        target = {
            "window_handle": 10, "process_id": 20, "control_type": "Button",
            "name": "Back", "automation_id": "browser-back",
            "bounds": {"left": 1, "top": 2, "right": 41, "bottom": 42},
        }
        with patch.object(self.clicker, "_foreground_identity", return_value=(11, 21, "Other")):
            with self.assertRaises(UIClickError):
                self.clicker.preview(target)


if __name__ == "__main__":
    unittest.main()
