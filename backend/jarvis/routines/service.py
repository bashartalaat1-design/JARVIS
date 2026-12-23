"""Saved routines: one command he wants run at a time, or every so often.

"كل يوم 8 الصبح افتح واتساب وقولي مين بعت" is a small automation, and the machine
can do it without him. A routine saves that sentence, when it should run, and
nothing else: at run time the command goes through the same brain and the same
step dispatcher as a message typed into chat, so every step keeps its permission
tier, its preview/confirm pause and its audit row. A routine is not a second, more
powerful path into the machine; it is the same path, on a clock.

Three rules, all enforced here:

* a never-tier intent is refused when the routine is *saved*. Deleting, paying,
  installing or shutting the machine down never becomes a scheduled job. The
  pre-check is a keyword test on the sentence (documented below), and the real
  guarantee is that the steps themselves are checked again at run time.
* a step that asks before it runs still stops the run and waits for his yes: the
  allowlisted terminal command, or any step a future confirm tier covers. The run
  is recorded as ``awaiting_confirmation`` with the exact thing it would do, and
  ``confirm()`` resumes it once he says yes. A message the routine sends does not
  stop the run: sending is auto tier, and it goes through the same verified-chat
  gate as one typed in chat.
* the schedule comes from the model already structured (``{when: "08:00", days:
  [0-6] or "daily"}``). This module validates and normalises that; it does not try
  to understand a sentence, because a wrong guess here means a job at 3 AM.

Times are his local wall clock. ``days`` uses Python's weekday numbering,
0 = Monday .. 6 = Sunday, which is also what the model is asked for.
"""
from __future__ import annotations

import json
import re
import secrets
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

MAX_ROUTINES = 40
MAX_COMMAND_CHARS = 2000
MAX_TITLE_CHARS = 80
MAX_WHEN_CHARS = 60
DEFAULT_TICK_SECONDS = 20
MIN_EVERY_MINUTES = 5
MAX_EVERY_MINUTES = 24 * 60

ACTION_LIST = "routines.list"
ACTION_ADD = "routines.add"
ACTION_DELETE = "routines.delete"
ACTION_RUN = "routines.run"

ROUTINE_ACTIONS = (ACTION_LIST, ACTION_ADD, ACTION_DELETE, ACTION_RUN)

# Chat tool name -> the action it needs permission for.
TOOL_ACTIONS: dict[str, str] = {
    "routine_add": ACTION_ADD,
    "routine_list": ACTION_LIST,
    "routine_delete": ACTION_DELETE,
}

WEEKDAY_NAMES_AR = ("الاتنين", "التلات", "الأربع", "الخميس", "الجمعة", "السبت", "الحد")
WEEKDAY_NAMES_EN = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

# The words that mean a never-tier job. A routine that contains one is refused at
# save time with the reason, so he does not build a clock around something JARVIS
# will refuse to do. Kept tight on purpose: a false positive costs him a rephrase,
# a false negative would schedule a deletion.
_NEVER_WORDS_EN = (
    "delete", "remove file", "erase", "wipe", "format disk", "uninstall",
    "install", "pay", "purchase", "checkout", "transfer money", "shutdown",
    "shut down", "restart the pc", "reboot", "registry", "system settings",
    "change settings", "cmd /c", "powershell",
)
_NEVER_WORDS_AR = (
    "احذف", "امسح الملف", "امسحي", "حذف", "مسح الملفات", "امسح كل",
    "سطب", "نصب", "ثبت البرنامج", "الغاء تثبيت",
    "ادفع", "دفع", "اشتري", "اشتريت", "تحويل فلوس",
    "اقفل الجهاز", "اعمل ريستارت", "ريستارت", "اطفي الجهاز",
    "اعدادات النظام", "الريجستري", "فورمات",
)

_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_DAILY_WORDS = {"daily", "every day", "everyday", "day", "يومي", "كل يوم", "يوميا", "يومياً"}
# The words that say morning or evening. They are kept next to the clock when the
# schedule is split into tokens, because "٨:٣٠ م" is 20:30 and the "م" is the only
# thing that says so.
_MERIDIEM_WORDS = {"م", "ص", "pm", "am", "مساء", "الصبح", "صباح", "بالليل", "الضهر", "بعد"}


