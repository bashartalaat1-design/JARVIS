import tempfile
import unittest
from pathlib import Path

from jarvis.filesystem.service import WorkspaceFileService
from jarvis.security.permissions import authorize_terminal_action


class WorkspaceBoundaryTests(unittest.TestCase):
    def test_blocks_parent_traversal(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "workspace"
            root.mkdir()
            service = WorkspaceFileService(root)
            with self.assertRaises(PermissionError):
                service.resolve_inside_workspace("../outside.txt")

    def test_reads_text_file_inside_workspace(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "workspace"
            root.mkdir()
            (root / "note.txt").write_text("jarvis test", encoding="utf-8")
            service = WorkspaceFileService(root)
            result = service.read_text("note.txt")
            self.assertEqual(result["content"], "jarvis test")


class TerminalPermissionTests(unittest.TestCase):
    def test_requires_explicit_approval(self):
        decision = authorize_terminal_action("python_version", approved=False)
        self.assertFalse(decision.allowed)

    def test_rejects_arbitrary_commands(self):
        decision = authorize_terminal_action("arbitrary_shell", approved=True)
        self.assertFalse(decision.allowed)

    def test_allows_approved_read_only_diagnostic(self):
        decision = authorize_terminal_action("python_version", approved=True)
        self.assertTrue(decision.allowed)


if __name__ == "__main__":
    unittest.main()
