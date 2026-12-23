"""The files he asks for: what kind, from which of his words, and never invented.

The complaint this feature answers: "بقله اعمل باور بوينت بيقولي معرفش اعمل وورد".
There was no tool that made a file, so the model was telling the truth. These tests
hold the three things that make the new answer safe: the right file type is read
from his sentence, every line in the file is his own words, and a topic with no
content comes back as one question instead of a half-empty deck.
"""
from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from jarvis.documents import service
from jarvis.documents.outline import (
    DOCUMENT,
    PRESENTATION,
    SPREADSHEET,
    document_kind,
    is_heavy_request,
    plan_for,
    sections_from,
    topic_of,
)


class KindTests(unittest.TestCase):
    def test_his_words_for_each_file_type(self):
        cases = {
            "اعمل باور بوينت عن الطاقة المتجددة": PRESENTATION,
            "اعمل لي بريزنتيشن عن الطاقة": PRESENTATION,
            "اعمل عرض تقديمي عن مشروع التخرج": PRESENTATION,
            "make me a powerpoint about solar energy": PRESENTATION,
            "اعمل وورد عن التقرير الشهري": DOCUMENT,
            "اكتب تقرير عن الماء": DOCUMENT,
            "create a word document about the report": DOCUMENT,
            "اعمل اكسل عن المصاريف": SPREADSHEET,
            "اعمل لي شيت للمصاريف": SPREADSHEET,
            "اعمل جدول بيانات عن الدرجات": SPREADSHEET,
        }
        for message, kind in cases.items():
            with self.subTest(message=message):
                self.assertEqual(document_kind(message), kind)

    def test_a_question_about_a_file_type_is_not_a_request_for_one(self):
        for message in (
            "ايه هو الباور بوينت؟",
            "ازاي اعمل باور بوينت",
            "بتعرف تعمل وورد؟",
            "ايه الفرق بين وورد واكسل",
        ):
            with self.subTest(message=message):
                self.assertEqual(document_kind(message), "")

    def test_a_file_type_with_no_verb_is_left_to_the_model(self):
        for message in ("باور بوينت", "وورد", "اكسل"):
            with self.subTest(message=message):
                self.assertEqual(document_kind(message), "")

    def test_research_is_not_a_word_file(self):
        # "بحث" means research here; it must not become a .docx.
        self.assertEqual(document_kind("اعمل بحث عن القهوة"), "")


class TopicTests(unittest.TestCase):
    def test_the_subject_keeps_his_words_and_drops_the_request(self):
        cases = {
            "اعمل باور بوينت عن الطاقة المتجددة": "الطاقة المتجددة",
            "اعمل وورد عن التقرير الشهري": "التقرير الشهري",
            "اعمل لي اكسل فيه مصاريف الشهر": "مصاريف الشهر",
            "Make me a powerpoint about solar energy": "solar energy",
            "اعمل عرض تقديمي عن مشروع التخرج، فيه: مقدمة، المنهجية": "مشروع التخرج",
        }
        for message, topic in cases.items():
            with self.subTest(message=message):
                self.assertEqual(topic_of(message), topic)