class RoutineError(ValueError):
    """A routine that cannot be saved as asked."""


# --------------------------------------------------------------------------- time


def _parse_days(raw: Any) -> list[int]:
    """``[0-6]``, ``"0,1,2"``, ``"daily"``, ``"weekdays"`` or ``None`` → day list."""
    if raw is None or raw == "" or (isinstance(raw, str) and raw.strip().casefold() in _DAILY_WORDS):
        return []
    if isinstance(raw, str):
        text = raw.translate(_ARABIC_DIGITS).strip().casefold()
        if text in _DAILY_WORDS or text in {"", "all", "any"}:
            return []
        if text in {"weekdays", "workdays", "ايام العمل"}:
            return [0, 1, 2, 3, 4]
        if text in {"weekend", "weekends", "الويكند", "الاجازة"}:
            return [5, 6]
        parts = [part for part in re.split(r"[,\s]+", text) if part]
        days: list[int] = []
        for part in parts:
            if not part.isdigit():
                raise RoutineError(f"Unknown day: {part[:20]}")
            number = int(part)
            if number < 0 or number > 6:
                raise RoutineError("Days must be numbers from 0 (Monday) to 6 (Sunday).")
            if number not in days:
                days.append(number)
        return sorted(days)
    if isinstance(raw, (list, tuple, set)):
        days = []
        for item in raw:
            try:
                number = int(item)
            except (TypeError, ValueError) as exc:
                raise RoutineError("Days must be numbers from 0 (Monday) to 6 (Sunday).") from exc
            if number < 0 or number > 6:
                raise RoutineError("Days must be numbers from 0 (Monday) to 6 (Sunday).")
            if number not in days:
                days.append(number)
        return sorted(days)
    raise RoutineError("Days must be a list of numbers, or \"daily\".")


def _parse_clock(raw: str) -> tuple[int, int]:
    """``"08:00"``, ``"8:00"``, ``"٨:٣٠"``, ``"8 pm"`` → (hour, minute)."""
    text = str(raw or "").translate(_ARABIC_DIGITS).strip().casefold()
    if not text:
        raise RoutineError("A time is needed, like 08:00.")
    afternoon = bool(re.search(r"\bpm\b|\bم\b|مساء|بالليل|بعد الضهر", text))
    morning = bool(re.search(r"\bam\b|صبح|الصبح|صباح", text))
    match = re.search(r"(\d{1,2})\s*[:.]\s*(\d{2})", text) or re.search(r"\b(\d{1,2})\b", text)
    if not match:
        raise RoutineError("A time is needed, like 08:00.")
    hour = int(match.group(1))
    minute = int(match.group(2)) if match.lastindex and match.lastindex >= 2 and match.group(2) else 0
    if afternoon and hour < 12:
        hour += 12
    if morning and hour == 12:
        hour = 0
    if hour > 23 or minute > 59:
        raise RoutineError("That is not a valid time of day.")
    return hour, minute


def parse_schedule(raw: str) -> dict[str, Any]:
    """Turn the model's schedule into ``{when, days, every_minutes}``.

    Accepted shapes, all documented for the model in the prompt:

    * ``{"when": "08:00", "days": "daily"}`` and the same as a JSON string;
    * ``{"when": "08:00", "days": [0, 2, 4]}``;
    * ``{"every_minutes": 30}`` for an interval routine;
    * ``"08:00 daily"``, ``"08:00 0,1,2"``, ``"daily 08:00"``;
    * ``"every 30 minutes"``, ``"كل ٣٠ دقيقة"``.
    """
    text = str(raw or "").strip()
    if not text:
        raise RoutineError("A time is needed, like 08:00 daily.")
    if len(text) > MAX_WHEN_CHARS:
        raise RoutineError("That schedule is too long to read.")

    if text.startswith("{"):
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise RoutineError("The schedule is not valid JSON.") from exc
        if not isinstance(payload, dict):
            raise RoutineError("The schedule must be an object with when and days.")
        if payload.get("every_minutes"):
            return _interval(int(payload["every_minutes"]))
        when = str(payload.get("when") or payload.get("time") or "").strip()
        if not when:
            raise RoutineError("A time is needed, like 08:00.")
        return _daily(when, _parse_days(payload.get("days")))

    normalised = text.translate(_ARABIC_DIGITS).casefold()
    interval = re.search(r"(?:every|each|كل)\s*(\d{1,4})\s*(?:minutes?|mins?|m|دقيقة|دقايق|دقيقه)", normalised)
    if interval:
        return _interval(int(interval.group(1)))
    short_interval = re.fullmatch(r"(\d{1,4})\s*m", normalised.strip())
    if short_interval:
        return _interval(int(short_interval.group(1)))

    tokens = [token for token in re.split(r"[\s,]+", normalised) if token]
    day_tokens = [token for token in tokens if token.isdigit() and int(token) <= 6 and ":" not in token]
    clock_tokens = [token for token in tokens if re.search(r"\d", token) and ":" in token]
    if clock_tokens:
        when = clock_tokens[0]
    else:
        # "8 daily" — the first bare number is the hour, the rest may be days.
        when = next((token for token in tokens if re.search(r"\d", token)), "")
        if day_tokens and when == day_tokens[0]:
            day_tokens = day_tokens[1:]
    if not when:
        raise RoutineError("A time is needed, like 08:00 daily.")
    meridiem = " ".join(token for token in tokens if token in _MERIDIEM_WORDS)
    days_raw = " ".join(token for token in tokens if token in _DAILY_WORDS) or ",".join(day_tokens)
    return _daily(f"{when} {meridiem}".strip(), _parse_days(days_raw))


