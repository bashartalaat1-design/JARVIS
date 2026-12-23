import os
import tempfile
import time
import unittest
from pathlib import Path

from fastapi import HTTPException

from jarvis.api import files_find_api as api
from jarvis.filesystem.intelligence import (
    MAX_FIND_RESULTS,
    FileIntelligenceService,
    _name_score,
)


class FinderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.workspace = root / "workspace"
        self.workspace.mkdir()
        self.service = FileIntelligenceService(self.workspace, root / "roots.json")

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, relative, *, age_seconds=0, content=""):
        path = self.workspace / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        stamp = time.time() - age_seconds
        os.utime(path, (stamp, stamp))
        return path

    def test_a_fragment_finds_files_by_name(self):
        self.make("تقرير-يناير.txt")
        self.make("notes.md")
        found = self.service.find_by_name("تقرير")
        self.assertEqual(found["count"], 1)
        self.assertEqual(found["results"][0]["name"], "تقرير-يناير.txt")

    def test_the_newest_file_comes_first(self):
        self.make("report-old.txt", age_seconds=7200)
        self.make("report-new.txt", age_seconds=60)
        found = self.service.find_by_name("report")
        self.assertEqual([item["name"] for item in found["results"]], ["report-new.txt", "report-old.txt"])

    def test_each_result_carries_the_metadata_and_a_score(self):
        self.make("budget.xlsx", content="x" * 2048)
        item = self.service.find_by_name("budget")["results"][0]
        self.assertEqual(item["name"], "budget.xlsx")
        self.assertEqual(item["size_bytes"], 2048)
        self.assertTrue(item["modified"])
        self.assertEqual(item["score"], 100)
        self.assertTrue(item["path"].endswith("budget.xlsx"))
        self.assertEqual(item["relative_path"], "budget.xlsx")

    def test_the_score_ranks_an_exact_name_above_a_containing_one(self):
        self.assertEqual(_name_score("budget", "budget.xlsx"), 100)
        self.assertEqual(_name_score("budget", "budget-2026.xlsx"), 85)
        self.assertEqual(_name_score("budget", "my-budget.xlsx"), 70)
        self.assertEqual(_name_score("budget", "budgeting.xlsx"), 85)

    def test_case_and_arabic_marks_do_not_matter(self):
        self.make("أَحْمَد.pdf")
        found = self.service.find_by_name("احمد")
        self.assertEqual(found["count"], 1)

    def test_protected_names_are_never_listed(self):
        self.make("credentials.json")
        self.make("passwords.txt")
        self.make("id_rsa")
        self.assertEqual(self.service.find_by_name("cred")["count"], 0)
        self.assertEqual(self.service.find_by_name("password")["count"], 0)

    def test_a_short_fragment_is_refused(self):
        with self.assertRaises(ValueError):
            self.service.find_by_name("a")

    def test_the_result_count_is_capped(self):
        for index in range(30):
            self.make(f"invoice-{index:02d}.txt", age_seconds=index * 60)
        found = self.service.find_by_name("invoice")
        self.assertEqual(found["count"], MAX_FIND_RESULTS)
        self.assertEqual(found["total_matches"], 30)
        self.assertTrue(found["truncated"])

    def test_it_never_opens_a_file(self):
        big = self.make("photo.jpg")
        big.write_bytes(b"\xff\xd8\xff" + b"0" * 5000)
        found = self.service.find_by_name("photo")
        self.assertEqual(found["count"], 1)
        self.assertFalse(found["contents_read"])
        self.assertNotIn("excerpt", found["results"][0])
        self.assertNotIn("content", found["results"][0])

    def test_a_folder_name_does_not_count_as_a_file(self):
        (self.workspace / "budget-folder").mkdir()
        self.assertEqual(self.service.find_by_name("budget")["count"], 0)


class FinderRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        workspace = root / "workspace"
        workspace.mkdir()
        (workspace / "فاتورة-كهرباء.pdf").write_text("x", encoding="utf-8")
        self.original = api.file_intelligence
        api.file_intelligence = FileIntelligenceService(workspace, root / "roots.json")
        self.addCleanup(setattr, api, "file_intelligence", self.original)

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_route_exists(self):
        paths = {route.path for route in api.router.routes}
        self.assertEqual(paths, {"/api/files/find"})

    def test_the_route_returns_the_same_shape(self):
        payload = api.files_find(q="فاتورة")
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["count"], 1)

    def test_the_route_caps_the_limit(self):
        payload = api.files_find(q="فاتورة", limit=500)
        self.assertEqual(payload["status"], "ok")

    def test_the_route_refuses_a_fragment_the_service_rejects(self):
        with self.assertRaises(HTTPException) as caught:
            api.files_find(q="a")
        self.assertEqual(caught.exception.status_code, 400)


class MainWiringTests(unittest.TestCase):
    def test_main_routes_the_file_find_tool(self):
        source = (Path(__file__).resolve().parents[1] / "backend" / "jarvis" / "main.py").read_text(encoding="utf-8-sig")
        self.assertIn("from jarvis.api.files_find_api import router as files_find_router", source)
        self.assertIn("app.include_router(files_find_router)", source)
        self.assertIn("def file_find_action(", source)
        self.assertIn('"file_find": "files"', source)


if __name__ == "__main__":
    unittest.main()