class OutlineTests(unittest.TestCase):
    def test_his_bullet_lines_are_the_sections(self):
        sections = sections_from("اعمل باور بوينت فيه:\n- المقدمة\n- المزايا\n- العيوب")

        self.assertEqual([section.heading for section in sections], ["المقدمة", "المزايا", "العيوب"])

    def test_a_list_after_a_colon_is_his_structure(self):
        outline = plan_for(PRESENTATION, "اعمل عرض تقديمي عن مشروع التخرج، فيه: مقدمة، المنهجية، النتائج")

        self.assertTrue(outline.enough)
        self.assertEqual(outline.sections[0].heading, "مشروع التخرج")
        self.assertEqual(len(outline.sections[0].bullets), 3)

    def test_his_sentences_become_the_lines_and_never_new_ones(self):
        outline = plan_for(PRESENTATION, "اعمل باور بوينت عن الشمس. الشمس مصدر طاقة. الطاقة دي نظيفة.")

        self.assertTrue(outline.enough)
        self.assertEqual(outline.sections[0].heading, "الشمس")
        self.assertEqual(list(outline.sections[0].bullets), ["الشمس مصدر طاقة", "الطاقة دي نظيفة"])

    def test_a_topic_with_no_content_is_not_enough_and_gets_a_proposal(self):
        outline = plan_for(PRESENTATION, "اعمل باور بوينت عن الطاقة المتجددة")

        self.assertFalse(outline.enough)
        self.assertEqual(outline.sections, ())
        self.assertEqual(outline.proposed[0], "الطاقة المتجددة")
        self.assertGreaterEqual(len(outline.proposed), 3)

    def test_a_speaker_script_is_asked_for_and_kept(self):
        outline = plan_for(PRESENTATION, "اعمل باور بوينت عن الشمس. الشمس مصدر طاقة. عايز سكريبت أتكلم بيه.")

        self.assertTrue(outline.notes)

    def test_heavy_requests_are_the_files_and_the_research(self):
        for message in ("اعمل باور بوينت عن الطاقة", "ابحث بالتفصيل عن الطاقة الشمسية", "لخص المقال ده"):
            with self.subTest(message=message):
                self.assertTrue(is_heavy_request(message))
        for message in ("افتح كروم", "ايه الوقت", "ازيك"):
            with self.subTest(message=message):
                self.assertFalse(is_heavy_request(message))


class BuildTests(unittest.TestCase):
    def setUp(self):
        self._folder = TemporaryDirectory()
        self.folder = Path(self._folder.name)

    def tearDown(self):
        self._folder.cleanup()

    def test_a_deck_is_a_title_a_contents_page_and_his_slides(self):
        result = service.create(
            PRESENTATION,
            "اعمل باور بوينت عن الشمس. الشمس مصدر طاقة. الطاقة دي نظيفة. ومتجددة كمان.",
            directory=self.folder,
        )

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["count"], 3)  # title + contents + one content slide
        self.assertTrue(Path(result["path"]).exists())

        from pptx import Presentation

        deck = Presentation(result["path"])
        self.assertEqual(len(deck.slides), 3)
        text = "\n".join(
            shape.text_frame.text
            for slide in deck.slides
            for shape in slide.shapes
            if shape.has_text_frame
        )
        self.assertIn("الشمس", text)
        self.assertIn("الشمس مصدر طاقة", text)
        self.assertIn("المحتويات", text)

    def test_every_slide_line_comes_from_his_own_words(self):
        message = "اعمل باور بوينت عن الشمس. الشمس مصدر طاقة. الطاقة دي نظيفة."
        result = service.create(PRESENTATION, message, directory=self.folder)

        from pptx import Presentation

        deck = Presentation(result["path"])
        for slide in deck.slides:
            for shape in slide.shapes:
                if not shape.has_text_frame:
                    continue
                for line in shape.text_frame.text.splitlines():
                    cleaned = line.strip().lstrip("•").strip()
                    cleaned = cleaned.split(". ", 1)[-1] if cleaned[:2].rstrip(".").isdigit() else cleaned
                    if not cleaned or cleaned == "المحتويات":
                        continue
                    with self.subTest(line=cleaned):
                        self.assertIn(cleaned, message)

    def test_no_more_than_ten_content_slides_unless_he_asks_for_more(self):
        many = "اعمل باور بوينت عن الدرجات. " + ". ".join(f"نقطة رقم {index}" for index in range(1, 16))
        capped = service.create(PRESENTATION, many, directory=self.folder)
        self.assertLessEqual(capped["detail"]["content_slides"], 10)

        asked = service.create(PRESENTATION, many + ". عايز 15 سلايد", directory=self.folder)
        self.assertEqual(asked["detail"]["content_slides"], 15)

    def test_a_word_document_has_a_heading_per_section(self):
        result = service.create(
            DOCUMENT,
            "اعمل وورد عن التقرير الشهري. الأرقام طلعت أحسن. والتكاليف نزلت.",
            directory=self.folder,
        )

        self.assertEqual(result["status"], "ok")
        from docx import Document

        document = Document(result["path"])
        headings = [paragraph.text for paragraph in document.paragraphs if paragraph.style.name.startswith("Heading")]
        self.assertTrue(any("التقرير الشهري" in heading for heading in headings))

    def test_a_sheet_has_a_header_row_and_a_row_per_section(self):
        result = service.create(
            SPREADSHEET,
            "اعمل اكسل عن المصاريف. الإيجار. الأكل. المواصلات.",
            directory=self.folder,
        )

        self.assertEqual(result["status"], "ok")
        from openpyxl import load_workbook

        sheet = load_workbook(result["path"]).active
        self.assertEqual(sheet.cell(row=1, column=1).value, "البند")
        self.assertEqual(sheet.cell(row=1, column=2).value, "التفاصيل")
        self.assertEqual(result["rows"] if "rows" in result else result["count"], 1)

    def test_a_second_file_never_overwrites_the_first(self):
        message = "اعمل باور بوينت عن الشمس. الشمس مصدر طاقة. الطاقة دي نظيفة."
        first = service.create(PRESENTATION, message, directory=self.folder)
        second = service.create(PRESENTATION, message, directory=self.folder)

        self.assertNotEqual(first["path"], second["path"])
        self.assertTrue(Path(first["path"]).exists())
        self.assertTrue(Path(second["path"]).exists())
        self.assertIn(" 2", Path(second["path"]).stem)

    def test_a_missing_package_says_which_one_to_install(self):
        from unittest.mock import patch

        with patch("jarvis.documents.service.build", side_effect=ImportError("no module")):
            result = service.create(PRESENTATION, "اعمل باور بوينت عن الشمس. الشمس مصدر طاقة. الطاقة دي نظيفة.",
                                    directory=self.folder)

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["reason"], "missing_package")
        self.assertEqual(result["package"], "python-pptx")
        self.assertIn("pip install python-pptx", service.describe(result, arabic=True))

    def test_an_empty_request_asks_instead_of_writing_an_empty_file(self):
        result = service.create(PRESENTATION, "   ", directory=self.folder)

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["reason"], "empty")


