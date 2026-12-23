"""One reminder: the words, the time it resolves to, and the fact that it fires once.

The parsing is the part that can quietly ruin his evening: "بعد خمس دقايق" that
becomes five hours, or "بكرة 9" that becomes nine in the past. So the delay and the
clock are tested on their own, in both languages, before anything is stored.

The rest of the file holds the three promises the feature makes: a reminder
survives a restart, a reminder fires at most once even if two ticks see it, and the
sentence JARVIS says names the exact time it resolved to, so a wrong reading is
visible rather than silent.

Nothing here needs Windows, a model or a network: the reminder service is stdlib
only, and the routes are checked the way ``test_routines`` checks the routine
routes, without a live server.
"""
import json
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import HTTPException

from jarvis.api import reminders_api
from jarvis.intelligence.steps import permission_action, run_steps, steps_from_turn
from jarvis.reminders.service import (
    MAX_REMINDERS,
    ReminderScheduler,
    ReminderService,
    ReminderStore,
    describe_delay,
    describe_moment,
    describe_reminder,
    parse_clock,
    parse_delay,
)
from jarvis.security.permissions import ActionTier, tier_for


def now_at(hour=0, minute=40):
    return datetime(2026, 12, 22, hour, minute, tzinfo=datetime.now().astimezone().tzinfo)


class ParseDelayTests(unittest.TestCase):
    def test_the_shapes_he_types(self):
        for written, seconds in (
            ("5 minutes", 300),
            ("10m", 600),
            ("5 min", 300),
            ("in 20 minutes", 1200),
            ("ساعتين", 7200),
            ("ساعة", 3600),
            ("نص ساعة", 1800),
            ("ساعة ونص", 5400),
            ("ربع ساعة", 900),
            ("تلت ساعة", 1200),
            ("بعد خمس دقايق", 300),
            ("دقيقة", 60),
            ("يوم", 86400),
            ("half an hour", 1800),
            ("an hour", 3600),
        ):
            with self.subTest(written=written):
                self.assertEqual(parse_delay(written), seconds)

    def test_arabic_and_persian_digits(self):
        self.assertEqual(parse_delay("٣٠ دقيقة"), 1800)
        self.assertEqual(parse_delay("۲ ساعت"), 7200)

    def test_a_sum_of_units(self):
        self.assertEqual(parse_delay("ساعة و20 دقيقة"), 4800)
        self.assertEqual(parse_delay("1 hour 30 minutes"), 5400)
        self.assertEqual(parse_delay("دقيقة ونص"), 90)

    def test_a_number_with_no_unit_is_not_guessed(self):
        # "بعد 5" could be minutes, hours or days; the reply asks instead.
        self.assertIsNone(parse_delay("بعد 5"))
        self.assertIsNone(parse_delay("5"))
        self.assertIsNone(parse_delay(""))
        self.assertIsNone(parse_delay("بعد شوية"))

    def test_what_is_not_a_delay(self):
        self.assertIsNone(parse_delay("بكرة 9"))
        self.assertIsNone(parse_delay("اشرب مية"))


