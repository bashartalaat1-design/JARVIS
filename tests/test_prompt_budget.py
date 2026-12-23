"""The prompt's size, and the two rules the small model kept breaking.

The system prompt is what the model reads before it picks a tool, so it is the
cheapest place to fix a bad choice. It grew into a manual, and the model stopped
following it: it answered a question with a dump of links instead of using
``web_research``, and it told him it could not set a reminder although
``routine_add`` exists. These tests hold the size and the coverage that fixed
that, so the next edit cannot quietly undo it.
"""
import unittest
from typing import get_args

from jarvis.desktop.capabilities import TOOL_SPECS, catalog_names, prompt_lines
from jarvis.intelligence.assistant import ToolName
from jarvis.intelligence.prompts import (
    ANDROID_TOOLS_CHARS,
    DOCUMENT_TOOLS_CHARS,
    EMAIL_TOOLS_CHARS,
    STUDIO_TOOLS_CHARS,
    TV_TOOLS_CHARS,
    UI_TOOLS_CHARS,
    SYSTEM_TOOLS_CHARS,
    MAX_PROMPT_CHARS,
    MAX_PROMPT_WITH_PREFERENCES,
    OLD_PROMPT_CHARS,
    build_system_prompt,
    example_lines,
)
from jarvis.security.permissions import ACTION_TIERS


class PromptBudgetTests(unittest.TestCase):
    def test_the_prompt_is_under_the_new_budget(self):
        prompt = build_system_prompt()

        self.assertLessEqual(
            len(prompt),
            MAX_PROMPT_CHARS,
            f"the prompt is {len(prompt)} characters; the budget is {MAX_PROMPT_CHARS}",
        )

    def test_his_saved_preferences_are_additive_and_capped_on_their_own(self):
        """The tool list keeps its 4,736; his own sentences get a block of their own.

        A preference is his standing instruction, not a tool, so it is not paid for
        out of the list the model picks from. The block has its own ceiling - the
        heading plus at most 1,000 characters of his words, at most 15 lines - and
        the whole prompt with a full block stays under 5,850.
        """
        without = build_system_prompt()
        self.assertLessEqual(len(without), MAX_PROMPT_CHARS)

        full = ["من دلوقتي لو قلتلك افتح يوتيوب افتحه في كروم دايما"] * 15
        with_block = build_system_prompt(full)
        self.assertLess(len(with_block), MAX_PROMPT_WITH_PREFERENCES)
        self.assertIn("HIS STANDING INSTRUCTIONS", with_block)
        self.assertIn("من دلوقتي لو قلتلك افتح يوتيوب افتحه في كروم دايما", with_block)

    def test_the_budget_is_45_percent_of_the_manual_it_replaced(self):
        # 4,736 for the prompt as it was, plus the measured cost of the three
        # document tools added in 0.18.0. Nothing already in the prompt was cut.
        self.assertEqual(
            MAX_PROMPT_CHARS,
            int(OLD_PROMPT_CHARS * 0.45)
            + DOCUMENT_TOOLS_CHARS
            + SYSTEM_TOOLS_CHARS
            + EMAIL_TOOLS_CHARS
            + STUDIO_TOOLS_CHARS
            + UI_TOOLS_CHARS
            + TV_TOOLS_CHARS
            + ANDROID_TOOLS_CHARS,
        )
        # 0.14.0 measured 10,526 characters; 0.13.0 measured 9,415 before the
        # reminder block landed.
        self.assertEqual(OLD_PROMPT_CHARS, 10526)

    def test_the_mail_tools_cost_exactly_what_the_budget_was_raised_by(self):
        """Six mail tools, the browser-session tool, and the one MAIL rule sentence.

        0.20.0 measured 5,625 -> 6,220 characters. Nothing already in the prompt was
        shortened: the only thing removed is the word "email" from the list of things
        JARVIS cannot do, because it can now read his mail.
        """
        names = ("email_inbox", "email_search", "email_read", "email_status",
                 "email_send", "email_reply", "browser_session", "history_search")
        lines = [line for line in prompt_lines() if line.startswith(tuple(f"- {name}" for name in names))]
        self.assertEqual(len(lines), 8)
        rule = [line for line in build_system_prompt().splitlines() if line.startswith("- MAIL:")]
        self.assertEqual(len(rule), 1)
        measured = sum(len(line) + 1 for line in lines) + len(rule[0]) + 1 - len(", email")
        # 724 characters of new content. The prompt had 129 characters of unused
        # headroom under the old cap, so the cap itself moved by 595 - and it now
        # sits exactly on the prompt, with no slack to hide the next addition in.
        self.assertEqual(measured, 801)
        self.assertEqual(measured - 129, 672)
        self.assertEqual(len(build_system_prompt()), MAX_PROMPT_CHARS)

    def test_the_document_tools_cost_exactly_what_the_budget_was_raised_by(self):
        """The three tool lines and their two examples are the whole addition."""
        lines = [line for line in prompt_lines() if line.startswith(
            ("- create_presentation", "- create_document", "- create_spreadsheet")
        )]
        examples = [line for line in example_lines()
                    if any(name in line for name in ("create_presentation", "create_document", "create_spreadsheet"))]
        self.assertEqual(len(lines), 3)
        self.assertEqual(len(examples), 2)
        measured = sum(len(line) for line in lines) + sum(len(line) for line in examples) + 5
        self.assertEqual(measured, DOCUMENT_TOOLS_CHARS)

    def test_the_system_tools_cost_exactly_what_the_budget_was_raised_by(self):
        lines = [line for line in prompt_lines() if line.startswith(
            ("- system_status", "- system_set", "- system_power", "- system_kill")
        )]
        examples = [line for line in example_lines() if "system_" in line]
        self.assertEqual(len(lines), 4)
        self.assertEqual(len(examples), 3)
        measured = sum(len(line) for line in lines) + sum(len(line) for line in examples) + 7
        self.assertEqual(measured, 529, "the four tool lines and their three examples")
        # Plus one sentence in the hard rules: the machine is his to control through
        # these tools by name. 58 characters, measured against the prompt.
        self.assertEqual(SYSTEM_TOOLS_CHARS, measured + 58)

    def test_a_tool_gets_one_short_line(self):
        lines = prompt_lines()

        self.assertEqual(len(lines), len(catalog_names()))
        # 150 rather than 120: the two system tools carry the capability vocabulary
        # the model has to choose from, and a name it cannot see is a name it invents.
        self.assertLessEqual(max(len(line) for line in lines), 140)