def _daily(when: str, days: list[int]) -> dict[str, Any]:
    hour, minute = _parse_clock(when)
    return {"when": f"{hour:02d}:{minute:02d}", "days": days, "every_minutes": 0}


def _interval(minutes: int) -> dict[str, Any]:
    if minutes < MIN_EVERY_MINUTES or minutes > MAX_EVERY_MINUTES:
        raise RoutineError(
            f"An interval must be between {MIN_EVERY_MINUTES} minutes and {MAX_EVERY_MINUTES // 60} hours."
        )
    return {"when": "", "days": [], "every_minutes": int(minutes)}


def next_occurrence(now: datetime, when: str, days: list[int], every_minutes: int = 0) -> datetime:
    """When this routine should next run, after ``now``.

    An interval routine is simply ``now + the interval``. A clock routine is the
    next time the wall clock reads ``when`` on one of ``days`` (every day when the
    list is empty), strictly after ``now``.
    """
    if every_minutes:
        return now + timedelta(minutes=int(every_minutes))
    hour, minute = _parse_clock(when)
    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if not days:
        if candidate <= now:
            candidate += timedelta(days=1)
        return candidate
    for offset in range(0, 8):
        day = candidate + timedelta(days=offset)
        if day.weekday() in days and day > now:
            return day
    return candidate + timedelta(days=1)


def _never_reason(command: str) -> str:
    """'' when the command is allowed to become a routine, else the reason."""
    lowered = str(command or "").casefold()
    for word in _NEVER_WORDS_EN:
        if word in lowered:
            return word
    for word in _NEVER_WORDS_AR:
        if word in lowered:
            return word
    return ""


# --------------------------------------------------------------------------- store


@dataclass(frozen=True)
class Routine:
    id: str
    title: str
    command: str
    when: str
    days: list[int]
    every_minutes: int
    next_run: str
    created_at: str
    last_run: str = ""
    last_status: str = ""
    enabled: bool = True

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "command": self.command,
            "when": self.when,
            "days": list(self.days),
            "every_minutes": self.every_minutes,
            "next_run": self.next_run,
            "created_at": self.created_at,
            "last_run": self.last_run,
            "last_status": self.last_status,
            "enabled": self.enabled,
            "schedule": describe_schedule(self.when, self.days, self.every_minutes),
        }


def describe_schedule(when: str, days: list[int], every_minutes: int, *, arabic: bool = False) -> str:
    if every_minutes:
        return f"كل {every_minutes} دقيقة" if arabic else f"every {every_minutes} minutes"
    if not days:
        return f"كل يوم {when}" if arabic else f"every day at {when}"
    names = WEEKDAY_NAMES_AR if arabic else WEEKDAY_NAMES_EN
    joined = "، ".join(names[day] for day in days if 0 <= day <= 6) if arabic else ", ".join(
        names[day] for day in days if 0 <= day <= 6
    )
    return f"{when} يوم {joined}" if arabic else f"{when} on {joined}"