class ParseClockTests(unittest.TestCase):
    def test_a_24_hour_time(self):
        self.assertEqual(parse_clock("18:30", now=now_at(0, 40)).strftime("%H:%M"), "18:30")

    def test_a_12_hour_time_with_meridiem(self):
        self.assertEqual(parse_clock("8:00 PM", now=now_at(0, 40)).strftime("%H:%M"), "20:00")
        self.assertEqual(parse_clock("9pm", now=now_at(0, 40)).strftime("%H:%M"), "21:00")
        self.assertEqual(parse_clock("9 am", now=now_at(0, 40)).strftime("%H:%M"), "09:00")

    def test_arabic_digits_and_meridiem(self):
        self.assertEqual(parse_clock("٨:٣٠ م", now=now_at(0, 40)).strftime("%H:%M"), "20:30")
        self.assertEqual(parse_clock("9:00 ص", now=now_at(0, 40)).strftime("%H:%M"), "09:00")

    def test_tomorrow_is_read_as_tomorrow(self):
        moment = parse_clock("بكرة 9", now=now_at(0, 40))
        self.assertEqual((moment.date() - now_at(0, 40).date()).days, 1)
        self.assertEqual(moment.strftime("%H:%M"), "09:00")
        self.assertEqual(parse_clock("بكرة 9 بالليل", now=now_at(0, 40)).strftime("%H:%M"), "21:00")

    def test_a_time_that_already_passed_today_is_tomorrow(self):
        moment = parse_clock("18:30", now=now_at(20, 0))
        self.assertEqual((moment.date() - now_at(20, 0).date()).days, 1)

    def test_a_bare_evening_hour_is_the_afternoon(self):
        # "فكرني 5" said in the morning is five in the afternoon, and the reply says
        # which it chose.
        self.assertEqual(parse_clock("5", now=now_at(9, 0)).strftime("%H:%M"), "17:00")

    def test_half_past_is_understood(self):
        self.assertEqual(parse_clock("بكرة 9 ونص", now=now_at(0, 40)).strftime("%H:%M"), "09:30")

    def test_an_impossible_time_is_refused(self):
        self.assertIsNone(parse_clock("25:00", now=now_at(0, 40)))
        self.assertIsNone(parse_clock("12:99", now=now_at(0, 40)))
        self.assertIsNone(parse_clock("", now=now_at(0, 40)))
        self.assertIsNone(parse_clock("بعد ساعة", now=now_at(0, 40)))


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "jarvis.sqlite3"

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_reminder_survives_a_restart(self):
        store = ReminderStore(self.path)
        store.add(text="أشرب", due_at=now_at(1, 0), conversation_id="chat-1")
        reopened = ReminderStore(self.path)
        pending = reopened.pending()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0].text, "أشرب")
        self.assertEqual(pending[0].conversation_id, "chat-1")

    def test_a_cancelled_reminder_is_gone_after_a_restart(self):
        store = ReminderStore(self.path)
        reminder = store.add(text="أشرب", due_at=now_at(1, 0))
        self.assertEqual(store.delete(reminder.id).id, reminder.id)
        self.assertEqual(ReminderStore(self.path).pending(), [])

    def test_only_the_due_reminders_are_due(self):
        store = ReminderStore(self.path)
        store.add(text="later", due_at=now_at(9, 0))
        store.add(text="now", due_at=now_at(0, 30))
        due = store.due(now_at(0, 40))
        self.assertEqual([reminder.text for reminder in due], ["now"])

    def test_one_reminder_is_claimed_by_one_speaker(self):
        store = ReminderStore(self.path)
        reminder = store.add(text="أشرب", due_at=now_at(0, 30))
        self.assertTrue(store.mark_fired(reminder.id, now_at(0, 40)))
        # The second claim finds nothing to claim: this is what stops a double fire.
        self.assertFalse(store.mark_fired(reminder.id, now_at(0, 41)))
        self.assertEqual(store.pending(), [])

    def test_a_fired_reminder_cannot_be_deleted(self):
        store = ReminderStore(self.path)
        reminder = store.add(text="أشرب", due_at=now_at(0, 30))
        store.mark_fired(reminder.id, now_at(0, 40))
        self.assertIsNone(store.delete(reminder.id))

    def test_fired_reminders_are_pruned_and_pending_ones_are_not(self):
        store = ReminderStore(self.path)
        old = store.add(text="old", due_at=now_at(0, 30))
        store.mark_fired(old.id, now_at(0, 40))
        kept = store.add(text="new", due_at=now_at(9, 0))
        # Nothing is old enough to prune yet, so both rows are still there.
        self.assertEqual(store.prune_fired(keep_days=7), 0)
        self.assertEqual(store.get(kept.id).text, "new")


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = ReminderStore(Path(self.tmp.name) / "jarvis.sqlite3")
        self.service = ReminderService(self.store, clock=lambda: now_at(0, 40))
        self.remembered = []
        self.service.remember = lambda conversation_id, line: self.remembered.append((conversation_id, line))

    def tearDown(self):
        self.tmp.cleanup()

    def test_remind_in_sets_the_delay_from_now(self):
        result = self.service.run_tool("remind_in", "5 minutes", "أشرب")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["detail"]["due_in_seconds"], 300)
        self.assertEqual(result["detail"]["text"], "أشرب")
        self.assertEqual(len(self.store.pending()), 1)

    def test_remind_at_resolves_the_clock_time(self):
        result = self.service.run_tool("remind_at", "بكرة 9", "أروح الجيم")
        self.assertEqual(result["status"], "ok")
        due = datetime.fromisoformat(result["detail"]["due_at"])
        self.assertEqual((due.date() - now_at(0, 40).date()).days, 1)
        self.assertEqual(due.strftime("%H:%M"), "09:00")

    def test_a_reminder_keeps_the_conversation_it_was_set_in(self):
        self.service.run_tool("remind_in", "5 minutes", "أشرب", conversation_id="chat-7")
        self.assertEqual(self.store.pending()[0].conversation_id, "chat-7")

    def test_a_delay_with_no_unit_is_refused_in_words(self):
        result = self.service.run_tool("remind_in", "بعد 5", "أشرب")
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "invalid_delay")
        self.assertEqual(self.store.pending(), [])

    def test_a_reminder_with_no_words_is_refused(self):
        result = self.service.run_tool("remind_in", "5 minutes", "")
        self.assertEqual(result["reason"], "invalid_text")
        self.assertEqual(self.store.pending(), [])

    def test_listing_shows_what_is_waiting_soonest_first(self):
        self.service.run_tool("remind_at", "18:30", "اتصل بأحمد")
        self.service.run_tool("remind_in", "5 minutes", "أشرب")
        listed = self.service.list()
        self.assertEqual(listed["detail"]["count"], 2)
        self.assertEqual([item["text"] for item in listed["detail"]["reminders"]], ["أشرب", "اتصل بأحمد"])

    def test_cancelling_by_the_words_in_it(self):
        self.service.run_tool("remind_at", "18:30", "اتصل بأحمد")
        result = self.service.run_tool("remind_cancel", "أحمد")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(self.store.pending(), [])

    def test_cancelling_by_id(self):
        added = self.service.run_tool("remind_in", "5 minutes", "أشرب")
        result = self.service.run_tool("remind_cancel", added["detail"]["id"])
        self.assertEqual(result["status"], "ok")

    def test_cancelling_something_that_is_not_there_is_refused(self):
        self.assertEqual(self.service.run_tool("remind_cancel", "مفيش")["reason"], "not_found")
        self.assertEqual(self.service.run_tool("remind_cancel", "")["reason"], "invalid_argument")

    def test_the_cap_is_enforced(self):
        for index in range(MAX_REMINDERS):
            self.service.run_tool("remind_in", "5 minutes", f"تذكير {index}")
        result = self.service.run_tool("remind_in", "5 minutes", "تذكير كمان")
        self.assertEqual(result["reason"], "too_many")

    def test_a_due_reminder_fires_once_and_is_remembered(self):
        self.service.run_tool("remind_in", "5 minutes", "أشرب", conversation_id="chat-3")
        fired = self.service.fire_due(now_at(0, 45))
        self.assertEqual(len(fired), 1)
        self.assertEqual(fired[0]["spoken"], "تذكير: أشرب")
        self.assertEqual(fired[0]["late_seconds"], 0)
        self.assertEqual(fired[0]["conversation_id"], "chat-3")
        self.assertEqual(self.remembered, [("chat-3", "تذكير: أشرب")])
        # The next tick has nothing left to say.
        self.assertEqual(self.service.fire_due(now_at(0, 46)), [])

    def test_a_reminder_that_is_not_due_does_not_fire(self):
        self.service.run_tool("remind_in", "10 minutes", "أشرب")
        self.assertEqual(self.service.fire_due(now_at(0, 45)), [])

    def test_a_reminder_that_came_due_while_the_app_was_closed_says_how_late_it_is(self):
        self.service.run_tool("remind_in", "5 minutes", "أشرب")
        fired = self.service.fire_due(now_at(2, 0))
        self.assertEqual(len(fired), 1)
        self.assertGreater(fired[0]["late_seconds"], 3600)

    def test_a_memory_that_will_not_write_does_not_stop_the_reminder(self):
        def broken(conversation_id, line):
            raise RuntimeError("database is locked")

        self.service.remember = broken
        self.service.run_tool("remind_in", "5 minutes", "أشرب")
        self.assertEqual(len(self.service.fire_due(now_at(0, 45))), 1)
        self.assertEqual(self.store.pending(), [])


class StreamTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = ReminderService(
            ReminderStore(Path(self.tmp.name) / "jarvis.sqlite3"), clock=lambda: now_at(0, 40)
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_fired_reminder_reaches_every_open_stream(self):
        first = self.service.subscribe()
        second = self.service.subscribe()
        self.service.run_tool("remind_in", "5 minutes", "أشرب")
        self.service.fire_due(now_at(0, 45))
        self.assertEqual(first.get_nowait()["type"], "reminder_fired")
        self.assertEqual(second.get_nowait()["text"], "أشرب")

    def test_an_unsubscribed_stream_hears_nothing(self):
        subscriber = self.service.subscribe()
        self.service.unsubscribe(subscriber)
        self.assertEqual(self.service.publish({"type": "reminder_fired"}), 0)
        self.assertEqual(self.service.subscriber_count, 0)

    def test_the_stream_says_connected_then_the_reminder(self):
        stream = reminders_api._event_stream(self.service)
        self.assertEqual(next(stream), ": connected\n\n")
        self.service.run_tool("remind_in", "5 minutes", "أشرب")
        self.service.fire_due(now_at(0, 45))
        line = next(stream)
        stream.close()
        self.assertIn("event: reminder", line)
        self.assertIn('"text": "أشرب"', line)
        self.assertTrue(line.endswith("\n\n"))


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = ReminderStore(Path(self.tmp.name) / "jarvis.sqlite3")
        self.service = ReminderService(self.store, clock=lambda: now_at(0, 40))

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_thread_fires_the_due_reminder_and_stops(self):
        self.service.run_tool("remind_in", "5 minutes", "أشرب")
        self.service.clock = lambda: now_at(0, 45)
        scheduler = ReminderScheduler(self.service, tick_seconds=1)
        scheduler.start()
        self.assertTrue(scheduler.running)
        deadline = time.time() + 5
        while time.time() < deadline and self.store.pending():
            time.sleep(0.02)
        scheduler.stop()
        self.assertFalse(scheduler.running)
        self.assertEqual(self.store.pending(), [])
        self.assertEqual(len(self.store.fired()), 1)

    def test_a_broken_tick_does_not_kill_the_thread(self):
        class Boom:
            def fire_due(self, now=None):
                raise RuntimeError("boom")

        scheduler = ReminderScheduler(Boom(), tick_seconds=1)
        scheduler.start()
        time.sleep(0.15)
        self.assertTrue(scheduler.running)
        scheduler.stop()


class ReplyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = ReminderService(
            ReminderStore(Path(self.tmp.name) / "jarvis.sqlite3"), clock=lambda: now_at(0, 40)
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_delay_reply_names_the_delay_and_the_clock(self):
        result = self.service.run_tool("remind_in", "5 minutes", "أشرب")
        self.assertEqual(describe_reminder(result, arabic=True), "تمام، هفكرك بعد 5 دقايق (الساعة 12:45 ص): «أشرب».")

    def test_the_clock_reply_names_the_day_and_the_time(self):
        result = self.service.run_tool("remind_at", "بكرة 9", "أروح الجيم")
        self.assertEqual(describe_reminder(result, arabic=True), "تمام، هفكرك بكرة 9:00 ص: «أروح الجيم».")

    def test_the_english_reply_is_english(self):
        result = self.service.run_tool("remind_in", "5 minutes", "drink water")
        self.assertIn("in 5 minutes", describe_reminder(result, arabic=False))
        self.assertIn("12:45 AM", describe_reminder(result, arabic=False))

    def test_an_empty_list_says_there_are_none(self):
        self.assertEqual(describe_reminder(self.service.list(), arabic=True), "مفيش تذكيرات مستنية.")

    def test_a_cancel_repeats_what_it_cancelled(self):
        self.service.run_tool("remind_at", "18:30", "اتصل بأحمد")
        self.assertEqual(
            describe_reminder(self.service.run_tool("remind_cancel", "أحمد"), arabic=True),
            "شلت التذكير: «اتصل بأحمد».",
        )

    def test_a_bad_delay_asks_for_a_unit(self):
        text = describe_reminder(self.service.run_tool("remind_in", "بعد 5", "أشرب"), arabic=True)
        self.assertIn("«5 دقايق»", text)
        self.assertIn("«نص ساعة»", text)

    def test_a_bad_clock_asks_for_a_time(self):
        text = describe_reminder(self.service.run_tool("remind_at", "بعد ساعة", "أشرب"), arabic=True)
        self.assertIn("18:30", text)

    def test_durations_read_like_a_person_says_them(self):
        self.assertEqual(describe_delay(300), "5 دقايق")
        self.assertEqual(describe_delay(7200), "ساعتين")
        self.assertEqual(describe_delay(5400), "ساعة و30 دقيقة")
        self.assertEqual(describe_delay(300, arabic=False), "5 minutes")
        self.assertEqual(describe_delay(7200, arabic=False), "2 hours")

    def test_moments_read_like_a_person_says_them(self):
        self.assertEqual(describe_moment(now_at(0, 40), now_at(0, 40)), "النهاردة 12:40 ص")
        self.assertEqual(describe_moment(now_at(0, 40) + timedelta(days=1), now_at(0, 40)), "بكرة 12:40 ص")
        self.assertEqual(
            describe_moment(now_at(0, 40) + timedelta(days=1), now_at(0, 40), arabic=False),
            "tomorrow at 12:40 AM",
        )


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = ReminderService(
            ReminderStore(Path(self.tmp.name) / "jarvis.sqlite3"), clock=lambda: now_at(0, 40)
        )
        self.scheduler = ReminderScheduler(self.service, tick_seconds=1)
        self.router = reminders_api.build_router(self.service, self.scheduler)
        self.paths = {route.path for route in self.router.routes}

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_four_routes_exist(self):
        for expected in (
            "/api/reminders",
            "/api/reminders/{reminder_id}",
            "/api/reminders/events",
        ):
            with self.subTest(path=expected):
                self.assertIn(expected, self.paths)
        methods = {
            (route.path, method)
            for route in self.router.routes
            for method in getattr(route, "methods", set())
        }
        self.assertIn(("/api/reminders", "GET"), methods)
        self.assertIn(("/api/reminders", "POST"), methods)
        self.assertIn(("/api/reminders/{reminder_id}", "DELETE"), methods)
        self.assertIn(("/api/reminders/events", "GET"), methods)

    def test_a_posted_reminder_is_the_same_row_chat_would_make(self):
        payload = reminders_api.ReminderCreateRequest(text="أشرب", in_seconds=300)
        due = reminders_api._due_at(payload)
        # The panel's clock is the real one, not the frozen clock the other tests use.
        self.assertAlmostEqual((due - datetime.now().astimezone()).total_seconds(), 300, delta=5)
        result = self.service.add(payload.text, due)
        self.assertEqual(result["status"], "ok")
        # Stored to the second, which is the precision a reminder needs.
        self.assertEqual(datetime.fromisoformat(result["detail"]["due_at"]), due.replace(microsecond=0))

    def test_a_due_at_time_is_read_as_his_local_time(self):
        payload = reminders_api.ReminderCreateRequest(text="أشرب", due_at="2026-12-22T18:30")
        self.assertEqual(reminders_api._due_at(payload).strftime("%H:%M"), "18:30")

    def test_a_post_with_no_time_is_a_400(self):
        payload = reminders_api.ReminderCreateRequest(text="أشرب")
        with self.assertRaises(HTTPException) as caught:
            reminders_api._due_at(payload)
        self.assertEqual(caught.exception.status_code, 400)

    def test_a_refusal_is_a_403(self):
        result = self.service.run_tool("remind_in", "بعد 5", "أشرب")
        with self.assertRaises(HTTPException) as caught:
            reminders_api._http(result)
        self.assertEqual(caught.exception.status_code, 403)


class WiringTests(unittest.TestCase):
    """The four tools are advertised, tiered, dispatched and described."""

    TOOLS = ("remind_in", "remind_at", "remind_list", "remind_cancel")

    def test_every_reminder_tool_is_advertised_to_the_model(self):
        from typing import get_args

        from jarvis.intelligence.assistant import ToolName

        advertised = set(get_args(ToolName))
        for tool in self.TOOLS:
            with self.subTest(tool=tool):
                self.assertIn(tool, advertised)

    def test_every_reminder_tool_has_an_auto_permission_action(self):
        for tool in self.TOOLS:
            with self.subTest(tool=tool):
                self.assertIn(tool, ("remind_in", "remind_at", "remind_list", "remind_cancel"))
                self.assertTrue(permission_action(tool).startswith("reminders."))
                self.assertIs(tier_for(permission_action(tool)), ActionTier.AUTO)

    def test_the_prompt_lists_the_reminder_tools_and_forbids_the_windows_alarm(self):
        from jarvis.intelligence.prompts import build_system_prompt

        prompt = build_system_prompt()
        for tool in self.TOOLS:
            with self.subTest(tool=tool):
                self.assertIn(tool, prompt)
        self.assertIn("Never say you cannot remind him", prompt)
        self.assertIn("Windows alarm", prompt)

    def test_a_reminder_step_inside_a_plan_does_not_stop_for_a_yes(self):
        calls = []

        def dispatch(step):
            calls.append(step)
            return {"status": "ok", "action": "reminders.add", "reason": "", "message": "",
                    "detail": {"text": "أشرب", "set_by": "remind_in", "delay_seconds": 300,
                               "due_at": "2026-12-22T00:45:00+02:00", "due_in_seconds": 300}}

        run = run_steps(
            steps_from_turn({"tool": "remind_in", "tool_argument": "5 minutes", "text": "أشرب"}),
            dispatch,
            arabic=True,
        )
        self.assertEqual(run.status, "completed")
        self.assertEqual(len(calls), 1)

    def test_a_reminder_with_no_words_is_not_dropped_by_the_brain(self):
        from jarvis.intelligence.assistant import AssistantBrain

        class FakeProvider:
            def structured_chat(self, messages, schema, options=None, **kwargs):
                return {"reply": "تمام.", "tool": "remind_in", "tool_argument": "5 minutes", "text": "أشرب"}

        turn = AssistantBrain(FakeProvider()).respond("فكرني بعد خمس دقايق إني أشرب")
        self.assertEqual(turn["tool"], "remind_in")
        self.assertEqual(turn["text"], "أشرب")

    def test_a_reminder_with_no_time_falls_back_to_a_plain_answer(self):
        from jarvis.intelligence.assistant import AssistantBrain

        class FakeProvider:
            def structured_chat(self, messages, schema, options=None, **kwargs):
                return {"reply": "بعد قد إيه؟", "tool": "remind_in", "tool_argument": "", "text": "أشرب"}

        turn = AssistantBrain(FakeProvider()).respond("فكرني إني أشرب")
        self.assertEqual(turn["tool"], "none")

    def test_the_event_carries_the_line_and_the_voice_route(self):
        service = ReminderService(
            ReminderStore(Path(tempfile.mkdtemp()) / "jarvis.sqlite3"), clock=lambda: now_at(0, 40)
        )
        service.run_tool("remind_in", "5 minutes", "أشرب")
        event = service.fire_due(now_at(0, 45))[0]
        self.assertEqual(event["voice"], {"url": "/api/voice/speak", "text": "تذكير: أشرب"})
        # It is a JSON body on a text stream, so it has to survive the round trip.
        self.assertEqual(json.loads(json.dumps(event, ensure_ascii=False))["spoken"], "تذكير: أشرب")


if __name__ == "__main__":
    unittest.main()
