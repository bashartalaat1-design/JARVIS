"""His standing instructions: saved as he said them, printed in the next prompt.

The store is a small JSON file, so most of these tests are about the two rules
that matter: the sentence is kept exactly as it arrived, and it is in the prompt
the very next turn without anyone restarting anything.

The prompt test is the one that would have caught the obvious mistake - saving a
preference and then building the prompt from a constant captured at import time,
which is how the prompt worked before this feature.
"""

import json
import tempfile
import unittest
from pathlib import Path

from jarvis.api.preferences_api import build_router
from jarvis.intelligence.assistant import AssistantBrain
from jarvis.intelligence.prompts import MAX_PREFERENCE_LINES, build_system_prompt
from jarvis.memory.preferences import MAX_PROMPT_LINES, PreferenceStore

try:
    from fakes import FakeLLM
except ImportError:  # running as tests.<module>
    from tests.fakes import FakeLLM

SENTENCE = "من دلوقتي لو قلتلك افتح يوتيوب افتحه في كروم"


def build_store() -> PreferenceStore:
    folder = tempfile.mkdtemp(prefix="jarvis-preferences-")
    return PreferenceStore(Path(folder) / "preferences.json")


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.store = build_store()

    def test_a_new_store_is_empty(self):
        self.assertEqual(self.store.all(), [])
        self.assertEqual(self.store.prompt_lines(), [])

    def test_the_sentence_is_saved_as_he_said_it(self):
        saved = self.store.add(SENTENCE, source_text=f"خلي بالك {SENTENCE}")
        self.assertEqual(saved.value, SENTENCE)
        self.assertEqual(saved.source_text, f"خلي بالك {SENTENCE}")
        self.assertEqual(self.store.all()[0].value, SENTENCE)

    def test_it_is_a_plain_json_list_of_the_four_fields(self):
        self.store.add(SENTENCE, source_text="خلي بالك " + SENTENCE)
        raw = json.loads((self.store.path).read_text(encoding="utf-8"))
        self.assertIsInstance(raw, list)
        self.assertEqual(set(raw[0]), {"key", "value", "source_text", "created_at"})

    def test_the_newest_comes_first(self):
        self.store.add("اول حاجة")
        self.store.add("تاني حاجة")
        self.assertEqual([item.value for item in self.store.all()], ["تاني حاجة", "اول حاجة"])

    def test_saying_the_same_thing_twice_keeps_one_line(self):
        self.store.add(SENTENCE)
        self.store.add(SENTENCE)
        self.assertEqual(len(self.store.all()), 1)

    def test_an_empty_sentence_is_refused(self):
        with self.assertRaises(ValueError):
            self.store.add("   ")

    def test_delete_by_key(self):
        saved = self.store.add(SENTENCE)
        self.assertTrue(self.store.delete(saved.key))
        self.assertEqual(self.store.all(), [])

    def test_delete_by_the_sentence_itself(self):
        self.store.add(SENTENCE)
        self.assertTrue(self.store.delete(SENTENCE))
        self.assertEqual(self.store.all(), [])

    def test_deleting_what_is_not_there_says_so(self):
        self.assertFalse(self.store.delete("مفيش حاجة بالاسم ده"))

    def test_clear_forgets_everything(self):
        self.store.add("اول حاجة")
        self.store.add("تاني حاجة")
        self.assertEqual(self.store.clear(), 2)
        self.assertEqual(self.store.all(), [])

    def test_a_file_that_will_not_parse_is_not_overwritten(self):
        self.store.path.write_text("{ this is not json", encoding="utf-8")
        self.assertEqual(self.store.all(), [])
        self.assertEqual(self.store.path.read_text(encoding="utf-8"), "{ this is not json")

    def test_a_hand_written_file_is_read(self):
        self.store.path.write_text(
            json.dumps([{"key": "k", "value": "دايمًا افتح كروم", "source_text": "دايمًا افتح كروم",
                         "created_at": "2026-12-22T00:00:00+00:00"}]),
            encoding="utf-8",
        )
        self.assertEqual(self.store.all()[0].value, "دايمًا افتح كروم")

    def test_it_writes_one_file_and_nothing_else(self):
        self.store.add(SENTENCE)
        self.assertEqual([path.name for path in Path(self.store.path).parent.iterdir()], ["preferences.json"])


