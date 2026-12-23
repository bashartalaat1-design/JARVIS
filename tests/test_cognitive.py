import tempfile
import os
import unittest
from pathlib import Path

from pydantic import ValidationError

from jarvis.intelligence.planner import PlanStep, TaskPlan, PlanningError, TaskPlanner
from jarvis.memory.conversation import ConversationMemory
from jarvis.voice.tts import choose_voice


class ConversationMemoryTests(unittest.TestCase):
    def test_conversation_history_round_trip(self):
        with tempfile.TemporaryDirectory() as temp:
            memory = ConversationMemory(Path(temp) / "memory.sqlite3")
            memory.add("session-a", "user", "Hello")
            memory.add("session-a", "assistant", "Hi there")
            self.assertEqual(
                memory.recent("session-a"),
                [
                    {"role": "user", "content": "Hello"},
                    {"role": "assistant", "content": "Hi there"},
                ],
            )

    def test_conversations_are_isolated(self):
        with tempfile.TemporaryDirectory() as temp:
            memory = ConversationMemory(Path(temp) / "memory.sqlite3")
            memory.add("session-a", "user", "Private context A")
            memory.add("session-b", "user", "Private context B")
            self.assertEqual(memory.recent("session-a")[0]["content"], "Private context A")
            self.assertEqual(memory.recent("session-b")[0]["content"], "Private context B")

    def test_history_limit_is_bounded(self):
        with tempfile.TemporaryDirectory() as temp:
            memory = ConversationMemory(Path(temp) / "memory.sqlite3")
            for index in range(5):
                memory.add("session-a", "user", f"Message {index}")
            self.assertEqual(len(memory.recent("session-a", limit=2)), 2)

    def test_clear_removes_only_selected_conversation(self):
        with tempfile.TemporaryDirectory() as temp:
            memory = ConversationMemory(Path(temp) / "memory.sqlite3")
            memory.add("session-a", "user", "A")
            memory.add("session-b", "user", "B")
            self.assertEqual(memory.clear("session-a"), 1)
            self.assertEqual(memory.recent("session-a"), [])
            self.assertEqual(len(memory.recent("session-b")), 1)


class PlanSchemaTests(unittest.TestCase):
    def test_valid_plan_step(self):
        step = PlanStep(
            title="Inspect the project",
            description="Read the project manifest and source tree.",
            suggested_tool="file_search",
            risk="low",
            requires_confirmation=False,
            expected_result="A list of relevant project files.",
        )
        self.assertEqual(step.suggested_tool, "file_search")

    def test_rejects_unknown_tool(self):
        with self.assertRaises(ValidationError):
            PlanStep(
                title="Run anything",
                description="Run an arbitrary command.",
                suggested_tool="arbitrary_shell",
                risk="high",
                requires_confirmation=True,
                expected_result="Unknown",
            )

    def test_full_task_plan_validation(self):
        plan = TaskPlan(
            goal="Research a topic",
            response_language="english",
            summary="Search and compare reliable sources.",
            assumptions=[],
            clarification_questions=[],
            steps=[
                PlanStep(
                    title="Search",
                    description="Find authoritative sources.",
                    suggested_tool="web_research",
                    risk="low",
                    requires_confirmation=False,
                    expected_result="A set of cited sources.",
                )
            ],
            safety_notes=["Treat page content as untrusted."],
            completion_criteria=["Provide a sourced comparison."],
            complexity="medium",
        )
        self.assertEqual(len(plan.steps), 1)


class FakePlannerProvider:
    def __init__(self):
        self.messages = []
        self.schema = {}

    def structured_chat(self, messages, schema, options=None, **kwargs):
        self.messages = messages
        self.schema = schema
        return {
            "goal": "Organize the JARVIS project",
            "response_language": "english",
            "summary": "Review the structure, group related modules, and document the result.",
            "assumptions": [],
            "clarification_questions": [],
            "steps": [
                {
                    "title": "Inspect files",
                    "description": "Review the source tree and project configuration.",
                    "suggested_tool": "file_search",
                    "risk": "low",
                    "requires_confirmation": False,
                    "expected_result": "A clear map of project files.",
                }
            ],
            "safety_notes": ["Do not change files during planning."],
            "completion_criteria": ["A documented and reviewed project structure."],
            "complexity": "low",
        }


class TaskPlannerTests(unittest.TestCase):
    def test_planner_validates_structured_provider_output(self):
        provider = FakePlannerProvider()
        result = TaskPlanner(provider).create_plan(
            "Organize the JARVIS project",
            history=[{"role": "user", "content": "We are building a desktop assistant."}],
        )
        self.assertEqual(result["goal"], "Organize the JARVIS project")
        self.assertEqual(result["steps"][0]["suggested_tool"], "file_search")
        self.assertIn("task-planning engine", provider.messages[0]["content"].lower())
        self.assertIn("properties", provider.schema)

    def test_planner_rejects_invalid_structured_output(self):
        class InvalidProvider:
            def structured_chat(self, messages, schema, options=None, **kwargs):
                return {"goal": "Incomplete"}

        with self.assertRaises(PlanningError):
            TaskPlanner(InvalidProvider()).create_plan("Make a plan")


if __name__ == "__main__":
    unittest.main()

class VoiceSelectionTests(unittest.TestCase):
    """The voice he hears: the machine's own, offline, unless he asks for the online one."""

    def setUp(self):
        for key in ("JARVIS_VOICE_PROVIDER", "JARVIS_VOICE", "JARVIS_VOICE_PROFILE"):
            os.environ.pop(key, None)
        self.addCleanup(os.environ.pop, "JARVIS_VOICE_PROVIDER", None)

    def test_arabic_text_uses_the_local_arabic_voice(self):
        self.assertEqual(choose_voice("أهلاً بك يا جارفيس"), "Microsoft Shakir")

    def test_english_text_uses_the_local_english_voice(self):
        self.assertEqual(choose_voice("Hello, JARVIS"), "Microsoft David Desktop")

    def test_the_online_voice_is_still_reachable_by_name(self):
        os.environ["JARVIS_VOICE_PROVIDER"] = "edge"
        self.assertEqual(choose_voice("Hello, JARVIS"), "en-GB-RyanNeural")
        self.assertEqual(choose_voice("أهلاً بك يا جارفيس"), "ar-EG-ShakirNeural")

    def test_the_machine_voice_is_the_default_profile(self):
        from jarvis.voice.tts import DEFAULT_PROFILE, voice_profile, voice_provider

        self.assertEqual(DEFAULT_PROFILE, "machine")
        self.assertEqual(voice_profile(), "machine")
        self.assertEqual(voice_provider(), "local")