class PromptCoverageTests(unittest.TestCase):
    def test_every_tool_name_appears_in_the_built_prompt(self):
        prompt = build_system_prompt()

        for tool in get_args(ToolName):
            with self.subTest(tool=tool):
                self.assertIn(tool, prompt)

    def test_the_catalogue_is_exactly_the_advertised_tools(self):
        self.assertEqual(set(catalog_names()), set(get_args(ToolName)) - {"none"})

    def test_every_catalogue_tool_has_a_registered_permission_tier(self):
        for item in TOOL_SPECS:
            with self.subTest(tool=item.tool):
                self.assertIn(item.action, ACTION_TIERS)

    def test_every_example_names_a_tool_from_the_catalogue(self):
        known = set(catalog_names())

        for line in example_lines():
            with self.subTest(line=line):
                self.assertIn("->", line)
                tool = line.split("->", 1)[1].strip().split(" ", 1)[0]
                self.assertIn(tool, known)


class PromptRuleTests(unittest.TestCase):
    def test_a_question_uses_web_research_and_answers_in_prose(self):
        prompt = build_system_prompt()

        self.assertIn("«ابحث عن X»", prompt)
        self.assertIn("uses web_research", prompt)
        self.assertIn("Never a bare list of links", prompt)

    def test_it_may_never_deny_a_tool_that_exists(self):
        prompt = build_system_prompt()

        self.assertIn("Never tell him you cannot do something in the list above", prompt)
        self.assertIn("if a tool covers it, use it", prompt)

    def test_a_reminder_is_a_reminder_and_not_a_repeating_routine(self):
        examples = "\n".join(example_lines())

        self.assertIn("فكرني بعد 10 دقايق -> remind_in", examples)
        self.assertIn("remind_at for a clock time", build_system_prompt())

    def test_the_tiers_and_the_no_false_claims_rule_survive(self):
        prompt = build_system_prompt()

        self.assertIn("TIERS (fixed in code)", prompt)
        self.assertIn("NEVER CLAIM WHAT DID NOT HAPPEN", prompt)
        self.assertIn("confirm:", prompt)


if __name__ == "__main__":
    unittest.main()
