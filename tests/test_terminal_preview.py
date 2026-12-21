import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from jarvis.terminal.service import SafeTerminal


class TerminalPreviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp.name)
        self.service = SafeTerminal(self.workspace)

    def tearDown(self):
        self.temp.cleanup()

    def test_preview_does_not_execute_anything(self):
        with patch("jarvis.terminal.service.subprocess.run") as run, patch(
            "jarvis.terminal.service.subprocess.Popen"
        ) as popen:
            preview = self.service.preview("python_version")
            run.assert_not_called()
            popen.assert_not_called()
        self.assertTrue(preview["requires_confirmation"])
        self.assertEqual(preview["action"], "python_version")
        self.assertIn("--version", preview["command_preview"])

    def test_rejects_arbitrary_command(self):
        with self.assertRaises(ValueError):
            self.service.preview("powershell -Command Remove-Item")
        with self.assertRaises(ValueError):
            self.service.preview("python_version; whoami")

    def test_requires_confirmation_before_consuming_preview(self):
        preview = self.service.preview("current_directory")
        with self.assertRaises(PermissionError):
            self.service.execute_preview(preview["preview_id"], confirmed=False)
        self.assertEqual(self.service.pending_action(preview["preview_id"]), "current_directory")

    def test_preview_is_single_use(self):
        preview = self.service.preview("current_directory")
        result = self.service.execute_preview(preview["preview_id"], confirmed=True)
        self.assertEqual(Path(result["stdout"]), self.service.workspace)
        with self.assertRaises(PermissionError):
            self.service.execute_preview(preview["preview_id"], confirmed=True)

    def test_cancel_preview_invalidates_token(self):
        preview = self.service.preview("current_directory")
        self.assertTrue(self.service.cancel_preview(preview["preview_id"]))
        self.assertFalse(self.service.cancel_preview(preview["preview_id"]))
        with self.assertRaises(PermissionError):
            self.service.execute_preview(preview["preview_id"], confirmed=True)

    def test_expired_preview_is_rejected(self):
        self.service.PREVIEW_TTL_SECONDS = 0
        preview = self.service.preview("current_directory")
        with self.assertRaises(PermissionError):
            self.service.execute_preview(preview["preview_id"], confirmed=True)

    def test_node_version_uses_fixed_executable_without_shell(self):
        preview = self.service.preview("node_version")
        completed = subprocess.CompletedProcess(
            args=["node", "--version"], returncode=0, stdout="v24.0.0\n", stderr=""
        )
        with patch("jarvis.terminal.service.shutil.which", return_value=r"C:\Program Files\nodejs\node.exe"), patch(
            "jarvis.terminal.service.subprocess.run", return_value=completed
        ) as run:
            result = self.service.execute_preview(preview["preview_id"], confirmed=True)
        args, kwargs = run.call_args
        self.assertEqual(args[0], [str(Path(r"C:\Program Files\nodejs\node.exe").resolve()), "--version"])
        self.assertFalse(kwargs["shell"])
        self.assertEqual(kwargs["timeout"], 8)
        self.assertEqual(result["stdout"], "v24.0.0\n")

    def test_diagnostic_output_is_bounded(self):
        preview = self.service.preview("python_version")
        completed = subprocess.CompletedProcess(
            args=["python", "--version"], returncode=0, stdout="x" * 9000, stderr="y" * 9000
        )
        with patch("jarvis.terminal.service.subprocess.run", return_value=completed):
            result = self.service.execute_preview(preview["preview_id"], confirmed=True)
        self.assertEqual(len(result["stdout"]), SafeTerminal.MAX_OUTPUT_CHARS)
        self.assertEqual(len(result["stderr"]), SafeTerminal.MAX_OUTPUT_CHARS)

    def test_opening_notepad_uses_fixed_executable_and_no_shell(self):
        preview = self.service.preview("open_notepad")
        process = MagicMock(pid=4321)
        with patch("jarvis.terminal.service.subprocess.Popen", return_value=process) as popen:
            result = self.service.execute_preview(preview["preview_id"], confirmed=True)
        args, kwargs = popen.call_args
        self.assertEqual(args[0], ["notepad.exe"])
        self.assertFalse(kwargs["shell"])
        self.assertTrue(result["launched"])
        self.assertEqual(result["process_id"], 4321)

    def test_workspace_listing_is_bounded_and_skips_hidden_items(self):
        (self.workspace / "visible.txt").write_text("hello", encoding="utf-8")
        (self.workspace / ".env").write_text("secret", encoding="utf-8")
        (self.workspace / ".hidden").mkdir()
        preview = self.service.preview("list_workspace")
        result = self.service.execute_preview(preview["preview_id"], confirmed=True)
        self.assertIn("visible.txt", result["stdout"])
        self.assertNotIn(".env", result["stdout"])
        self.assertNotIn(".hidden", result["stdout"])


if __name__ == "__main__":
    unittest.main()