class RoutineStore:
    """The routines, in the same sqlite file as the audit log and the memory."""

    def __init__(self, database_path: Path):
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS routines (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    command TEXT NOT NULL,
                    when_local TEXT NOT NULL DEFAULT '',
                    days TEXT NOT NULL DEFAULT '',
                    every_minutes INTEGER NOT NULL DEFAULT 0,
                    next_run TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    last_run TEXT NOT NULL DEFAULT '',
                    last_status TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 1
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.database_path, check_same_thread=False, timeout=10)

    @staticmethod
    def _row_to_routine(row: tuple) -> Routine:
        (routine_id, title, command, when_local, days, every_minutes, next_run,
         created_at, last_run, last_status, enabled) = row
        return Routine(
            id=str(routine_id),
            title=str(title),
            command=str(command),
            when=str(when_local),
            days=[int(part) for part in str(days or "").split(",") if part.strip().isdigit()],
            every_minutes=int(every_minutes or 0),
            next_run=str(next_run),
            created_at=str(created_at),
            last_run=str(last_run or ""),
            last_status=str(last_status or ""),
            enabled=bool(enabled),
        )

    def list(self) -> list[Routine]:
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT id, title, command, when_local, days, every_minutes, next_run, created_at, "
                "last_run, last_status, enabled FROM routines ORDER BY next_run ASC"
            ).fetchall()
        return [self._row_to_routine(row) for row in rows]

    def get(self, routine_id: str) -> Routine | None:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT id, title, command, when_local, days, every_minutes, next_run, created_at, "
                "last_run, last_status, enabled FROM routines WHERE id = ?",
                (str(routine_id),),
            ).fetchone()
        return self._row_to_routine(row) if row else None

    def count(self) -> int:
        with self._lock, self._connect() as connection:
            row = connection.execute("SELECT COUNT(*) FROM routines").fetchone()
        return int(row[0] if row else 0)

    def add(
        self,
        *,
        command: str,
        when: str,
        days: list[int],
        every_minutes: int,
        title: str,
        next_run: datetime,
    ) -> Routine:
        routine = Routine(
            id=secrets.token_hex(6),
            title=title,
            command=command,
            when=when,
            days=list(days),
            every_minutes=int(every_minutes),
            next_run=next_run.isoformat(timespec="seconds"),
            created_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        )
        with self._lock, self._connect() as connection:
            connection.execute(
                "INSERT INTO routines (id, title, command, when_local, days, every_minutes, next_run, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    routine.id,
                    routine.title,
                    routine.command,
                    routine.when,
                    ",".join(str(day) for day in routine.days),
                    routine.every_minutes,
                    routine.next_run,
                    routine.created_at,
                ),
            )
        return routine

    def delete(self, routine_id: str) -> bool:
        with self._lock, self._connect() as connection:
            cursor = connection.execute("DELETE FROM routines WHERE id = ?", (str(routine_id),))
        return cursor.rowcount > 0

    def mark_run(self, routine_id: str, status: str, *, when: datetime | None = None) -> None:
        """Record a run, and move the routine to its next slot when it repeats."""
        stamp = (when or datetime.now().astimezone()).isoformat(timespec="seconds")
        routine = self.get(routine_id)
        if routine is None:
            return
        following = next_occurrence(
            datetime.now().astimezone(), routine.when, routine.days, routine.every_minutes
        )
        with self._lock, self._connect() as connection:
            connection.execute(
                "UPDATE routines SET last_run = ?, last_status = ?, next_run = ? WHERE id = ?",
                (stamp, str(status)[:40], following.isoformat(timespec="seconds"), str(routine_id)),
            )

    def due(self, now: datetime | None = None) -> list[Routine]:
        moment = now or datetime.now().astimezone()
        due: list[Routine] = []
        for routine in self.list():
            if not routine.enabled:
                continue
            try:
                when = datetime.fromisoformat(routine.next_run)
            except ValueError:
                continue
            if when.tzinfo is None:
                when = when.astimezone()
            if when <= moment:
                due.append(routine)
        return due


# --------------------------------------------------------------------------- runner


