import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import HTTPException

from jarvis.api import routines_api
from jarvis.routines.service import (
    MAX_ROUTINES,
    RoutineError,
    RoutineScheduler,
    RoutineService,
    RoutineStore,
    describe_routine,
    next_occurrence,
    parse_schedule,
)


def now_at(hour=7, minute=0):
    return datetime(2026, 12, 22, hour, minute, tzinfo=datetime.now().astimezone().tzinfo)


class ParseScheduleTests(unittest.TestCase):
    def test_a_daily_time(self):
        self.assertEqual(parse_schedule("08:00 daily"), {"when": "08:00", "days": [], "every_minutes": 0})

    def test_a_time_with_days(self):
        self.assertEqual(parse_schedule("08:00 0,2,4")["days"], [0, 2, 4])

    def test_the_json_shape_the_model_is_asked_for(self):
        self.assertEqual(
            parse_schedule('{"when": "08:00", "days": "daily"}'),
            {"when": "08:00", "days": [], "every_minutes": 0},
        )
        self.assertEqual(parse_schedule('{"when": "18:30", "days": [5, 6]}')["days"], [5, 6])

    def test_an_interval_routine(self):
        self.assertEqual(parse_schedule("every 30 minutes"), {"when": "", "days": [], "every_minutes": 30})
        self.assertEqual(parse_schedule("كل ٣٠ دقيقة")["every_minutes"], 30)
        self.assertEqual(parse_schedule('{"every_minutes": 45}')["every_minutes"], 45)

    def test_a_bare_hour_becomes_a_time(self):
        self.assertEqual(parse_schedule("8 daily")["when"], "08:00")

    def test_arabic_digits_and_pm_are_read(self):
        self.assertEqual(parse_schedule("٨:٣٠ م daily")["when"], "20:30")

    def test_an_impossible_time_is_refused(self):
        with self.assertRaises(RoutineError):
            parse_schedule("25:99 daily")
        with self.assertRaises(RoutineError):
            parse_schedule("daily")
        with self.assertRaises(RoutineError):
            parse_schedule("")

    def test_a_bad_day_is_refused(self):
        with self.assertRaises(RoutineError):
            parse_schedule('{"when": "08:00", "days": [9]}')

    def test_an_interval_that_is_too_short_is_refused(self):
        with self.assertRaises(RoutineError):
            parse_schedule("every 1 minute")


class NextOccurrenceTests(unittest.TestCase):
    def test_a_daily_time_later_today_runs_today(self):
        moment = next_occurrence(now_at(7, 0), "08:00", [])
        self.assertEqual((moment.hour, moment.minute), (8, 0))
        self.assertEqual(moment.date(), now_at(7, 0).date())

    def test_a_daily_time_already_passed_runs_tomorrow(self):
        moment = next_occurrence(now_at(9, 0), "08:00", [])
        self.assertEqual(moment.date(), (now_at(9, 0) + timedelta(days=1)).date())

    def test_a_chosen_weekday_is_respected(self):
        # 2026-12-22 is a Tuesday (weekday 1); the next Friday is weekday 4.
        moment = next_occurrence(now_at(9, 0), "08:00", [4])
        self.assertEqual(moment.weekday(), 4)

    def test_an_interval_counts_from_now(self):
        moment = next_occurrence(now_at(9, 0), "", [], every_minutes=30)
        self.assertEqual(moment, now_at(9, 30))


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "jarvis.sqlite3"

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_routine_survives_a_restart(self):
        store = RoutineStore(self.path)
        store.add(command="افتح واتساب", when="08:00", days=[], every_minutes=0,
                  title="افتح واتساب", next_run=now_at(8, 0))
        reopened = RoutineStore(self.path)
        routines = reopened.list()
        self.assertEqual(len(routines), 1)
        self.assertEqual(routines[0].command, "افتح واتساب")
        self.assertEqual(routines[0].when, "08:00")

    def test_a_deleted_routine_is_gone_after_a_restart(self):
        store = RoutineStore(self.path)
        routine = store.add(command="x", when="08:00", days=[], every_minutes=0, title="x", next_run=now_at(8, 0))
        self.assertTrue(store.delete(routine.id))
        self.assertEqual(RoutineStore(self.path).list(), [])

    def test_only_due_routines_are_due(self):
        store = RoutineStore(self.path)
        store.add(command="later", when="08:00", days=[], every_minutes=0, title="later", next_run=now_at(9, 0))
        store.add(command="now", when="08:00", days=[], every_minutes=0, title="now", next_run=now_at(6, 0))
        due = store.due(now_at(7, 0))
        self.assertEqual([routine.title for routine in due], ["now"])

    def test_a_run_moves_the_routine_to_its_next_slot(self):
        store = RoutineStore(self.path)
        routine = store.add(command="x", when="08:00", days=[], every_minutes=0, title="x", next_run=now_at(6, 0))
        store.mark_run(routine.id, "completed")
        updated = store.get(routine.id)
        self.assertEqual(updated.last_status, "completed")
        self.assertTrue(updated.last_run)
        self.assertGreater(datetime.fromisoformat(updated.next_run), datetime.now().astimezone() - timedelta(seconds=5))