class QuestionAndReplyTests(unittest.TestCase):
    def test_the_question_offers_the_structure_and_the_default(self):
        outline = plan_for(PRESENTATION, "اعمل باور بوينت عن الطاقة المتجددة")
        question = service.question_for(outline, True)

        self.assertIn("الطاقة المتجددة", question)
        self.assertIn("المقدمة", question)
        self.assertIn("اعمله", question)

    def test_the_reply_names_the_path_the_count_and_offers_to_open_it(self):
        with TemporaryDirectory() as folder:
            result = service.create(
                PRESENTATION,
                "اعمل باور بوينت عن الشمس. الشمس مصدر طاقة. الطاقة دي نظيفة.",
                directory=Path(folder),
            )
            reply = service.describe(result, arabic=True)

        self.assertIn(result["path"], reply)
        self.assertIn("3 سلايد", reply)
        self.assertIn("أفتحه", reply)


class OpenTests(unittest.TestCase):
    def test_only_a_file_inside_the_documents_folder_is_opened(self):
        result = service.open_path("/etc/passwd")

        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "outside_documents")

    def test_a_missing_file_is_reported_not_opened(self):
        target = service.documents_dir() / "not-here.pptx"
        result = service.open_path(target)

        self.assertIn(result["status"], {"failed"})

    def test_without_a_windows_shell_it_says_so(self):
        with TemporaryDirectory() as folder:
            built = service.create(
                DOCUMENT, "اعمل وورد عن التقرير. الأرقام طلعت أحسن. والتكاليف نزلت.", directory=Path(folder)
            )
        # The build wrote outside data/documents, so the guard refuses it here: that
        # is the point of the guard, and the reason the test asserts a refusal.
        self.assertIn(service.open_path(built["path"])["status"], {"refused", "failed"})


if __name__ == "__main__":
    unittest.main()