@dataclass
class RoutineRun:
    """What one routine did when its time came."""

    routine_id: str
    title: str
    status: str  # completed | awaiting_confirmation | failed | refused | nothing_to_run
    reply: str = ""
    steps: list[dict[str, Any]] | None = None

    def public(self) -> dict[str, Any]:
        return {
            "routine_id": self.routine_id,
            "title": self.title,
            "status": self.status,
            "reply": self.reply,
            "steps": list(self.steps or []),
        }


class RoutineService:
    """Save, list, delete and run routines. The only place the rules live."""

    def __init__(
        self,
        store: RoutineStore,
        *,
        dispatch: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        planner: Callable[[str], dict[str, Any]] | None = None,
        audit: Any = None,
        clock: Callable[[], datetime] | None = None,
    ):
        self.store = store
        self.dispatch = dispatch
        self.planner = planner
        self.audit = audit
        self.clock = clock or (lambda: datetime.now().astimezone())
        self.pending: dict[str, Any] = {}

    # -- saving -----------------------------------------------------------
    def add(self, command: str, schedule: str, *, title: str = "") -> dict[str, Any]:
        text = " ".join(str(command or "").split())
        if not text:
            return _refused(ACTION_ADD, "invalid_argument", "There is no command to save.")
        if len(text) > MAX_COMMAND_CHARS:
            return _refused(
                ACTION_ADD,
                "too_long",
                f"The command is longer than {MAX_COMMAND_CHARS} characters.",
                {"chars": len(text)},
            )
        blocked = _never_reason(text)
        if blocked:
            self._audit("routine_refused", {"reason": "never_tier", "word": blocked, "chars": len(text)})
            return _refused(
                ACTION_ADD,
                "never_tier",
                "This routine would delete, pay, install or change the system, so it cannot be scheduled.",
                {"word": blocked},
            )
        try:
            plan = parse_schedule(schedule)
        except RoutineError as exc:
            return _refused(ACTION_ADD, "invalid_schedule", str(exc)[:200])
        if self.store.count() >= MAX_ROUTINES:
            return _refused(
                ACTION_ADD,
                "too_many",
                f"There are already {MAX_ROUTINES} routines saved.",
                {"limit": MAX_ROUTINES},
            )
        label = (title or text)[:MAX_TITLE_CHARS]
        next_run = next_occurrence(self.clock(), plan["when"], plan["days"], plan["every_minutes"])
        routine = self.store.add(
            command=text,
            when=plan["when"],
            days=plan["days"],
            every_minutes=plan["every_minutes"],
            title=label,
            next_run=next_run,
        )
        self._audit(
            "routine_added",
            {
                "routine_id": routine.id,
                "title": routine.title[:MAX_TITLE_CHARS],
                "when": routine.when,
                "days": routine.days,
                "every_minutes": routine.every_minutes,
                "next_run": routine.next_run,
            },
        )
        return _ok(ACTION_ADD, {**routine.public(), "schedule_text": describe_schedule(routine.when, routine.days, routine.every_minutes)})

    def list(self) -> dict[str, Any]:
        routines = [routine.public() for routine in self.store.list()]
        for item in routines:
            item["schedule_text"] = describe_schedule(item["when"], item["days"], item["every_minutes"])
        self._audit("routines_listed", {"count": len(routines)})
        return _ok(ACTION_LIST, {"routines": routines, "count": len(routines)})

    def delete(self, reference: str) -> dict[str, Any]:
        wanted = str(reference or "").strip()
        if not wanted:
            return _refused(ACTION_DELETE, "invalid_argument", "Which routine should I delete?")
        routine = self._match(wanted)
        if routine is None:
            return _refused(
                ACTION_DELETE,
                "not_found",
                f'No routine matches "{wanted[:60]}".',
                {"reference": wanted[:60]},
            )
        self.store.delete(routine.id)
        self.pending.pop(routine.id, None)
        self._audit("routine_deleted", {"routine_id": routine.id, "title": routine.title[:MAX_TITLE_CHARS]})
        return _ok(ACTION_DELETE, routine.public())

    def _match(self, reference: str) -> Routine | None:
        """A routine by id, or the first whose title or command contains the words."""
        exact = self.store.get(reference)
        if exact is not None:
            return exact
        needle = reference.casefold()
        for routine in self.store.list():
            if needle in routine.title.casefold() or needle in routine.command.casefold():
                return routine
        return None

    # -- running ----------------------------------------------------------
    def run_due(self, now: datetime | None = None) -> list[RoutineRun]:
        """Run every routine whose time has come. Called by the scheduler thread."""
        return [self.run(routine) for routine in self.store.due(now or self.clock())]

    def run(self, routine: Routine) -> RoutineRun:
        """Run one routine through the same steps a chat message runs through."""
        if self.dispatch is None or self.planner is None:
            run = RoutineRun(routine.id, routine.title, "failed", "The runner is not connected.")
            self.store.mark_run(routine.id, "failed")
            return run
        blocked = _never_reason(routine.command)
        if blocked:
            self.store.mark_run(routine.id, "refused")
            self._audit("routine_run_refused", {"routine_id": routine.id, "reason": "never_tier"})
            return RoutineRun(routine.id, routine.title, "refused", "The routine asks for a never-tier action.")
        from jarvis.intelligence.assistant import is_arabic
        from jarvis.intelligence.steps import run_steps, steps_from_turn

        arabic = is_arabic(routine.command)
        try:
            turn = self.planner(routine.command)
        except Exception as exc:  # a model that is down is a failed run, not a crash
            self.store.mark_run(routine.id, "failed")
            self._audit("routine_run_failed", {"routine_id": routine.id, "reason": f"{type(exc).__name__}"})
            return RoutineRun(routine.id, routine.title, "failed", f"The model could not plan it ({type(exc).__name__}).")
        steps = steps_from_turn(turn)
        if not steps:
            self.store.mark_run(routine.id, "nothing_to_run")
            self._audit("routine_run_empty", {"routine_id": routine.id})
            return RoutineRun(routine.id, routine.title, "nothing_to_run", "The command did not map to any action.")
        run = run_steps(
            steps,
            self.dispatch,
            arabic=arabic,
            audit=(self.audit.record if self.audit is not None else None),
        )
        if run.paused is not None:
            self.pending[routine.id] = run.paused
        self.store.mark_run(routine.id, run.status)
        self._audit(
            "routine_run",
            {
                "routine_id": routine.id,
                "status": run.status,
                "steps": len(run.records),
                "executed": run.executed,
            },
        )
        return RoutineRun(routine.id, routine.title, run.status, run.reply, run.public())

    def confirm(self, routine_id: str) -> dict[str, Any]:
        """His yes to a routine run that stopped at a confirm-tier step."""
        from jarvis.intelligence.steps import run_steps

        paused = self.pending.pop(str(routine_id), None)
        if paused is None or self.dispatch is None:
            return _refused(
                "routines.confirm",
                "nothing_pending",
                "No routine run is waiting for a confirmation.",
            )
        run = run_steps(
            paused.steps,
            self.dispatch,
            arabic=False,
            audit=(self.audit.record if self.audit is not None else None),
            confirmed={paused.steps[0].index},
            done=paused.done,
            total=paused.total,
        )
        self.store.mark_run(str(routine_id), run.status)
        self._audit("routine_confirmed", {"routine_id": str(routine_id), "status": run.status})
        return _ok("routines.confirm", {"routine_id": str(routine_id), "status": run.status, "reply": run.reply})

    def run_tool(self, tool: str, argument: str = "", text: str = "") -> dict[str, Any]:
        """Run one chat tool by name: the schedule is the argument, the command the text."""
        action = TOOL_ACTIONS.get(str(tool or "").strip())
        if action is None:
            return _refused(str(tool or "routines"), "unknown_tool", "That routine tool does not exist.")
        if action == ACTION_LIST:
            return self.list()
        if action == ACTION_DELETE:
            return self.delete(argument or text)
        return self.add(text or argument, argument if text else "")

    def _audit(self, event: str, detail: dict[str, Any]) -> None:
        if self.audit is None:
            return
        try:
            self.audit.record(event, detail)
        except Exception:
            pass


