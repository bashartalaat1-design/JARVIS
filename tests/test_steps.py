"""The step loop: order, the permission tiers, the pause, the failure, the summary.

The loop is tested with a recorder standing in for the dispatcher, which is what
``main.py`` passes in production. Nothing here needs Windows, a model, or a
desktop: ``run_steps`` only asks ``decide()``, calls the dispatcher, and writes
the reply from what came back.
"""

import unittest
from unittest.mock import patch

from pydantic import ValidationError

from jarvis.intelligence.assistant import (
    AssistantBrain,
    AssistantTurn,
    clean_steps,
)
from jarvis.intelligence.steps import (
    MAX_STEPS,
    PausedPlan,
    PendingPlans,
    Step,
    cancelled_reply,
    run_steps,
    steps_from_turn,
)
from jarvis.security.permissions import ActionTier, PermissionDecision, decide


class FakeProvider:
    def __init__(self, payload):
        self.payload = payload
        self.messages = []
        self.schema = {}

    def structured_chat(self, messages, schema, options=None, **kwargs):
        self.messages = messages
        self.schema = schema
        return self.payload


class Recorder:
    """A dispatcher that records each step and answers the way main.py would."""

    def __init__(self, results=None, fail_on=None, raises_on=None):
        self.calls = []
        self.results = dict(results or {})
        self.fail_on = dict(fail_on or {})
        self.raises_on = dict(raises_on or {})

    def __call__(self, step):
        self.calls.append(step)
        tool = step["tool"]
        if tool in self.raises_on:
            raise self.raises_on[tool]
        if tool in self.fail_on:
            return self.fail_on[tool]
        if tool in self.results:
            return self.results[tool]
        if tool == "open_app":
            return {"status": "launched", "tool": "open_app", "app": {"name": step["tool_argument"].title()}}
        if tool == "type_text":
            return {
                "status": "ok",
                "action": "input.type",
                "window_title": "Document1",
                "detail": {"chars": len(step["text"])},
            }
        return {"status": "ok", "tool": tool}


def word_then_type():
    return [
        Step(index=1, tool="open_app", tool_argument="word"),
        Step(index=2, tool="type_text", text="تقرير الأسبوع"),
    ]


class TwoAutoStepsTests(unittest.TestCase):
    def test_two_auto_steps_run_in_order(self):
        dispatch = Recorder()
        run = run_steps(word_then_type(), dispatch, arabic=True)

        self.assertEqual(run.status, "completed")
        self.assertEqual([call["tool"] for call in dispatch.calls], ["open_app", "type_text"])
        self.assertEqual([call["index"] for call in dispatch.calls], [1, 2])
        self.assertTrue(dispatch.calls[0]["confirmed"] is False)
        self.assertEqual([row["status"] for row in run.public()], ["executed", "executed"])
        self.assertTrue(run.executed)

    def test_the_summary_is_written_from_the_step_results(self):
        run = run_steps(word_then_type(), Recorder(), arabic=True)

        self.assertIn("خلصت خطوتين", run.reply)
        self.assertIn("Word", run.reply)
        self.assertIn("Document1", run.reply)
        self.assertIn("1)", run.reply)
        self.assertIn("2)", run.reply)

    def test_the_english_summary_is_english(self):
        run = run_steps(word_then_type(), Recorder(), arabic=False)

        self.assertIn("Ran 2 steps", run.reply)
        self.assertIn("opened Word", run.reply)

    def test_every_step_is_audited_with_its_index_and_result(self):
        rows = []
        run_steps(word_then_type(), Recorder(), arabic=True, audit=lambda kind, details: rows.append((kind, details)))

        self.assertEqual([kind for kind, _ in rows], ["chat_step", "chat_step"])
        self.assertEqual([details["index"] for _, details in rows], [1, 2])
        self.assertEqual([details["of"] for _, details in rows], [2, 2])
        self.assertEqual([details["status"] for _, details in rows], ["executed", "executed"])
        self.assertEqual([details["tier"] for _, details in rows], ["auto", "auto"])
        self.assertEqual([details["tool"] for _, details in rows], ["open_app", "type_text"])