class FakeDispatcher:
    """The step dispatcher, without a machine."""

    def __init__(self, result=None):
        self.calls = []
        self.result = result or {"status": "ok", "action": "input.click", "detail": {}}

    def __call__(self, step):
        self.calls.append(dict(step))
        return dict(self.result)


def planner_for(*steps):
    def _planner(command):
        return {"tool": "none", "reply": "", "steps": [dict(step) for step in steps]}
    return _planner


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = RoutineStore(Path(self.tmp.name) / "jarvis.sqlite3")
        self.dispatcher = FakeDispatcher()
        self.service = RoutineService(
            self.store,
            dispatch=self.dispatcher,
            planner=planner_for({"tool": "type_text", "text": "أهلاً"}),
            clock=lambda: now_at(7, 0),
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_routine_is_saved_with_its_next_run(self):
        result = self.service.add("افتح واتساب", "08:00 daily")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["detail"]["when"], "08:00")
        self.assertEqual(len(self.store.list()), 1)

    def test_a_never_tier_command_is_refused_when_it_is_saved(self):
        result = self.service.add("احذف الملفات القديمة", "08:00 daily")
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "never_tier")
        self.assertEqual(self.store.list(), [])

    def test_an_english_delete_is_refused_too(self):
        self.assertEqual(self.service.add("delete the old files", "08:00 daily")["reason"], "never_tier")
        self.assertEqual(self.service.add("install the update", "08:00 daily")["reason"], "never_tier")

    def test_a_bad_schedule_is_refused(self):
        self.assertEqual(self.service.add("افتح واتساب", "whenever")["status"], "refused")

    def test_the_cap_is_enforced(self):
        for index in range(MAX_ROUTINES):
            self.service.add(f"افتح برنامج {index}", "08:00 daily")
        result = self.service.add("افتح برنامج كمان", "08:00 daily")
        self.assertEqual(result["reason"], "too_many")

    def test_a_due_routine_runs_through_the_dispatcher(self):
        self.service.add("اكتب أهلاً", "08:00 daily")
        runs = self.service.run_due(now_at(8, 1))
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].status, "completed")
        self.assertEqual([call["tool"] for call in self.dispatcher.calls], ["type_text"])

    def test_a_routine_that_is_not_due_does_not_run(self):
        self.service.add("اكتب أهلاً", "08:00 daily")
        self.assertEqual(self.service.run_due(now_at(7, 30)), [])
        self.assertEqual(self.dispatcher.calls, [])

    def test_a_step_that_asks_for_confirmation_pauses_the_run_and_waits(self):
        """The one step that still asks is the allowlisted command, not a message.

        A routine's steps keep their own tiers, and ``terminal_action`` is the tool
        whose dispatcher shows the exact command line and waits for his yes.
        """
        self.service.planner = planner_for({"tool": "terminal_action", "tool_argument": "python_version"})
        self.service.dispatch = FakeDispatcher(
            {
                "status": "confirmation_required",
                "action": "terminal.diagnostic",
                "detail": {"command_preview": "python --version"},
            }
        )
        self.service.add("قولي نسخة بايثون", "08:00 daily")
        runs = self.service.run_due(now_at(8, 1))
        self.assertEqual(runs[0].status, "awaiting_confirmation")
        self.assertEqual(self.dispatcher.calls, [])
        self.assertIn(runs[0].routine_id, self.service.pending)

    def test_his_yes_resumes_the_paused_run(self):
        self.service.planner = planner_for({"tool": "terminal_action", "tool_argument": "python_version"})
        self.service.dispatch = FakeDispatcher(
            {"status": "confirmation_required", "action": "terminal.diagnostic", "detail": {}}
        )
        self.service.add("قولي نسخة بايثون", "08:00 daily")
        routine_id = self.service.run_due(now_at(8, 1))[0].routine_id
        self.service.dispatch = FakeDispatcher({"status": "ok", "action": "terminal.diagnostic", "detail": {}})
        result = self.service.confirm(routine_id)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(self.service.dispatch.calls), 1)
        self.assertNotIn(routine_id, self.service.pending)

    def test_a_message_inside_a_routine_goes_out_without_stopping(self):
        """A routine that sends is not a second, quieter path to a confirmation."""
        self.service.planner = planner_for({"tool": "whatsapp_send_message", "chat": "أحمد", "text": "أهلاً"})
        self.service.dispatch = FakeDispatcher(
            {"status": "sent", "action": "whatsapp.send_message", "detail": {"chat": "أحمد"}}
        )
        self.service.add("ابعت لأحمد أهلاً", "08:00 daily")

        runs = self.service.run_due(now_at(8, 1))

        self.assertEqual(runs[0].status, "completed")
        self.assertEqual([call["tool"] for call in self.service.dispatch.calls], ["whatsapp_send_message"])
        self.assertIn("بعتت لـ أحمد", runs[0].reply)
        self.assertNotIn(runs[0].routine_id, self.service.pending)

    def test_confirming_nothing_pending_is_refused(self):
        self.assertEqual(self.service.confirm("nope")["reason"], "nothing_pending")

    def test_a_command_that_plans_nothing_does_not_claim_a_run(self):
        self.service.planner = planner_for()
        self.service.add("افتح واتساب", "08:00 daily")
        self.assertEqual(self.service.run_due(now_at(8, 1))[0].status, "nothing_to_run")

    def test_a_model_that_is_down_is_a_failed_run_not_a_crash(self):
        def broken(command):
            raise RuntimeError("no model")
        self.service.planner = broken
        self.service.add("افتح واتساب", "08:00 daily")
        self.assertEqual(self.service.run_due(now_at(8, 1))[0].status, "failed")

    def test_deleting_by_title_works(self):
        self.service.add("افتح واتساب", "08:00 daily")
        result = self.service.delete("واتساب")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(self.store.list(), [])

    def test_deleting_something_that_is_not_there_is_refused(self):
        self.assertEqual(self.service.delete("مفيش")["reason"], "not_found")

    def test_the_chat_tools_map_to_the_three_actions(self):
        self.assertEqual(self.service.run_tool("routine_list")["action"], "routines.list")
        self.assertEqual(self.service.run_tool("routine_add", "08:00 daily", "افتح واتساب")["action"], "routines.add")
        added = self.service.run_tool("routine_add", "08:00 daily", "افتح تليجرام")
        self.assertEqual(added["status"], "ok")


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = RoutineStore(Path(self.tmp.name) / "jarvis.sqlite3")
        self.dispatcher = FakeDispatcher()
        self.service = RoutineService(
            self.store,
            dispatch=self.dispatcher,
            planner=planner_for({"tool": "type_text", "text": "أهلاً"}),
            # Saved at 07:00, so the next run is 08:00 today; the test then moves
            # the clock to 08:01, which is what the thread sees.
            clock=lambda: now_at(7, 0),
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_thread_runs_the_due_routines_and_stops(self):
        self.service.add("اكتب أهلاً", "08:00 daily")
        self.service.clock = lambda: now_at(8, 1)
        scheduler = RoutineScheduler(self.service, tick_seconds=5)
        scheduler.start()
        self.assertTrue(scheduler.running)
        deadline = time.time() + 3
        while time.time() < deadline and not self.dispatcher.calls:
            time.sleep(0.02)
        scheduler.stop()
        self.assertFalse(scheduler.running)
        self.assertEqual(len(self.dispatcher.calls), 1)

    def test_a_broken_tick_does_not_kill_the_thread(self):
        class Boom:
            def run_due(self, now=None):
                raise RuntimeError("boom")

        scheduler = RoutineScheduler(Boom(), tick_seconds=5)
        scheduler.start()
        time.sleep(0.1)
        self.assertTrue(scheduler.running)
        scheduler.stop()


class ReplyTests(unittest.TestCase):
    def test_the_arabic_reply_says_when_it_runs(self):
        result = {"status": "ok", "action": "routines.add",
                  "detail": {"title": "افتح واتساب", "when": "08:00", "days": [], "every_minutes": 0}}
        self.assertEqual(describe_routine(result, arabic=True), "حفظت الروتين: «افتح واتساب» كل يوم 08:00.")

    def test_a_never_tier_refusal_explains_itself(self):
        result = {"status": "refused", "action": "routines.add", "reason": "never_tier", "detail": {}}
        self.assertIn("حذف", describe_routine(result, arabic=True))

    def test_an_empty_list_says_there_are_none(self):
        result = {"status": "ok", "action": "routines.list", "detail": {"routines": [], "count": 0}}
        self.assertEqual(describe_routine(result, arabic=True), "مفيش روتينات محفوظة.")


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = RoutineStore(Path(self.tmp.name) / "jarvis.sqlite3")
        self.service = RoutineService(
            self.store,
            dispatch=FakeDispatcher(),
            planner=planner_for({"tool": "type_text", "text": "أهلاً"}),
            clock=lambda: now_at(7, 0),
        )
        self.scheduler = RoutineScheduler(self.service, tick_seconds=5)
        self.router = routines_api.build_router(self.service, self.scheduler)
        self.routes = {(route.path, tuple(sorted(route.methods))) for route in self.router.routes}

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_routes_exist(self):
        paths = {path for path, _ in self.routes}
        for expected in ("/api/routines", "/api/routines/{routine_id}", "/api/routines/{routine_id}/confirm",
                         "/api/routines/{routine_id}/run"):
            self.assertIn(expected, paths)

    def test_add_list_and_delete(self):
        self.service.add("افتح واتساب", "08:00 daily")
        listed = self.service.list()
        self.assertEqual(listed["detail"]["count"], 1)
        self.assertTrue(listed["detail"]["routines"][0]["schedule_text"])
        deleted = self.service.delete(listed["detail"]["routines"][0]["id"])
        self.assertEqual(deleted["status"], "ok")

    def test_a_refusal_is_a_403(self):
        service = self.service
        original = routines_api._http
        result = service.add("احذف الملفات", "08:00 daily")
        with self.assertRaises(HTTPException) as caught:
            routines_api._http(result)
        self.assertEqual(caught.exception.status_code, 403)
        self.assertIs(routines_api._http, original)

    def test_run_now_returns_the_run(self):
        routine = self.service.add("اكتب أهلاً", "08:00 daily")["detail"]
        run = self.service.run(self.store.get(routine["id"]))
        self.assertEqual(run.status, "completed")


if __name__ == "__main__":
    unittest.main()
