import os
import tempfile
import unittest
import zipfile
from pathlib import Path

from docx import Document
from openpyxl import Workbook
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from jarvis.filesystem.intelligence import FileIntelligenceService


class FileIntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.base = Path(self.temp.name)
        self.workspace = self.base / "workspace"
        self.workspace.mkdir()
        self.root = self.base / "approved-project"
        self.root.mkdir()
        self.registry = self.base / "file-roots.json"
        self.service = FileIntelligenceService(self.workspace, self.registry)
        self.approved = self.service.add_root(str(self.root))
        self.root_id = self.approved["root_id"]

    def tearDown(self):
        self.temp.cleanup()

    def test_user_approved_root_is_persistent(self):
        reloaded = FileIntelligenceService(self.workspace, self.registry)
        roots = reloaded.list_roots()
        self.assertTrue(any(item["root_id"] == self.root_id for item in roots))

    def test_cannot_add_drive_root(self):
        with self.assertRaises(PermissionError):
            self.service.add_root(str(Path(self.root.anchor)))

    def test_cannot_add_windows_system_folder(self):
        windir = os.environ.get("WINDIR")
        if windir and Path(windir).exists():
            with self.assertRaises(PermissionError):
                self.service.add_root(windir)

    def test_blocks_parent_traversal(self):
        with self.assertRaises(PermissionError):
            self.service.read_file(self.root_id, "../outside.txt")

    def test_blocks_sensitive_filename(self):
        (self.root / ".env").write_text("API_KEY=not-for-reading", encoding="utf-8")
        with self.assertRaises(PermissionError):
            self.service.read_file(self.root_id, ".env")

    def test_redacts_secret_assignments(self):
        file_path = self.root / "settings.py"
        file_path.write_text('APP_NAME = "JARVIS"\nAPI_KEY = "abcdefghijklmnopqrstuvwxyz012345"\n', encoding="utf-8")
        result = self.service.read_file(self.root_id, "settings.py")
        self.assertIn("JARVIS", result["content"])
        self.assertIn("[REDACTED: POSSIBLE SECRET]", result["content"])
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz012345", result["content"])

    def test_reads_plain_text(self):
        (self.root / "notes.txt").write_text("A local project note.", encoding="utf-8")
        result = self.service.read_file(self.root_id, "notes.txt")
        self.assertEqual(result["content"], "A local project note.")
        self.assertEqual(result["metadata"]["format"], "txt")

    def test_reads_docx_paragraphs_and_tables(self):
        path = self.root / "brief.docx"
        document = Document()
        document.add_paragraph("JARVIS project brief")
        table = document.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "Milestone"
        table.cell(0, 1).text = "File intelligence"
        document.save(path)
        result = self.service.read_file(self.root_id, "brief.docx")
        self.assertIn("JARVIS project brief", result["content"])
        self.assertIn("File intelligence", result["content"])

    def test_reads_xlsx_values(self):
        path = self.root / "report.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Results"
        sheet.append(["Metric", "Value"])
        sheet.append(["Test Count", 26])
        workbook.save(path)
        result = self.service.read_file(self.root_id, "report.xlsx")
        self.assertIn("Test Count | 26", result["content"])
        self.assertIn("[SHEET: Results]", result["content"])

    def test_reads_text_from_pdf(self):
        path = self.root / "sample.pdf"
        writer = PdfWriter()
        page = writer.add_blank_page(width=300, height=200)
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        font_ref = writer._add_object(font)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})
        })
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 30 120 Td (JARVIS PDF extraction test) Tj ET")
        page[NameObject("/Contents")] = writer._add_object(stream)
        with path.open("wb") as output:
            writer.write(output)
        result = self.service.read_file(self.root_id, "sample.pdf")
        self.assertIn("JARVIS PDF extraction test", result["content"])
        self.assertEqual(result["metadata"]["page_count"], 1)

    def test_rejects_unsafe_docx_zip_bomb(self):
        path = self.root / "unsafe.docx"
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("word/document.xml", "0" * (2 * 1024 * 1024))
        with self.assertRaises(ValueError):
            self.service.read_file(self.root_id, "unsafe.docx")

    def test_search_finds_content(self):
        (self.root / "source.py").write_text("def calculate_jarvis_value():\n    return 42\n", encoding="utf-8")
        results = self.service.search("calculate_jarvis_value", self.root_id)
        self.assertTrue(any(item["relative_path"] == "source.py" for item in results))

    def test_rejects_unsupported_and_oversized_files(self):
        (self.root / "archive.exe").write_bytes(b"not executable content")
        with self.assertRaises(ValueError):
            self.service.read_file(self.root_id, "archive.exe")
        large = self.root / "large.txt"
        large.write_bytes(b"x" * (8 * 1024 * 1024 + 1))
        with self.assertRaises(ValueError):
            self.service.read_file(self.root_id, "large.txt")

    def test_builtin_workspace_is_marked_and_cannot_be_removed(self):
        built_in = next(root for root in self.service.list_roots() if root["root_id"] == self.service._root_id(self.workspace))
        self.assertTrue(built_in["is_builtin"])
        with self.assertRaises(PermissionError):
            self.service.remove_root(built_in["root_id"])

    def test_browse_lists_only_safe_files(self):
        (self.root / "visible.txt").write_text("visible", encoding="utf-8")
        (self.root / ".env").write_text("SECRET=value", encoding="utf-8")
        result = self.service.browse(self.root_id)
        names = [item["name"] for item in result["items"]]
        self.assertIn("visible.txt", names)
        self.assertNotIn(".env", names)

    def test_blocks_symlinked_directory(self):
        outside = self.base / "outside-folder"
        outside.mkdir()
        (outside / "outside.txt").write_text("not in root", encoding="utf-8")
        link = self.root / "linked-folder"
        try:
            os.symlink(outside, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("This Windows account does not have symbolic-link creation enabled.")
        with self.assertRaises(PermissionError):
            self.service.browse(self.root_id, "linked-folder")

    def test_removes_user_root_but_keeps_workspace(self):
        self.service.remove_root(self.root_id)
        self.assertFalse(any(item["root_id"] == self.root_id for item in self.service.list_roots()))
        self.assertEqual(len(self.service.list_roots()), 1)


if __name__ == "__main__":
    unittest.main()