def confirm_only(action, *, confirmed=False):
    """The boundary as it would read with ``whatsapp.send_message`` back on confirm.

    Nothing in the chat registry is confirm tier today: a send and a routine save
    are auto. The loop's own confirm branch still has to work, because it is what
    stops a plan at the next confirm-tier step someone registers, so these tests
    put the tier back for the length of one test instead of keeping a dead tool in
    the registry just to have something to pause on.
    """
    if action == "whatsapp.send_message":
        return PermissionDecision(
            allowed=bool(confirmed),
            reason="ask once, show the exact text, and act only after the user says yes",
            tier=ActionTier.CONFIRM,
        )
    return decide(action, confirmed=confirmed)


class ConfirmStepTests(unittest.TestCase):
    """The pause: one question, the exact text, and the rest of the plan kept."""

    def plan(self):
        return [
            Step(index=1, tool="whatsapp_open_chat", chat="سارة"),
            Step(index=2, tool="whatsapp_send_message", chat="سارة", text="هتأخر نص ساعة"),
            Step(index=3, tool="type_text", text="تم"),
        ]

    def run_plan(self, dispatch, **kwargs):
        with patch("jarvis.intelligence.steps.decide", side_effect=confirm_only):
            return run_steps(self.plan(), dispatch, **kwargs)

    def test_an_auto_step_then_a_confirm_step_pauses(self):
        dispatch = Recorder()
        run = self.run_plan(dispatch, arabic=True)

        self.assertEqual(run.status, "awaiting_confirmation")
        self.assertEqual([call["tool"] for call in dispatch.calls], ["whatsapp_open_chat"])
        self.assertEqual(
            [row["status"] for row in run.public()],
            ["executed", "awaiting_confirmation", "skipped"],
        )
        self.assertFalse(run.public()[1]["executed"])

    def test_the_pause_shows_the_exact_text_and_asks(self):
        run = self.run_plan(Recorder(), arabic=True)

        self.assertIn("هتأخر نص ساعة", run.reply)
        self.assertIn("سارة", run.reply)
        self.assertIn("أيوه", run.reply)
        self.assertIn("الخطوة 2 من 3", run.reply)
        self.assertIn("فتحت شات سارة", run.reply)

    def test_the_pause_keeps_the_remaining_steps(self):
        run = self.run_plan(Recorder(), arabic=True)

        self.assertIsNotNone(run.paused)
        self.assertEqual([step.tool for step in run.paused.steps], ["whatsapp_send_message", "type_text"])
        self.assertEqual(run.paused.total, 3)
        self.assertEqual([record.index for record in run.paused.done], [1])

    def test_the_remaining_steps_resume_after_his_yes(self):
        dispatch = Recorder()
        paused = self.run_plan(dispatch, arabic=True).paused
        dispatch.calls.clear()

        with patch("jarvis.intelligence.steps.decide", side_effect=confirm_only):
            run = run_steps(
                paused.steps,
                dispatch,
                arabic=True,
                confirmed={paused.steps[0].index},
                done=paused.done,
                total=paused.total,
            )

        self.assertEqual(run.status, "completed")
        self.assertEqual([call["tool"] for call in dispatch.calls], ["whatsapp_send_message", "type_text"])
        self.assertTrue(dispatch.calls[0]["confirmed"])
        self.assertFalse(dispatch.calls[1]["confirmed"])
        self.assertEqual([row["status"] for row in run.public()], ["executed", "executed", "executed"])
        self.assertIn("خلصت 3 خطوات", run.reply)
        self.assertIn("بعتت لـ سارة", run.reply)

    def test_a_step_that_asks_for_confirmation_pauses_the_loop(self):
        dispatch = Recorder(
            results={"open_app": {"status": "confirmation_required", "app": {"name": "Word"}, "preview_id": "x" * 30}}
        )
        run = run_steps(word_then_type(), dispatch, arabic=False)

        self.assertEqual(run.status, "awaiting_confirmation")
        self.assertEqual(len(dispatch.calls), 1)
        self.assertEqual([row["status"] for row in run.public()], ["awaiting_confirmation", "skipped"])
        self.assertIn("needs your confirmation", run.reply)

    def test_a_second_confirm_step_pauses_again(self):
        dispatch = Recorder()
        steps = [
            Step(index=1, tool="whatsapp_send_message", chat="سارة", text="أول"),
            Step(index=2, tool="whatsapp_send_message", chat="أحمد", text="تاني"),
        ]
        with patch("jarvis.intelligence.steps.decide", side_effect=confirm_only):
            first = run_steps(steps, dispatch, arabic=True)
            self.assertEqual(first.status, "awaiting_confirmation")

            second = run_steps(
                first.paused.steps,
                dispatch,
                arabic=True,
                confirmed={first.paused.steps[0].index},
                done=first.paused.done,
                total=first.paused.total,
            )
        self.assertEqual(second.status, "awaiting_confirmation")
        self.assertEqual(second.paused.steps[0].index, 2)
        self.assertIn("تاني", second.reply)

    def test_saying_no_drops_the_rest(self):
        paused = self.run_plan(Recorder(), arabic=True).paused
        reply = cancelled_reply(paused, arabic=True)

        self.assertIn("لغيت", reply)
        self.assertIn("فتحت شات سارة", reply)


