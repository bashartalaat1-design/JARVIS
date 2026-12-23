"""The document request, end to end through the chat route.

Three things are checked here, and each one is a complaint he actually made:

* "بقله اعمل باور بوينت بيقولي معرفش اعمل وورد" - a deck request makes a deck,
  through the router, with no model in the way.
* a topic with no content comes back as one question, and his "اعمله" builds
  exactly the structure he was shown;
* "بيفكر كتير وميرجعش" - a heavy request with no capable provider ends in one
  honest line naming the provider, not two minutes of a small model guessing.
"""
from __future__ import annotations

import atexit
import ctypes
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MAIN = None
_ROOT = Path(tempfile.mkdtemp(prefix="jarvis-documents-"))
_ORIGINAL_WINDLL = getattr(ctypes, "windll", None)
atexit.register(shutil.rmtree, _ROOT, True)


class _AnyCall:
    def __call__(self, *args, **kwargs):
        return 0

    def __getattr__(self, name):
        return _AnyCall()


def _stub_windows_modules():
    ctypes.windll = types.SimpleNamespace(user32=_AnyCall(), kernel32=_AnyCall(), shcore=_AnyCall())
    pythoncom = types.ModuleType("pythoncom")
    pythoncom.CoInitialize = lambda *args, **kwargs: None
    pythoncom.CoUninitialize = lambda *args, **kwargs: None
    pywinauto = types.ModuleType("pywinauto")
    pywinauto.Desktop = object
    uia_defines = types.ModuleType("pywinauto.uia_defines")
    uia_defines.IUIA = object
    sys.modules.setdefault("pythoncom", pythoncom)
    sys.modules.setdefault("pywinauto", pywinauto)
    sys.modules.setdefault("pywinauto.uia_defines", uia_defines)


def setUpModule():
    global MAIN
    _stub_windows_modules()
    if "jarvis.main" in sys.modules:
        MAIN = sys.modules["jarvis.main"]
        return
    for key, folder in (("DATA_DIR", "data"), ("WORKSPACE_DIR", "workspace"), ("LOGS_DIR", "logs")):
        os.environ[key] = str(_ROOT / folder)
    from jarvis.core import config

    config.settings.data_dir = _ROOT / "data"
    config.settings.workspace_dir = _ROOT / "workspace"
    config.settings.logs_dir = _ROOT / "logs"
    for folder in (_ROOT / "data", _ROOT / "workspace", _ROOT / "logs"):
        folder.mkdir(parents=True, exist_ok=True)
    import jarvis.main as main_module

    MAIN = main_module


def tearDownModule():
    if _ORIGINAL_WINDLL is None:
        try:
            del ctypes.windll
        except AttributeError:
            pass
    else:
        ctypes.windll = _ORIGINAL_WINDLL


class RaisingBrain:
    """A model that cannot answer a heavy request, the way the provider layer says it."""

    def __init__(self, error):
        self.error = error

    def respond(self, message, history=None, **kwargs):
        raise self.error


