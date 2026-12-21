import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from jarvis.filesystem.actions import (
    FileActionError,
    FileActionService,
    ProtectedPathError,
    is_protected,
)


class _FakeDownload:
    """Stands in for a urllib response so downloads can be tested offline."""

    def __init__(self, payload: bytes, url: str = "https://example.com/file.bin", headers: dict | None = None):
        self._payload = payload
        self._position = 0
        self.headers = headers or {"Content-Length": str(len(payload))}
        self._url = url
        self.closed = False

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            chunk = self._payload[self._position:]
        else:
            chunk = self._payload[self._position:self._position + size]
        self._position += len(chunk)
        return chunk

    def geturl(self) -> str:
        return self._url

    def close(self) -> None:
        self.closed = True


class FileActionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.data = self.root / "data"
        self.service = FileActionService(self.data)
        self.work = self.root / "work"
        self.work.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    # ------------------------------------------------------------------ undo

    def test_copy_then_undo_removes_the_copy(self):
        source = self.work / "notes.txt"
        source.write_text("hello", encoding="utf-8")
        destination = self.work / "copy.txt"

        result = self.service.run("copy", {"source": str(source), "destination": str(destination)})
        self.assertEqual(result["status"], "done")
        self.assertTrue(result["undoable"])
        self.assertEqual(destination.read_text(encoding="utf-8"), "hello")

        undone = self.service.undo(result["entry_id"])
        self.assertEqual(undone["status"], "undone")
        self.assertFalse(destination.exists())
        self.assertTrue(source.exists())

    def test_copy_over_existing_file_needs_confirmation_and_restores_it(self):
        source = self.work / "new.txt"
        source.write_text("new", encoding="utf-8")
        destination = self.work / "old.txt"
        destination.write_text("old", encoding="utf-8")

        with self.assertRaises(FileActionError):
            self.service.run("copy", {"source": str(source), "destination": str(destination)})
        self.assertEqual(destination.read_text(encoding="utf-8"), "old")

        preview = self.service.preview("copy", {"source": str(source), "destination": str(destination)})
        self.assertIn(str(destination), preview["summary"])
        result = self.service.execute_preview(preview["preview_id"], confirmed=True)
        self.assertEqual(destination.read_text(encoding="utf-8"), "new")

        self.service.undo(result["entry_id"])
        self.assertEqual(destination.read_text(encoding="utf-8"), "old")

    def test_move_requires_preview_and_undo_moves_it_back(self):
        source = self.work / "before.txt"
        source.write_text("body", encoding="utf-8")
        destination = self.work / "after.txt"
        params = {"source": str(source), "destination": str(destination)}

        with self.assertRaises(FileActionError):
            self.service.run("move", params)
        self.assertTrue(source.exists())

        preview = self.service.preview("move", params)
        self.assertEqual(preview["paths"], [str(source), str(destination)])
        with self.assertRaises(PermissionError):
            self.service.execute_preview(preview["preview_id"], confirmed=False)
        result = self.service.execute_preview(preview["preview_id"], confirmed=True)
        self.assertFalse(source.exists())
        self.assertTrue(destination.exists())

        self.service.undo(result["entry_id"])
        self.assertTrue(source.exists())
        self.assertFalse(destination.exists())

    def test_rename_requires_preview_and_undo_restores_the_name(self):
        target = self.work / "draft.txt"
        target.write_text("text", encoding="utf-8")
        params = {"path": str(target), "new_name": "final.txt"}

        with self.assertRaises(FileActionError):
            self.service.run("rename", params)
        preview = self.service.preview("rename", params)
        self.assertIn("final.txt", preview["summary"])
        result = self.service.execute_preview(preview["preview_id"], confirmed=True)
        self.assertTrue((self.work / "final.txt").exists())
        self.assertFalse(target.exists())

        self.service.undo(result["entry_id"])
        self.assertTrue(target.exists())
        self.assertFalse((self.work / "final.txt").exists())

    def test_rename_refuses_a_path_separator(self):
        target = self.work / "draft.txt"
        target.write_text("text", encoding="utf-8")
        with self.assertRaises(FileActionError):
            self.service.preview("rename", {"path": str(target), "new_name": "sub/final.txt"})
        with self.assertRaises(FileActionError):
            self.service.preview("rename", {"path": str(target), "new_name": "final?"})

    def test_preview_is_single_use_and_cancellable(self):
        target = self.work / "gone.txt"
        target.write_text("x", encoding="utf-8")
        with patch("jarvis.filesystem.actions.recycle_path") as recycle:
            recycle.side_effect = lambda path: path.unlink()
            preview = self.service.preview("delete", {"path": str(target)})
            self.service.execute_preview(preview["preview_id"], confirmed=True)
            with self.assertRaises(PermissionError):
                self.service.execute_preview(preview["preview_id"], confirmed=True)

        other = self.work / "kept.txt"
        other.write_text("x", encoding="utf-8")
        second = self.service.preview("delete", {"path": str(other)})
        self.assertTrue(self.service.cancel_preview(second["preview_id"]))
        self.assertFalse(self.service.cancel_preview(second["preview_id"]))

    def test_expired_preview_is_rejected(self):
        target = self.work / "expiring.txt"
        target.write_text("x", encoding="utf-8")
        with patch("jarvis.filesystem.actions.PREVIEW_TTL_SECONDS", 0):
            preview = self.service.preview("delete", {"path": str(target)})
        with self.assertRaises(PermissionError):
            self.service.execute_preview(preview["preview_id"], confirmed=True)
        self.assertTrue(target.exists())

    def test_copying_a_file_into_its_own_folder_is_refused(self):
        source = self.work / "self.txt"
        source.write_text("keep", encoding="utf-8")
        with self.assertRaises(FileActionError):
            self.service.run("copy", {"source": str(source), "destination": str(self.work)})
        with self.assertRaises(FileActionError):
            self.service.run("move", {"source": str(source), "destination": str(self.work)})
        self.assertEqual(source.read_text(encoding="utf-8"), "keep")

    # ------------------------------------------------------------------ delete

    def test_delete_goes_to_the_recycle_bin_and_undo_restores_it(self):
        target = self.work / "old.txt"
        target.write_text("keep me", encoding="utf-8")

        def fake_recycle(path: Path):
            path.unlink()
            return {"recycled": True}

        with patch("jarvis.filesystem.actions.recycle_path", side_effect=fake_recycle) as recycle:
            preview = self.service.preview("delete", {"path": str(target)})
            result = self.service.execute_preview(preview["preview_id"], confirmed=True)
            recycle.assert_called_once()

        self.assertFalse(target.exists())
        self.assertTrue(result["undoable"])
        self.service.undo(result["entry_id"])
        self.assertEqual(target.read_text(encoding="utf-8"), "keep me")

    def test_delete_without_a_backup_says_it_is_only_in_the_recycle_bin(self):
        target = self.work / "huge.bin"
        target.write_bytes(b"0" * 10)

        def fake_recycle(path: Path):
            path.unlink()
            return {"recycled": True}

        with patch.object(self.service, "_backup", return_value=None), patch(
            "jarvis.filesystem.actions.recycle_path", side_effect=fake_recycle
        ):
            preview = self.service.preview("delete", {"path": str(target)})
            result = self.service.execute_preview(preview["preview_id"], confirmed=True)

        self.assertFalse(result["undoable"])
        self.assertIn("Recycle Bin", result["note"])
        with self.assertRaises(FileActionError):
            self.service.undo(result["entry_id"])

    def test_delete_never_calls_a_hard_unlink_directly(self):
        target = self.work / "guarded.txt"
        target.write_text("x", encoding="utf-8")
        with patch("jarvis.filesystem.actions.recycle_path", side_effect=FileActionError("no recycle bin here")):
            preview = self.service.preview("delete", {"path": str(target)})
            with self.assertRaises(FileActionError):
                self.service.execute_preview(preview["preview_id"], confirmed=True)
        self.assertTrue(target.exists())

    # ------------------------------------------------------------------ text edits

    def test_replace_writes_a_backup_first_and_undo_restores_it(self):
        target = self.work / "config.txt"
        target.write_text("old", encoding="utf-8")
        params = {"path": str(target), "content": "new", "mode": "replace"}

        with self.assertRaises(FileActionError):
            self.service.run("write_text", params)

        preview = self.service.preview("write_text", params)
        result = self.service.execute_preview(preview["preview_id"], confirmed=True)
        self.assertEqual(target.read_text(encoding="utf-8"), "new")

        backups = list((self.data / "file_backups").iterdir())
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "old")

        self.service.undo(result["entry_id"])
        self.assertEqual(target.read_text(encoding="utf-8"), "old")

    def test_append_runs_without_confirmation_and_undo_truncates(self):
        target = self.work / "log.txt"
        target.write_text("line one", encoding="utf-8")
        result = self.service.run("write_text", {"path": str(target), "content": "\nline two", "mode": "append"})
        self.assertEqual(target.read_text(encoding="utf-8"), "line one\nline two")
        self.service.undo(result["entry_id"])
        self.assertEqual(target.read_text(encoding="utf-8"), "line one")

    def test_create_folder_then_undo_removes_it(self):
        target = self.work / "reports" / "2026"
        result = self.service.run("create_folder", {"path": str(target)})
        self.assertTrue(target.is_dir())
        self.service.undo(result["entry_id"])
        self.assertFalse((self.work / "reports").exists())

    def test_backup_folder_stays_bounded(self):
        target = self.work / "diary.txt"
        target.write_text("first", encoding="utf-8")
        with patch("jarvis.filesystem.actions.MAX_BACKUP_FILES", 1):
            first = self.service.preview("write_text", {"path": str(target), "content": "second", "mode": "replace"})
            first_result = self.service.execute_preview(first["preview_id"], confirmed=True)
            second = self.service.preview("write_text", {"path": str(target), "content": "third", "mode": "replace"})
            self.service.execute_preview(second["preview_id"], confirmed=True)

        self.assertEqual(len(list((self.data / "file_backups").iterdir())), 1)
        with self.assertRaises(FileActionError):
            self.service.undo(first_result["entry_id"])

    def test_oversized_item_is_not_backed_up(self):
        target = self.work / "big.bin"
        target.write_bytes(b"0" * 2048)
        with patch("jarvis.filesystem.actions.MAX_BACKUP_ITEM_BYTES", 512):
            with self.assertRaises(FileActionError):
                preview = self.service.preview("write_text", {"path": str(target), "content": "x", "mode": "replace"})
                self.service.execute_preview(preview["preview_id"], confirmed=True)
        self.assertEqual(target.read_bytes(), b"0" * 2048)

    # ------------------------------------------------------------------ download

    def test_download_writes_the_file_and_undo_removes_it(self):
        payload = b"report bytes"
        with patch("jarvis.filesystem.actions._open_download_stream", return_value=_FakeDownload(payload)):
            result = self.service.run("download", {"url": "https://example.com/report.pdf", "folder": str(self.work)})
        target = self.work / "report.pdf"
        self.assertTrue(target.exists())
        self.assertEqual(target.read_bytes(), payload)
        self.service.undo(result["entry_id"])
        self.assertFalse(target.exists())

    def test_download_is_size_capped(self):
        payload = b"x" * 5000
        with patch("jarvis.filesystem.actions._open_download_stream", return_value=_FakeDownload(payload)), patch(
            "jarvis.filesystem.actions.MAX_DOWNLOAD_BYTES", 1000
        ):
            with self.assertRaises(FileActionError):
                self.service.run("download", {"url": "https://example.com/big.bin", "folder": str(self.work)})
        self.assertEqual(list(self.work.iterdir()), [])

    def test_download_refuses_a_non_http_url(self):
        for url in ("file:///C:/Windows/System32/drivers/etc/hosts", "ftp://example.com/a.bin", "javascript:alert(1)"):
            with self.assertRaises(FileActionError):
                self.service.run("download", {"url": url, "folder": str(self.work)})

    def test_download_does_not_overwrite_an_existing_name(self):
        existing = self.work / "report.pdf"
        existing.write_text("mine", encoding="utf-8")
        with patch("jarvis.filesystem.actions._open_download_stream", return_value=_FakeDownload(b"new")):
            result = self.service.run("download", {"url": "https://example.com/report.pdf", "folder": str(self.work)})
        self.assertEqual(existing.read_text(encoding="utf-8"), "mine")
        self.assertEqual(Path(result["path"]).name, "report (1).pdf")

    # ------------------------------------------------------------------ blocklist

    def test_protected_windows_paths_are_named(self):
        cases = [
            r"C:\Windows\System32\drivers\etc\hosts",
            r"C:\Program Files\SomeApp\app.exe",
            r"C:\Program Files (x86)\SomeApp\app.exe",
            r"C:\ProgramData\JARVIS\state.json",
            r"C:\Users\Bashar\AppData\Local\Temp\scratch.txt",
            r"D:\$Recycle.Bin\S-1-5-21",
            r"D:\System Volume Information\tracking.log",
            r"C:\Users\Bashar\.ssh\id_rsa",
            r"C:\Users\Bashar\.aws\credentials",
            r"C:\Users\Bashar\.kube\config",
            r"C:\Users\Bashar\AppData\Local\Google\Chrome\User Data\Default\Cookies",
        ]
        for raw in cases:
            self.assertIsNotNone(is_protected(raw), f"should be protected: {raw}")

    def test_ordinary_paths_are_not_protected(self):
        for raw in (r"D:\Documents\report.pdf", r"C:\Users\Bashar\Desktop\notes.txt", r"E:\Media\film.mp4"):
            self.assertIsNone(is_protected(raw), f"should be allowed: {raw}")

    def test_service_refuses_a_protected_path(self):
        blocked = self.work / "AppData" / "Local" / "secret.txt"
        with self.assertRaises(ProtectedPathError):
            self.service.run("write_text", {"path": str(blocked), "content": "x", "mode": "replace"})
        with self.assertRaises(ProtectedPathError):
            self.service.preview("delete", {"path": str(blocked)})

    def test_backup_and_undo_store_are_protected(self):
        with self.assertRaises(ProtectedPathError):
            self.service.preview("delete", {"path": str(self.service.backup_root / "old-backup.txt")})
        with self.assertRaises(ProtectedPathError):
            self.service.preview("delete", {"path": str(self.data / "file_actions.sqlite3")})

    def test_relative_paths_are_refused(self):
        with self.assertRaises(FileActionError):
            self.service.run("create_folder", {"path": "reports"})

    def test_symbolic_links_are_refused(self):
        real = self.work / "real.txt"
        real.write_text("x", encoding="utf-8")
        link = self.work / "link.txt"
        try:
            link.symlink_to(real)
        except (OSError, NotImplementedError):
            self.skipTest("This platform does not allow creating symbolic links in the test.")
        with self.assertRaises(FileActionError):
            self.service.preview("delete", {"path": str(link)})

    # ------------------------------------------------------------------ history

    def test_history_lists_the_newest_action_first(self):
        first = self.work / "one.txt"
        first.write_text("1", encoding="utf-8")
        self.service.run("copy", {"source": str(first), "destination": str(self.work / "one-copy.txt")})
        self.service.run("create_folder", {"path": str(self.work / "folder")})

        entries = self.service.history(10)
        self.assertGreaterEqual(len(entries), 2)
        self.assertEqual(entries[0]["operation"], "create_folder")
        self.assertTrue(all("entry_id" in entry for entry in entries))

    def test_undo_twice_is_refused(self):
        target = self.work / "once.txt"
        target.write_text("x", encoding="utf-8")
        result = self.service.run("copy", {"source": str(target), "destination": str(self.work / "once-copy.txt")})
        self.service.undo(result["entry_id"])
        with self.assertRaises(FileActionError):
            self.service.undo(result["entry_id"])

    def test_unknown_operation_is_refused(self):
        with self.assertRaises(FileActionError):
            self.service.run("encrypt", {"path": str(self.work)})


if __name__ == "__main__":
    unittest.main()