class SendStepTests(unittest.TestCase):
    """A send inside a plan is auto tier: it goes out in its turn, in its chat."""

    def plan(self):
        return [
            Step(index=1, tool="whatsapp_open_chat", chat="سارة"),
            Step(index=2, tool="whatsapp_send_message", chat="سارة", text="هتأخر نص ساعة"),
            Step(index=3, tool="type_text", text="تم"),
        ]

    def test_a_send_step_does_not_pause_the_plan(self):
        dispatch = Recorder()
        run = run_steps(self.plan(), dispatch, arabic=True)

        self.assertEqual(run.status, "completed")
        self.assertIsNone(run.paused)
        self.assertEqual(
            [call["tool"] for call in dispatch.calls],
            ["whatsapp_open_chat", "whatsapp_send_message", "type_text"],
        )
        self.assertEqual([row["status"] for row in run.public()], ["executed", "executed", "executed"])

    def test_the_summary_says_what_was_sent_and_to_whom(self):
        run = run_steps(self.plan(), Recorder(), arabic=True)

        self.assertIn("بعتت لـ سارة", run.reply)
        self.assertNotIn("أيوه", run.reply)
        self.assertNotIn("تأكيد", run.reply)


class NeverStepTests(unittest.TestCase):
    def plan(self):
        return [
            Step(index=1, tool="open_app", tool_argument="word"),
            Step(index=2, tool="files.delete", tool_argument="تقرير.docx"),
            Step(index=3, tool="type_text", text="تم"),
        ]

    def test_a_never_step_refuses_everything(self):
        dispatch = Recorder()
        run = run_steps(self.plan(), dispatch, arabic=True)

        self.assertEqual(dispatch.calls, [])
        self.assertEqual(run.status, "refused")
        self.assertFalse(run.executed)
        self.assertEqual([row["status"] for row in run.public()], ["skipped", "refused", "skipped"])

    def test_the_refusal_is_one_sentence(self):
        run = run_steps(self.plan(), Recorder(), arabic=True)

        self.assertIn("ممنوعة", run.reply)
        self.assertTrue(run.reply.endswith("."))
        self.assertNotIn("\n", run.reply)

    def test_the_boundary_is_asked_before_anything_runs(self):
        with patch("jarvis.intelligence.steps.decide", wraps=decide) as boundary:
            run_steps(self.plan(), Recorder(), arabic=True)

        self.assertTrue(boundary.called)
        asked = [call.args[0] for call in boundary.call_args_list]
        self.assertIn("chat.tool.files.delete", asked)

    def test_a_registered_never_action_is_refused_too(self):
        # Registered never-tier action, reached through the tool table.
        with patch.dict("jarvis.intelligence.steps.TOOL_PERMISSION", {"wipe_disk": "files.delete"}):
            run = run_steps([Step(index=1, tool="wipe_disk")], Recorder(), arabic=False)

        self.assertEqual(run.status, "refused")
        self.assertIn("never tier", run.reply)


