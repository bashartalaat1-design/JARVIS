"""The two things he asked for at 1:04am, at the level they can be tested alone.

Learned actions: a sentence he gave once is stored with the call it ran, and only
that same sentence matches again - a different instruction is his to give.

Search that suggests: the block after a research answer comes from the same
excerpts the answer came from, is capped, and a model that will not answer leaves
the search exactly as it was.
"""

import json
import tempfile
import unittest
from pathlib import Path

from jarvis.intelligence.web_research import WebSearchService, parse_suggestions, suggest
from jarvis.memory.learned import LearnedActionStore

SENTENCE = "افتح نوت باد واكتب التقرير"


def build_store() -> LearnedActionStore:
    folder = tempfile.mkdtemp(prefix="jarvis-learned-")
    return LearnedActionStore(Path(folder) / "learned_actions.json")


class LearnedStoreTests(unittest.TestCase):
    def setUp(self):
        self.store = build_store()

    def test_a_new_store_is_empty(self):
        self.assertEqual(self.store.all(), [])

    def test_it_keeps_the_sentence_and_the_call_it_ran(self):
        saved = self.store.learn(
            SENTENCE,
            tool="none",
            steps=[
                {"tool": "open_app", "tool_argument": "نوت باد", "chat": "", "text": ""},
                {"tool": "type_text", "tool_argument": "", "chat": "", "text": "التقرير"},
            ],
        )
        self.assertEqual(saved.sentence, SENTENCE)
        self.assertEqual(saved.tools, ["open_app", "type_text"])
        self.assertEqual(self.store.all()[0].sentence, SENTENCE)

    def test_it_is_a_plain_json_list_with_the_call_in_it(self):
        self.store.learn(SENTENCE, tool="open_app", tool_argument="نوت باد")
        raw = json.loads(Path(self.store.path).read_text(encoding="utf-8"))
        self.assertIsInstance(raw, list)
        for field in ("key", "sentence", "tool", "tool_argument", "chat", "text", "steps", "created_at"):
            self.assertIn(field, raw[0])
        self.assertEqual(raw[0]["tool_argument"], "نوت باد")

    def test_the_newest_comes_first(self):
        self.store.learn("افتح يوتيوب", tool="open_app", tool_argument="يوتيوب")
        self.store.learn("افتح كروم", tool="open_app", tool_argument="كروم")
        self.assertEqual([item.sentence for item in self.store.all()], ["افتح كروم", "افتح يوتيوب"])

    def test_the_same_sentence_keeps_one_row(self):
        self.store.learn(SENTENCE, tool="open_app", tool_argument="نوت باد")
        self.store.learn(SENTENCE, tool="open_app", tool_argument="وورد")
        self.assertEqual(len(self.store.all()), 1)
        self.assertEqual(self.store.all()[0].tool_argument, "وورد")

    def test_matching_ignores_case_spacing_and_punctuation(self):
        self.store.learn("Open Notepad", tool="open_app", tool_argument="notepad")
        for message in ("open notepad", "  Open   Notepad  ", "Open Notepad!"):
            with self.subTest(message=message):
                self.assertIsNotNone(self.store.match(message))

    def test_a_different_instruction_does_not_match(self):
        self.store.learn("افتح يوتيوب", tool="open_app", tool_argument="يوتيوب")
        self.assertIsNone(self.store.match("افتح يوتيوب في كروم"))
        self.assertIsNone(self.store.match("افتح كروم"))

    def test_the_matched_call_has_the_shape_a_turn_has(self):
        self.store.learn(SENTENCE, tool="open_app", tool_argument="نوت باد")
        turn = self.store.match(SENTENCE).turn()
        self.assertEqual(turn["tool"], "open_app")
        self.assertEqual(turn["tool_argument"], "نوت باد")
        self.assertEqual(turn["steps"], [])

    def test_forget_one_and_forget_all(self):
        saved = self.store.learn(SENTENCE, tool="open_app", tool_argument="نوت باد")
        self.assertTrue(self.store.forget(saved.key))
        self.assertEqual(self.store.all(), [])
        self.store.learn(SENTENCE, tool="open_app", tool_argument="نوت باد")
        self.assertEqual(self.store.clear(), 1)
        self.assertEqual(self.store.all(), [])

    def test_a_file_that_will_not_parse_is_left_alone(self):
        Path(self.store.path).write_text("{ not json", encoding="utf-8")
        self.assertEqual(self.store.all(), [])
        self.assertEqual(Path(self.store.path).read_text(encoding="utf-8"), "{ not json")

    def test_nothing_to_learn_is_refused(self):
        with self.assertRaises(ValueError):
            self.store.learn("   ", tool="open_app", tool_argument="x")
        with self.assertRaises(ValueError):
            self.store.learn(SENTENCE, tool="none")