class PromptTests(unittest.TestCase):
    def setUp(self):
        self.store = build_store()

    def test_a_saved_preference_is_in_the_next_built_prompt(self):
        llm = FakeLLM({"reply": "تمام", "tool": "none"})
        brain = AssistantBrain(llm, preferences=self.store)
        brain.respond("إيه أخبار المذاكرة")
        self.assertNotIn(SENTENCE, llm.last_messages[0]["content"])

        # He says it once, in a chat turn that saved it. The very next turn the
        # model receives already carries it, with nothing restarted.
        self.store.add(SENTENCE)
        brain.respond("إيه أخبار المذاكرة")
        self.assertIn(SENTENCE, llm.last_messages[0]["content"])

    def test_the_prompt_carries_his_standing_instructions_heading(self):
        self.store.add(SENTENCE)
        prompt = AssistantBrain.system_prompt(self.store)
        self.assertIn("HIS STANDING INSTRUCTIONS", prompt)
        self.assertIn("follow them like a rule", prompt)
        self.assertIn(SENTENCE, prompt)

    def test_the_newest_fifteen_only(self):
        for index in range(20):
            self.store.add(f"حاجة رقم {index}")
        lines = self.store.prompt_lines()
        self.assertEqual(len(lines), MAX_PROMPT_LINES)
        self.assertEqual(lines[0], "حاجة رقم 19")
        prompt = build_system_prompt(lines)
        self.assertIn("حاجة رقم 19", prompt)
        self.assertNotIn("حاجة رقم 4\n", prompt)

    def test_no_preferences_leaves_the_prompt_as_it_was(self):
        self.assertEqual(build_system_prompt(), build_system_prompt([]))
        self.assertNotIn("HIS STANDING INSTRUCTIONS", build_system_prompt())
        self.assertEqual(MAX_PROMPT_LINES, MAX_PREFERENCE_LINES)

    def test_the_prompt_still_carries_the_tools_and_the_tiers(self):
        self.store.add(SENTENCE)
        prompt = AssistantBrain.system_prompt(self.store)
        for expected in ("open_app", "remember_preference", "screen_click", "TIERS (fixed in code)"):
            with self.subTest(expected=expected):
                self.assertIn(expected, prompt)

    def test_a_brain_without_a_store_builds_the_plain_prompt(self):
        brain = AssistantBrain(FakeLLM({"reply": "تمام", "tool": "none"}))
        self.assertEqual(brain.system_prompt(), build_system_prompt())


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.store = build_store()
        self.routes = {}
        for entry in build_router(self.store).routes:
            for method in entry.methods:
                self.routes[(entry.path, method)] = entry.endpoint

    def test_get_lists_what_is_saved(self):
        self.store.add(SENTENCE)
        payload = self.routes[("/api/preferences", "GET")]()
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["preferences"][0]["value"], SENTENCE)
        self.assertTrue(payload["local_only"])

    def test_delete_one(self):
        saved = self.store.add(SENTENCE)
        payload = self.routes[("/api/preferences/{preference_key}", "DELETE")](saved.key)
        self.assertTrue(payload["deleted"])
        self.assertEqual(self.store.all(), [])

    def test_delete_something_that_is_not_there_is_a_404(self):
        from fastapi import HTTPException

        with self.assertRaises(HTTPException) as caught:
            self.routes[("/api/preferences/{preference_key}", "DELETE")]("nope")
        self.assertEqual(caught.exception.status_code, 404)

    def test_delete_all_needs_confirm(self):
        from fastapi import HTTPException

        self.store.add(SENTENCE)
        with self.assertRaises(HTTPException) as caught:
            self.routes[("/api/preferences", "DELETE")](confirm="")
        self.assertEqual(caught.exception.status_code, 400)
        self.assertEqual(len(self.store.all()), 1)

        payload = self.routes[("/api/preferences", "DELETE")](confirm="all")
        self.assertEqual(payload["deleted"], 1)
        self.assertEqual(self.store.all(), [])


if __name__ == "__main__":
    unittest.main()
