import unittest

from pydantic import ValidationError

from jarvis.intelligence.assistant import (
    AssistantBrain,
    AssistantTurn,
    app_name_from_request,
    describe_action,
    is_arabic,
    is_cancellation,
    is_confirmation,
)


class FakeProvider:
    def __init__(self, payload):
        self.payload = payload
        self.messages = []
        self.schema = {}
        self.options = {}

    def structured_chat(self, messages, schema, options=None, **kwargs):
        self.messages = messages
        self.schema = schema
        self.options = options or {}
        return self.payload


class SystemPromptTests(unittest.TestCase):
    def setUp(self):
        self.prompt = AssistantBrain.system_prompt()

    def test_states_what_jarvis_can_do(self):
        for tool in (
            "open_app",
            "list_apps",
            "terminal_action",
            "web_search",
            "web_research",
            "file_search",
            "file_read",
            "screen_capture",
            "screen_analyze",
            "screen_elements",
        ):
            with self.subTest(tool=tool):
                self.assertIn(tool, self.prompt)

    def test_states_what_is_not_built(self):
        lowered = self.prompt.lower()
        self.assertIn("what you cannot do yet", lowered)
        self.assertIn("run arbitrary shell", lowered)

    def test_asks_for_short_egyptian_arabic_answers(self):
        lowered = self.prompt.lower()
        self.assertIn("two or three sentences", lowered)
        self.assertIn("egyptian arabic", lowered)
        self.assertIn("as an ai", lowered)

    def test_forbids_false_claims_and_requires_structured_tool_request(self):
        lowered = self.prompt.lower()
        self.assertIn("never claim you opened", lowered)
        self.assertIn("tool_argument", lowered)
        self.assertIn("return only json", lowered)


class AssistantTurnTests(unittest.TestCase):
    def test_rejects_unknown_tool(self):
        with self.assertRaises(ValidationError):
            AssistantTurn(reply="ok", tool="delete_everything")

    def test_accepts_tool_request(self):
        turn = AssistantTurn(reply="بفتحه.", tool="open_app", tool_argument="واتساب")
        self.assertEqual(turn.tool, "open_app")


class RespondTests(unittest.TestCase):
    def test_uses_schema_constrained_output(self):
        provider = FakeProvider({"reply": "تمام.", "tool": "open_app", "tool_argument": "واتساب"})
        result = AssistantBrain(provider).respond("افتح واتساب")
        self.assertEqual(result["tool"], "open_app")
        self.assertEqual(result["tool_argument"], "واتساب")
        self.assertIn("properties", provider.schema)
        self.assertEqual(provider.messages[0]["role"], "system")
        self.assertIn("open_app", provider.messages[0]["content"])
        self.assertEqual(provider.messages[-1]["content"], "افتح واتساب")

    def test_history_is_passed_through(self):
        provider = FakeProvider({"reply": "أيوه.", "tool": "none", "tool_argument": ""})
        AssistantBrain(provider).respond(
            "وماذا بعد؟",
            history=[{"role": "user", "content": "أهلاً"}, {"role": "system", "content": "ignored"}],
        )
        roles = [message["role"] for message in provider.messages]
        self.assertEqual(roles, ["system", "user", "user"])

    def test_missing_argument_downgrades_tool_request(self):
        provider = FakeProvider({"reply": "أي برنامج؟", "tool": "open_app", "tool_argument": "   "})
        result = AssistantBrain(provider).respond("افتح حاجة")
        self.assertEqual(result["tool"], "none")
        self.assertEqual(result["tool_argument"], "")

    def test_invalid_payload_raises_value_error(self):
        provider = FakeProvider({"reply": "", "tool": "none", "tool_argument": ""})
        with self.assertRaises(ValueError):
            AssistantBrain(provider).respond("hi")


class DirectAppRequestTests(unittest.TestCase):
    def test_extracts_arabic_app_request(self):
        self.assertEqual(app_name_from_request("افتح واتساب"), "واتساب")
        self.assertEqual(app_name_from_request("شغل تليجرام"), "تليجرام")
        self.assertEqual(app_name_from_request("افتح لي كروم"), "لي كروم")

    def test_extracts_english_app_request(self):
        self.assertEqual(app_name_from_request("open whatsapp"), "whatsapp")
        self.assertEqual(app_name_from_request("Open Chrome"), "chrome")
        self.assertEqual(app_name_from_request("launch spotify"), "spotify")

    def test_ignores_ordinary_sentences(self):
        for message in ("ازيك", "افتح", "whatsapp", "النت فصل عندي", ""):
            with self.subTest(message=message):
                self.assertIsNone(app_name_from_request(message))


class SpokenAnswerTests(unittest.TestCase):
    def test_recognises_arabic_and_english_yes(self):
        for spoken in ("أيوه", "ايوه", "ايوه افتحه", "تمام", "تمام يا جارفيس", "يلا", "yes", "ok", "open it"):
            with self.subTest(spoken=spoken):
                self.assertTrue(is_confirmation(spoken), spoken)

    def test_recognises_arabic_and_english_no(self):
        for spoken in ("لا", "لأ", "بلاش", "إلغاء", "no", "cancel", "never mind"):
            with self.subTest(spoken=spoken):
                self.assertTrue(is_cancellation(spoken), spoken)

    def test_a_new_request_is_not_a_yes(self):
        for spoken in ("افتح واتساب", "open whatsapp", "وريني الملفات", "أيوه بس افتح تليجرام"):
            with self.subTest(spoken=spoken):
                self.assertFalse(is_confirmation(spoken), spoken)

    def test_empty_message_is_not_an_answer(self):
        self.assertFalse(is_confirmation(""))
        self.assertFalse(is_cancellation(""))


class DescribeActionTests(unittest.TestCase):
    def test_detects_arabic(self):
        self.assertTrue(is_arabic("افتح واتساب"))
        self.assertFalse(is_arabic("open whatsapp"))

    def test_confirmation_required_arabic(self):
        text = describe_action(
            {"status": "confirmation_required", "app": {"name": "WhatsApp"}}, "افتح واتساب"
        )
        self.assertIn("تأكيد", text)
        self.assertIn("WhatsApp", text)

    def test_confirmation_required_english(self):
        text = describe_action(
            {"status": "confirmation_required", "app": {"name": "WhatsApp"}}, "open whatsapp"
        )
        self.assertIn("confirmation", text.lower())

    def test_ambiguous_lists_candidates(self):
        text = describe_action(
            {
                "status": "ambiguous",
                "candidates": [{"name": "Photos"}, {"name": "Photos Legacy"}],
            },
            "open photos",
        )
        self.assertIn("Photos Legacy", text)

    def test_not_found_says_so(self):
        text = describe_action({"status": "not_found", "query": "foo"}, "open foo")
        self.assertIn("foo", text)
        self.assertIn("could not find", text.lower())

    def test_list_apps_reports_count(self):
        text = describe_action({"status": "completed", "tool": "list_apps", "count": 12}, "list apps")
        self.assertIn("12", text)

    def test_cancelled_and_expired_are_explicit(self):
        self.assertIn("مش هفتحه", describe_action({"status": "cancelled"}, "أيوه"))
        self.assertIn("expired", describe_action({"status": "expired"}, "yes"))

    def test_unwired_tool_never_claims_success(self):
        # No advertised tool answers this way any more (tests/test_tool_wiring.py
        # proves it); a name with no handler behind it still must not claim success.
        text = describe_action({"status": "not_executed", "tool": "format_disk"}, "format the disk")
        self.assertIn("not wired to chat", text.lower())


if __name__ == "__main__":
    unittest.main()