# --------------------------------------------------------------------------- thread


class RoutineScheduler:
    """One thread that asks the store what is due, and runs it.

    A single uvicorn worker serves JARVIS, so one thread here is one runner: a
    second worker would need a lock in the database, and the app does not run one.
    The thread is a daemon and stops with the app.
    """

    def __init__(self, service: RoutineService, *, tick_seconds: int = DEFAULT_TICK_SECONDS, audit: Any = None):
        self.service = service
        self.tick_seconds = max(5, int(tick_seconds))
        self.audit = audit
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="jarvis-routines", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=2)
        self._thread = None

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.service.run_due()
            except Exception as exc:  # one bad routine must not stop the clock
                if self.audit is not None:
                    try:
                        self.audit.record("routine_tick_failed", {"error": f"{type(exc).__name__}: {exc}"[:200]})
                    except Exception:
                        pass
            self._stop.wait(self.tick_seconds)


# --------------------------------------------------------------------------- results


def _ok(action: str, detail: dict[str, Any]) -> dict[str, Any]:
    return {"status": "ok", "action": action, "reason": "", "message": "", "detail": detail}


def _refused(action: str, reason: str, message: str, detail: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "status": "refused",
        "action": action,
        "reason": reason,
        "message": message,
        "detail": detail or {},
    }