class DocumentChatTests(unittest.TestCase):
    def chat(self, message, conversation_id="doc-test"):
        return MAIN.chat(MAIN.ChatRequest(message=message, conversation_id=conversation_id))

    def test_a_deck_request_makes_a_deck_and_offers_to_open_it(self):
        answer = self.chat(
            "اعمل باور بوينت عن الشمس. الشمس مصدر طاقة. الطاقة دي نظيفة. ومتجددة كمان.",
            conversation_id="doc-deck",
        )

        self.assertTrue(answer["executed"])
        self.assertEqual(answer["tool_request"]["tool"], "create_presentation")
        path = Path(str(answer["action"]["path"]))
        self.assertTrue(path.exists(), f"{path} was not written")
        self.assertEqual(path.suffix, ".pptx")
        self.assertIn(str(path), answer["reply"])
        self.assertIn("أفتحه", answer["reply"])

    def test_a_word_request_makes_a_word_file_and_not_a_deck(self):
        answer = self.chat(
            "اعمل وورد عن التقرير الشهري. الأرقام طلعت أحسن. والتكاليف نزلت.",
            conversation_id="doc-word",
        )

        path = Path(str(answer["action"]["path"]))
        self.assertEqual(path.suffix, ".docx")
        self.assertTrue(path.exists())

    def test_a_topic_with_no_content_asks_one_question_then_builds_what_he_approved(self):
        first = self.chat("اعمل باور بوينت عن الطاقة المتجددة", conversation_id="doc-ask")

        self.assertFalse(first["executed"])
        self.assertIn("الطاقة المتجددة", first["reply"])
        self.assertIn("اعمله", first["reply"])
        self.assertEqual(MAIN.pending_documents.peek("doc-ask").mode, "create")

        second = self.chat("اعمله", conversation_id="doc-ask")

        self.assertTrue(second["executed"])
        path = Path(str(second["action"]["path"]))
        self.assertTrue(path.exists())
        # The headings he said yes to are the ones in the deck.
        from pptx import Presentation

        deck = Presentation(str(path))
        text = "\n".join(
            shape.text_frame.text
            for slide in deck.slides
            for shape in slide.shapes
            if shape.has_text_frame
        )
        self.assertIn("المقدمة", text)

    def test_a_no_drops_the_pending_document(self):
        self.chat("اعمل باور بوينت عن الطاقة المتجددة", conversation_id="doc-no")
        answer = self.chat("لا", conversation_id="doc-no")

        self.assertFalse(answer["executed"])
        self.assertIsNone(MAIN.pending_documents.peek("doc-no"))

    def test_a_heavy_request_with_no_capable_provider_ends_in_one_honest_line(self):
        from jarvis.intelligence.providers import HeavyRequestUnavailable

        error = HeavyRequestUnavailable("groq failed", provider="groq", reason="HTTP 429")
        original = MAIN.assistant
        MAIN.assistant = RaisingBrain(error)
        self.addCleanup(setattr, MAIN, "assistant", original)

        answer = self.chat("لخص المقال ده بالتفصيل", conversation_id="doc-heavy")

        self.assertEqual(answer["status"], "ok")
        self.assertTrue(answer.get("heavy_unavailable"))
        self.assertIn("groq", answer["reply"])
        self.assertIn("الموديل المحلي", answer["reply"])
        self.assertFalse(answer["executed"])

    def test_an_empty_answer_from_the_cloud_is_named_not_a_503(self):
        from jarvis.intelligence.providers import EmptyAnswerUnavailable

        error = EmptyAnswerUnavailable("groq returned an empty answer", provider="groq")
        original = MAIN.assistant
        MAIN.assistant = RaisingBrain(error)
        self.addCleanup(setattr, MAIN, "assistant", original)

        answer = self.chat("ايه الأخبار", conversation_id="empty-answer")

        self.assertEqual(answer["status"], "ok")
        self.assertTrue(answer.get("empty_answer"))
        self.assertIn("groq", answer["reply"])
        self.assertIn("فاضية", answer["reply"])

    def test_a_cloud_provider_that_fails_never_ends_the_turn_in_a_bare_503(self):
        from jarvis.intelligence.ollama_provider import OllamaUnavailable

        class CloudStub:
            name = "groq"
            model = "llama-3.3-70b-versatile"
            is_cloud = True
            timeout = 1
            last_reply = None

            def status(self):
                return {"provider": "groq", "connected": True, "model": self.model}

        original_llm = MAIN.llm
        original_brain = MAIN.assistant
        MAIN.llm = CloudStub()
        MAIN.assistant = RaisingBrain(OllamaUnavailable("HTTP 500 from the provider"))
        self.addCleanup(setattr, MAIN, "llm", original_llm)
        self.addCleanup(setattr, MAIN, "assistant", original_brain)

        answer = self.chat("ايه الأخبار", conversation_id="cloud-down")

        self.assertEqual(answer["status"], "ok")
        self.assertIn("groq", answer["reply"])
        self.assertFalse(answer["executed"])

    def test_an_ordinary_request_still_gets_the_503_when_no_model_answers(self):
        from jarvis.intelligence.ollama_provider import OllamaUnavailable

        original = MAIN.assistant
        MAIN.assistant = RaisingBrain(OllamaUnavailable("ollama is down"))
        self.addCleanup(setattr, MAIN, "assistant", original)

        with self.assertRaises(Exception) as caught:
            self.chat("ايه الأخبار", conversation_id="doc-down")

        self.assertEqual(getattr(caught.exception, "status_code", None), 503)


if __name__ == "__main__":
    unittest.main()