class FailingStepTests(unittest.TestCase):
    def plan(self):
        return [
            Step(index=1, tool="open_app", tool_argument="chrome"),
            Step(index=2, tool="type_text", text="secret"),
            Step(index=3, tool="press_keys", tool_argument="enter"),
        ]

    def test_a_failing_middle_step_stops_the_loop(self):
        dispatch = Recorder(fail_on={"type_text": {"status": "refused", "action": "input.type", "reason": "password_field"}})
        run = run_steps(self.plan(), dispatch, arabic=True)

        self.assertEqual(run.status, "failed")
        self.assertEqual([call["tool"] for call in dispatch.calls], ["open_app", "type_text"])
        self.assertEqual([row["status"] for row in run.public()], ["executed", "failed", "skipped"])

    def test_the_reply_says_which_step_failed_and_what_is_untouched(self):
        dispatch = Recorder(fail_on={"type_text": {"status": "refused", "action": "input.type"}})
        run = run_steps(self.plan(), dispatch, arabic=True)

        self.assertIn("الخطوة 2", run.reply)
        self.assertIn("type_text", run.reply)
        self.assertIn("press_keys", run.reply)
        self.assertIn("فتحت Chrome", run.reply)

    def test_a_missing_app_is_named_as_the_reason(self):
        dispatch = Recorder(fail_on={"open_app": {"status": "not_found", "tool": "open_app"}})
        run = run_steps(self.plan(), dispatch, arabic=True)

        self.assertEqual(run.status, "failed")
        self.assertIn("مش لاقي البرنامج", run.reply)
        self.assertEqual([call["tool"] for call in dispatch.calls], ["open_app"])

    def test_a_tool_that_is_not_wired_to_chat_fails_the_step(self):
        # The real dispatcher no longer answers this way for any advertised tool
        # (tests/test_tool_wiring.py proves it). The loop still has to fail a step
        # that comes back not executed, and say why, whatever produced it.
        dispatch = Recorder(results={"web_search": {"status": "not_executed", "tool": "web_search"}})
        run = run_steps([Step(index=1, tool="web_search", tool_argument="weather")], dispatch, arabic=False)

        self.assertEqual(run.status, "failed")
        self.assertIn("not wired to chat", run.reply)

    def test_a_step_that_raises_fails_only_that_step(self):
        dispatch = Recorder(raises_on={"type_text": RuntimeError("no window")})
        run = run_steps(self.plan(), dispatch, arabic=True)

        self.assertEqual(run.status, "failed")
        self.assertIn("الخطوة 2", run.reply)


class SingleToolTurnTests(unittest.TestCase):
    """A turn with one tool keeps the behaviour it had before plans existed."""

    def turn(self):
        return {
            "reply": "بفتح وورد.",
            "tool": "open_app",
            "tool_argument": "وورد",
            "chat": "",
            "text": "",
            "steps": [],
        }

    def test_a_turn_without_steps_is_one_step(self):
        steps = steps_from_turn(self.turn())

        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0].index, 1)
        self.assertEqual(steps[0].tool, "open_app")
        self.assertEqual(steps[0].tool_argument, "وورد")

    def test_a_single_tool_turn_dispatches_exactly_once(self):
        dispatch = Recorder()
        run = run_steps(steps_from_turn(self.turn()), dispatch, arabic=True)

        self.assertEqual(len(dispatch.calls), 1)
        self.assertEqual(dispatch.calls[0]["tool"], "open_app")
        self.assertEqual(dispatch.calls[0]["tool_argument"], "وورد")
        self.assertEqual(run.status, "completed")

    def test_an_answer_turn_is_no_step_at_all(self):
        turn = dict(self.turn(), tool="none", tool_argument="")
        self.assertEqual(steps_from_turn(turn), [])

    def test_the_parsed_turn_is_unchanged_without_steps(self):
        provider = FakeProvider({"reply": "بفتحه.", "tool": "open_app", "tool_argument": "واتساب"})
        data = AssistantBrain(provider).respond("افتح واتساب")

        self.assertEqual(data["reply"], "بفتحه.")
        self.assertEqual(data["tool"], "open_app")
        self.assertEqual(data["tool_argument"], "واتساب")
        self.assertEqual(data["chat"], "")
        self.assertEqual(data["text"], "")
        self.assertEqual(data["steps"], [])

    def test_the_single_tool_fields_still_downgrade_when_empty(self):
        provider = FakeProvider({"reply": "أي برنامج؟", "tool": "open_app", "tool_argument": "  "})
        data = AssistantBrain(provider).respond("افتح حاجة")

        self.assertEqual(data["tool"], "none")
        self.assertEqual(data["steps"], [])