def describe_routine(result: dict[str, Any], *, arabic: bool = True) -> str:
    """The one sentence JARVIS says after saving, listing or deleting a routine."""
    action = str(result.get("action") or "")
    status = str(result.get("status") or "")
    reason = str(result.get("reason") or "")
    detail = dict(result.get("detail") or {})

    if status == "ok":
        if action == ACTION_ADD:
            schedule = describe_schedule(
                str(detail.get("when") or ""),
                list(detail.get("days") or []),
                int(detail.get("every_minutes") or 0),
                arabic=arabic,
            )
            title = str(detail.get("title") or "")
            return (
                f"حفظت الروتين: «{title}» {schedule}."
                if arabic
                else f'Saved the routine: "{title}" {schedule}.'
            )
        if action == ACTION_LIST:
            routines = list(detail.get("routines") or [])
            if not routines:
                return ("مفيش روتينات محفوظة." if arabic else "There are no saved routines.")
            parts = [
                f"«{item.get('title', '')}» {describe_schedule(str(item.get('when') or ''), list(item.get('days') or []), int(item.get('every_minutes') or 0), arabic=arabic)}"
                for item in routines[:5]
            ]
            joined = "، ".join(parts)
            if arabic:
                return f"عندك {len(routines)} روتين: {joined}."
            return f"You have {len(routines)} routines: {joined}."
        if action == ACTION_DELETE:
            return (
                f"مسحت الروتين «{detail.get('title', '')}»."
                if arabic
                else f'Deleted the routine "{detail.get("title", "")}".'
            )
        if action == "routines.confirm":
            return ("نفذت الروتين." if arabic else "Ran the routine.")
        return ("تم." if arabic else "Done.")

    if status == "refused":
        if reason == "never_tier":
            return (
                "الروتين ده فيه حذف أو دفع أو تثبيت أو تغيير في النظام، فمش هجدوله."
                if arabic
                else "That routine deletes, pays, installs or changes the system, so I will not schedule it."
            )
        if reason == "invalid_schedule":
            return (
                "مش فاهم الميعاد. قوله كده: 08:00 كل يوم، أو 08:00 أيام 0,2,4، أو كل 30 دقيقة."
                if arabic
                else "I could not read the time. Say it like 08:00 daily, 08:00 on 0,2,4, or every 30 minutes."
            )
        if reason == "invalid_argument":
            return (
                "محتاج أعرف أوامر إيه الروتين يشغلها."
                if arabic
                else "I need to know what the routine should run."
            )
        if reason == "too_long":
            return (
                "أمر الروتين طويل أوي."
                if arabic
                else "That routine command is too long."
            )
        if reason == "too_many":
            return (
                f"عندك {detail.get('limit', MAX_ROUTINES)} روتين بالفعل، امسح واحد قبل ما نضيف."
                if arabic
                else f"You already have {detail.get('limit', MAX_ROUTINES)} routines; delete one first."
            )
        if reason == "not_found":
            return (
                f"مفيش روتين بالاسم ده: «{detail.get('reference', '')}»."
                if arabic
                else f'No routine matches "{detail.get("reference", "")}".'
            )
        if reason == "nothing_pending":
            return (
                "مفيش تشغيل روتين مستني تأكيدك."
                if arabic
                else "No routine run is waiting for your confirmation."
            )
        return ("مش هعمل ده." if arabic else "I will not do that.")

    return ("مش عارف أقول إيه حصل." if arabic else "I cannot say what happened.")