class FakeProvider:
    """A model that answers each call from a list, and records what it was asked."""

    def __init__(self, replies, error=None):
        self.replies = list(replies)
        self.error = error
        self.prompts = []

    def chat(self, prompt, history=None, max_tokens=180):
        self.prompts.append(prompt)
        if self.error is not None:
            raise self.error
        return self.replies.pop(0) if self.replies else ""


class SuggestionParsingTests(unittest.TestCase):
    def test_a_good_reply_becomes_the_block(self):
        raw = json.dumps({
            "summary": "السعر زاد 3% النهاردة [1].",
            "ideas": ["قارن بين بنكين", "استنى آخر الأسبوع", "خد قرار على المدى الطويل"],
            "offer": "أجيبلك جدول بالأسعار؟",
            "thin": False,
        }, ensure_ascii=False)
        parsed = parse_suggestions(raw)
        self.assertEqual(parsed["summary"], "السعر زاد 3% النهاردة [1].")
        self.assertEqual(len(parsed["ideas"]), 3)
        self.assertIn("جدول", parsed["offer"])
        self.assertFalse(parsed["thin"])

    def test_it_never_keeps_more_than_three_ideas(self):
        raw = json.dumps({"summary": "س", "ideas": ["1", "2", "3", "4", "5"], "offer": "", "thin": False},
                         ensure_ascii=False)
        self.assertEqual(len(parse_suggestions(raw)["ideas"]), 3)

    def test_a_reply_that_is_not_json_is_not_used(self):
        self.assertIsNone(parse_suggestions("الأسعار زادت شوية، ومفيش مصادر كفاية."))
        self.assertIsNone(parse_suggestions(""))

    def test_a_thin_answer_says_so(self):
        parsed = parse_suggestions(json.dumps({"summary": "المصادر قليلة", "ideas": [], "offer": "", "thin": True},
                                              ensure_ascii=False))
        self.assertTrue(parsed["thin"])

    def test_a_model_that_fails_leaves_no_block(self):
        provider = FakeProvider([], error=RuntimeError("down"))
        self.assertIsNone(suggest(provider, "سعر الدولار", ["[SOURCE 1] ..."], "اجابة"))


class ResearchWithSuggestionsTests(unittest.TestCase):
    def test_a_search_comes_back_with_the_block_generated_once(self):
        provider = FakeProvider([
            "الدولار بكام [1].",
            json.dumps({"summary": "سعر الدولار زاد [1].", "ideas": ["قارن بنكين"], "offer": "أجيبلك جدول؟",
                        "thin": False}, ensure_ascii=False),
        ])
        service = WebSearchService()
        service.videos_enabled = False  # this test stubs the web source only; videos have their own file
        service.search = lambda query, limit=8: [{"title": "سعر الدولار", "url": "https://example.com/usd",
                                                  "snippet": "الدولار"}]
        service.read_page = lambda url: {"title": "سعر الدولار", "url": url, "domain": "example.com",
                                         "text": "الدولار زاد 3% النهاردة."}
        result = service.research("سعر الدولار", provider)
        self.assertEqual(result["answer"], "الدولار بكام [1].")
        self.assertEqual(result["suggestions"]["ideas"], ["قارن بنكين"])
        # One call for the answer, one for the block: generated once per search.
        self.assertEqual(len(provider.prompts), 2)

    def test_a_search_still_works_when_the_block_cannot_be_written(self):
        provider = FakeProvider(["الدولار بكام [1].", "not json at all"])
        service = WebSearchService()
        service.videos_enabled = False  # this test stubs the web source only; videos have their own file
        service.search = lambda query, limit=8: [{"title": "سعر الدولار", "url": "https://example.com/usd",
                                                  "snippet": "الدولار"}]
        service.read_page = lambda url: {"title": "سعر الدولار", "url": url, "domain": "example.com",
                                         "text": "الدولار زاد 3% النهاردة."}
        result = service.research("سعر الدولار", provider)
        self.assertEqual(result["answer"], "الدولار بكام [1].")
        self.assertIsNone(result["suggestions"])


if __name__ == "__main__":
    unittest.main()