class ParsedPlanTests(unittest.TestCase):
    def test_a_turn_can_carry_a_plan(self):
        turn = AssistantTurn.model_validate(
            {
                "reply": "بفتح وورد وأكتب.",
                "tool": "none",
                "steps": [
                    {"tool": "open_app", "tool_argument": "وورد"},
                    {"tool": "type_text", "text": "تقرير الأسبوع"},
                ],
            }
        )
        steps = steps_from_turn(turn.model_dump())

        self.assertEqual([step.tool for step in steps], ["open_app", "type_text"])
        self.assertEqual([step.index for step in steps], [1, 2])

    def test_a_step_cannot_name_an_unregistered_tool(self):
        with self.assertRaises(ValidationError):
            AssistantTurn.model_validate({"reply": "ok", "steps": [{"tool": "format_disk"}]})

    def test_none_steps_are_dropped_and_the_rest_renumbered(self):
        turn = {
            "tool": "none",
            "steps": [
                {"tool": "open_app", "tool_argument": "word"},
                {"tool": "none"},
                {"tool": "type_text", "text": "hi"},
            ],
        }
        steps = steps_from_turn(turn)

        self.assertEqual([step.tool for step in steps], ["open_app", "type_text"])
        self.assertEqual([step.index for step in steps], [1, 2])

    def test_a_plan_is_capped(self):
        turn = {"tool": "none", "steps": [{"tool": "press_keys", "tool_argument": "enter"}] * 9}
        self.assertEqual(len(steps_from_turn(turn)), MAX_STEPS)

    def test_the_plan_wins_over_a_single_tool(self):
        turn = {
            "tool": "open_app",
            "tool_argument": "word",
            "steps": [{"tool": "open_app", "tool_argument": "word"}, {"tool": "type_text", "text": "hi"}],
        }
        self.assertEqual(len(steps_from_turn(turn)), 2)

    def test_clean_steps_drops_a_step_with_nothing_to_act_on(self):
        turn = AssistantTurn.model_validate(
            {
                "reply": "تمام.",
                "steps": [
                    {"tool": "open_app", "tool_argument": "  "},
                    {"tool": "type_text", "text": ""},
                    {"tool": "whatsapp_send_message", "chat": "سارة", "text": ""},
                    {"tool": "whatsapp_send_message", "chat": "سارة", "text": "أهلاً"},
                ],
            }
        )
        kept = clean_steps(turn.steps)

        self.assertEqual([step["tool"] for step in kept], ["whatsapp_send_message"])
        self.assertEqual(kept[0]["text"], "أهلاً")

    def test_the_model_payload_is_cleaned(self):
        provider = FakeProvider(
            {
                "reply": "بفتح وورد وأكتب.",
                "tool": "none",
                "steps": [
                    {"tool": "open_app", "tool_argument": "وورد"},
                    {"tool": "type_text", "text": "تقرير"},
                    {"tool": "type_text", "text": ""},
                ],
            }
        )
        data = AssistantBrain(provider).respond("افتح وورد واكتب تقرير")

        self.assertEqual([step["tool"] for step in data["steps"]], ["open_app", "type_text"])
        self.assertEqual(data["steps"][1]["text"], "تقرير")


class PendingPlanTests(unittest.TestCase):
    def paused(self):
        return PausedPlan(steps=[Step(index=2, tool="type_text", text="hi")], done=[], total=2)

    def test_a_paused_plan_is_remembered_and_taken_once(self):
        store = PendingPlans()
        store.remember("default", self.paused())

        self.assertIsNotNone(store.take("default"))
        self.assertIsNone(store.take("default"))

    def test_a_paused_plan_expires(self):
        store = PendingPlans(ttl_seconds=0)
        store.remember("default", self.paused())

        self.assertIsNone(store.take("default"))

    def test_one_conversation_does_not_see_another_plans(self):
        store = PendingPlans()
        store.remember("a", self.paused())

        self.assertIsNone(store.take("b"))
        self.assertIsNotNone(store.take("a"))


class PromptTests(unittest.TestCase):
    def test_the_prompt_says_it_can_answer_with_several_steps(self):
        prompt = AssistantBrain.system_prompt()

        self.assertIn('"steps"', prompt)
        self.assertIn("up to four", prompt)
        self.assertIn("in the order you give them", prompt)

    def test_the_prompt_says_auto_steps_run_without_asking(self):
        prompt = AssistantBrain.system_prompt()

        self.assertIn("without asking him", prompt)

    def test_the_prompt_says_typing_follows_the_opened_app(self):
        prompt = AssistantBrain.system_prompt()

        self.assertIn("goes back into that app", prompt)


if __name__ == "__main__":
    unittest.main()
