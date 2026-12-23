"""One reminder, said once, at the time he asked for it.

The routines clock repeats a command; this is the other half of the promise: a
single reminder that fires once and is done. "فكرني بعد خمس دقايق إني أشرب" is the
most ordinary thing anyone asks an assistant, and until now JARVIS had to say it
could not do it, because a routine is a job on a clock and a reminder is a note to
himself that stops existing once it is said.

Three rules hold here, the same way they hold in the routine clock:

* a reminder fires at most once. ``ReminderStore.mark_fired`` is a single
  ``UPDATE ... WHERE fired_at = ''``, so the tick that wins the row is the only one
  that speaks it: a second thread, or a restart between the read and the write,
  cannot say the same reminder twice.
* what he hears is written in this module, from the row, not by the model. The
  model chooses the tool and the words; the time, the wording and the count come
  from here.
* nothing in this module touches Windows, the network or the model. ``main.py``
  gives the service the conversation memory and the audit log, and the page hears
  a fired reminder on ``GET /api/reminders/events``.

Times are his local wall clock, which is what he says out loud ("بكرة 9"). They
are stored as an aware ISO timestamp, so a reminder set before a daylight-saving
change still fires when the wall clock says so.
"""
from __future__ import annotations

import queue
import re
import secrets
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

MAX_REMINDERS = 50
MAX_TEXT_CHARS = 300
MAX_ARGUMENT_CHARS = 120
DEFAULT_TICK_SECONDS = 1.0
MIN_TICK_SECONDS = 1.0
# How far ahead a reminder may be set. A year is enough for "فكرني بعد شهر", and a
# cap keeps a misread date ("٢٠٢٦") from becoming a reminder nobody will ever hear.
MAX_DELAY_SECONDS = 366 * 24 * 3600
# What one browser tab may fall behind before events are dropped instead of queued.
SUBSCRIBER_BACKLOG = 64

ACTION_ADD = "reminders.add"
ACTION_LIST = "reminders.list"
ACTION_DELETE = "reminders.delete"

REMINDER_ACTIONS = (ACTION_ADD, ACTION_LIST, ACTION_DELETE)

# Chat tool name -> the action it needs permission for.
TOOL_ACTIONS: dict[str, str] = {
    "remind_in": ACTION_ADD,
    "remind_at": ACTION_ADD,
    "remind_list": ACTION_LIST,
    "remind_cancel": ACTION_DELETE,
}

TOOL_NAMES: tuple[str, ...] = tuple(TOOL_ACTIONS)

VOICE_ROUTE = "/api/voice/speak"

_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
# Harakat, the tatweel, and the two forms of alef that people type differently.
_ARABIC_MARKS = re.compile(r"[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed\u0640]")
_ARABIC_FORMS = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"})

_SECONDS = {"second": 1, "minute": 60, "hour": 3600, "day": 86400, "week": 7 * 86400}

# The words a delay can be written with, in the normalised spelling that
# ``_normalise`` produces ("دقيقة" arrives as "دقيقه", "ساعة" as "ساعه").
_UNIT_WORDS: dict[str, tuple[str, ...]] = {
    "second": ("ثانيه", "ثواني", "ثوان", "sec", "secs", "second", "seconds", "s"),
    "minute": ("دقيقه", "دقايق", "دقائق", "دقايق", "دقيقتين", "min", "mins", "minute", "minutes", "m"),
    "hour": ("ساعه", "ساعات", "ساعتين", "ساعت", "hr", "hrs", "hour", "hours", "h"),
    "day": ("يوم", "ايام", "يومين", "days", "day", "d"),
    "week": ("اسبوع", "اسابيع", "week", "weeks", "w"),
}
# "ساعتين" and "دقيقتين" are the dual: two of the unit, without a number in front.
_DUAL_WORDS: dict[str, tuple[str, int]] = {
    "ساعتين": ("hour", 2),
    "دقيقتين": ("minute", 2),
    "ثانيتين": ("second", 2),
    "يومين": ("day", 2),
    "اسبوعين": ("week", 2),
}
# A number written as a word, and the fractions that mean "half of the unit after it".
_NUMBER_WORDS: dict[str, float] = {
    "نص": 0.5,
    "نصف": 0.5,
    "ربع": 0.25,
    "تلت": 1 / 3,
    "ثلث": 1 / 3,
    "واحد": 1,
    "واحده": 1,
    "اتنين": 2,
    "اثنين": 2,
    "تلاته": 3,
    "ثلاثه": 3,
    "اربعه": 4,
    "خمسه": 5,
    "خمس": 5,
    "سته": 6,
    "ست": 6,
    "سبعه": 7,
    "تمانيه": 8,
    "ثمانيه": 8,
    "تسعه": 9,
    "عشره": 10,
    "عشر": 10,
    "a": 1,
    "an": 1,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "half": 0.5,
    "quarter": 0.25,
    "couple": 2,
}
# The words that are noise in a delay: "بعد خمس دقايق", "in 5 minutes", "من دلوقتي".
_DELAY_NOISE = {
    "بعد", "من", "دلوقتي", "دلوقت", "الان", "الآن", "كمان", "في", "خلال", "بعدين",
    "in", "after", "from", "now", "at", "for", "about", "another", "more",
    "و", "and", "،", ",", ".", ":", "!", "؟", "?",
}
# The words that say which day. "بكرة" is the one that matters most.
_DAY_OFFSETS = {
    "بكره": 1,
    "بكرا": 1,
    "غدا": 1,
    "غد": 1,
    "بعد بكره": 2,
    "بعدبكره": 2,
    "tomorrow": 1,
    "today": 0,
    "النهارده": 0,
    "النهاردة": 0,
    "اليوم": 0,
}
_PM_WORDS = {"pm", "p.m", "مساء", "مساءا", "بالليل", "بالعشا", "العصر", "المغرب", "بعد الضهر", "م"}
_AM_WORDS = {"am", "a.m", "صباح", "صباحا", "الصبح", "الفجر", "ص"}
_HALF_WORDS = {"ونص", "و نص", "and a half", "ونصف"}

_ARABIC_UNIT_FORMS: dict[str, tuple[str, str, str, str]] = {
    "second": ("ثانية", "ثانيتين", "ثواني", "ثانية"),
    "minute": ("دقيقة", "دقيقتين", "دقايق", "دقيقة"),
    "hour": ("ساعة", "ساعتين", "ساعات", "ساعة"),
    "day": ("يوم", "يومين", "أيام", "يوم"),
    "week": ("أسبوع", "أسبوعين", "أسابيع", "أسبوع"),
}
_ENGLISH_UNIT_FORMS: dict[str, tuple[str, str]] = {
    "second": ("second", "seconds"),
    "minute": ("minute", "minutes"),
    "hour": ("hour", "hours"),
    "day": ("day", "days"),
    "week": ("week", "weeks"),
}
_WEEKDAYS_AR = ("الاتنين", "التلات", "الأربع", "الخميس", "الجمعة", "السبت", "الحد")
_WEEKDAYS_EN = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


class ReminderError(ValueError):
    """A reminder that cannot be set as asked."""


# --------------------------------------------------------------------------- words


def _normalise(text: str) -> str:
    """Lower case, ASCII digits, no harakat, one spelling per letter."""
    value = str(text or "").translate(_ARABIC_DIGITS)
    value = _ARABIC_MARKS.sub("", value)
    value = value.translate(_ARABIC_FORMS)
    return " ".join(value.casefold().split())


def _tokens(text: str) -> list[str]:
    return re.findall(r"\d+(?:[.,]\d+)?|[a-z]+|[\u0600-\u06ff]+|[^\sa-z0-9\u0600-\u06ff]", text)


def _number_of(token: str) -> float | None:
    if not token:
        return None
    if token[0].isdigit():
        try:
            return float(token.replace(",", "."))
        except ValueError:
            return None
    return _NUMBER_WORDS.get(token)


def _unit_of(token: str) -> str:
    for unit, words in _UNIT_WORDS.items():
        if token in words:
            return unit
    return ""


def parse_delay(raw: str) -> int | None:
    """``"5 minutes"``, ``"10m"``, ``"ساعتين"``, ``"نص ساعة"`` → seconds, or None.

    A delay is a number followed by a unit, and a sentence may carry more than one
    pair ("ساعة و20 دقيقة"). A fraction word applies to the unit after it ("نص ساعة"
    is half an hour) or, at the end of the sentence, to the unit before it
    ("ساعة ونص" is ninety minutes), which is how people say it out loud.

    Nothing is guessed: a number with no unit ("بعد 5") returns None, and the reply
    asks him for the unit instead of reminding him at 5 seconds.
    """
    text = _normalise(raw)
    if not text:
        return None
    seconds = 0.0
    pending: float | None = None
    last_unit = ""
    found = False
    for token in _tokens(text):
        # Arabic glues "and" onto the next word: "ساعة ونص" is one token for the
        # half, so a token that is not a number or a unit is read again without it.
        if token not in _NUMBER_WORDS and token not in _DUAL_WORDS and not _unit_of(token):
            if len(token) > 2 and token.startswith("و"):
                token = token[1:]
        number = _number_of(token)
        if number is not None:
            # "half an hour" is half an hour: the article after a fraction is not a
            # second number, so it does not overwrite the half.
            if token in {"a", "an"} and pending is not None:
                continue
            pending = number
            continue
        dual = _DUAL_WORDS.get(token)
        if dual is not None:
            unit, count = dual
            seconds += count * _SECONDS[unit]
            last_unit = unit
            found = True
            pending = None
            continue
        unit = _unit_of(token)
        if unit:
            count = pending if pending is not None else 1.0
            seconds += count * _SECONDS[unit]
            last_unit = unit
            found = True
            pending = None
            continue
        if token in _DELAY_NOISE:
            continue
    if not found:
        return None
    if pending is not None and last_unit and 0 < pending < 1:
        # "ساعة ونص": the fraction at the end belongs to the unit just named.
        seconds += pending * _SECONDS[last_unit]
    total = int(round(seconds))
    if total <= 0:
        return None
    return total


def _has_pm(text: str) -> bool:
    """True for "8 pm", "8pm", "٨ م" and "بالليل". "8pm" is written together, so
    a plain word split would miss it; the boundary keeps "damn" out."""
    if any(word in text.split() for word in _PM_WORDS):
        return True
    if re.search(r"(?<![a-z])p\.?m(?![a-z])", text):
        return True
    return any(phrase in text for phrase in ("بالليل", "بعد الضهر", "مساء", "العصر", "المغرب"))


def _has_am(text: str) -> bool:
    if any(word in text.split() for word in _AM_WORDS):
        return True
    if re.search(r"(?<![a-z])a\.?m(?![a-z])", text):
        return True
    return "الصبح" in text or "صباح" in text or "الفجر" in text


def parse_clock(raw: str, *, now: datetime | None = None) -> datetime | None:
    """``"18:30"``, ``"8:00 PM"``, ``"بكرة 9"`` → the local time it means.

    A time that has already passed today means tomorrow, which is the rule he
    expects: "فكرني 9" said at ten in the evening is nine tomorrow morning, not a
    reminder that fires in the past. A bare hour from 1 to 6 is read as the
    afternoon ("فكرني 5" is five o'clock), because nobody sets an alarm for five in
    the morning by saying "5"; every reply names the exact time it resolved to, so
    a wrong reading is visible rather than silent.
    """
    moment = now or datetime.now().astimezone()
    text = _normalise(raw)
    if not text:
        return None

    offset = 0
    for phrase, days in _DAY_OFFSETS.items():
        if phrase in text:
            offset = days
            break

    clock = re.search(r"(\d{1,2})\s*[:٫،.]\s*(\d{1,2})", text)
    if clock:
        hour = int(clock.group(1))
        minute = int(clock.group(2))
        explicit_minutes = True
    else:
        bare = re.search(r"(\d{1,2})", text)
        if bare is None:
            return None
        hour = int(bare.group(1))
        minute = 0
        explicit_minutes = False

    if _has_pm(text):
        if hour < 12:
            hour += 12
    elif _has_am(text):
        if hour == 12:
            hour = 0
    elif not explicit_minutes and 1 <= hour <= 6:
        # "فكرني 5" — five in the afternoon, not five in the morning.
        hour += 12

    if not explicit_minutes and any(phrase in text for phrase in _HALF_WORDS):
        minute = 30

    if hour > 23 or minute > 59:
        return None

    candidate = moment.replace(hour=hour, minute=minute, second=0, microsecond=0) + timedelta(days=offset)
    if candidate <= moment:
        candidate += timedelta(days=1)
    return candidate


# --------------------------------------------------------------------------- store


def _stamp(moment: datetime) -> str:
    return moment.astimezone().isoformat(timespec="seconds")


def _parse_stamp(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed


@dataclass(frozen=True)
class Reminder:
    """One row: what to say, when, and whether it has been said."""

    id: str
    text: str
    due_at: str
    created_at: str
    fired_at: str
    conversation_id: str

    @property
    def due(self) -> datetime | None:
        return _parse_stamp(self.due_at)

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.text,
            "due_at": self.due_at,
            "created_at": self.created_at,
            "fired_at": self.fired_at,
            "conversation_id": self.conversation_id,
            "fired": bool(self.fired_at),
        }


class ReminderStore:
    """The reminders, in the same sqlite file as the audit log and the memory."""

    def __init__(self, database_path: Path):
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS reminders (
                    id TEXT PRIMARY KEY,
                    text TEXT NOT NULL,
                    due_at TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    fired_at TEXT NOT NULL DEFAULT '',
                    conversation_id TEXT NOT NULL DEFAULT 'default'
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders(fired_at, due_at)"
            )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.database_path, check_same_thread=False, timeout=10)

    @staticmethod
    def _row_to_reminder(row: tuple) -> Reminder:
        reminder_id, text, due_at, created_at, fired_at, conversation_id = row
        return Reminder(
            id=str(reminder_id),
            text=str(text),
            due_at=str(due_at),
            created_at=str(created_at),
            fired_at=str(fired_at or ""),
            conversation_id=str(conversation_id or "default"),
        )

    _COLUMNS = "id, text, due_at, created_at, fired_at, conversation_id"

    def add(self, *, text: str, due_at: datetime, conversation_id: str = "default") -> Reminder:
        reminder = Reminder(
            id=secrets.token_hex(6),
            text=text,
            due_at=_stamp(due_at),
            created_at=_stamp(datetime.now().astimezone()),
            fired_at="",
            conversation_id=conversation_id,
        )
        with self._lock, self._connect() as connection:
            connection.execute(
                "INSERT INTO reminders (id, text, due_at, created_at, fired_at, conversation_id) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    reminder.id,
                    reminder.text,
                    reminder.due_at,
                    reminder.created_at,
                    reminder.fired_at,
                    reminder.conversation_id,
                ),
            )
        return reminder

    def get(self, reminder_id: str) -> Reminder | None:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                f"SELECT {self._COLUMNS} FROM reminders WHERE id = ?",
                (str(reminder_id),),
            ).fetchone()
        return self._row_to_reminder(row) if row else None

    def pending(self) -> list[Reminder]:
        """Every reminder that has not fired yet, soonest first."""
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                f"SELECT {self._COLUMNS} FROM reminders WHERE fired_at = '' ORDER BY due_at ASC"
            ).fetchall()
        reminders = [self._row_to_reminder(row) for row in rows]
        return sorted(reminders, key=lambda item: item.due or datetime.max.astimezone())

    def fired(self, limit: int = 10) -> list[Reminder]:
        """The last few reminders that already fired, newest first."""
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                f"SELECT {self._COLUMNS} FROM reminders WHERE fired_at != '' "
                "ORDER BY fired_at DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        return [self._row_to_reminder(row) for row in rows]

    def count_pending(self) -> int:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT COUNT(*) FROM reminders WHERE fired_at = ''"
            ).fetchone()
        return int(row[0] if row else 0)

    def due(self, now: datetime | None = None) -> list[Reminder]:
        """The reminders whose time has come, soonest first."""
        moment = now or datetime.now().astimezone()
        due: list[Reminder] = []
        for reminder in self.pending():
            when = reminder.due
            if when is not None and when <= moment:
                due.append(reminder)
        return due

    def mark_fired(self, reminder_id: str, when: datetime | None = None) -> bool:
        """Claim one reminder for one speaker. True for exactly one caller.

        The ``fired_at = ''`` in the WHERE clause is the whole guarantee: the row
        moves to fired in one statement, so a second tick, a second thread or a
        restart a moment later finds nothing to claim and says nothing.
        """
        stamp = _stamp(when or datetime.now().astimezone())
        with self._lock, self._connect() as connection:
            cursor = connection.execute(
                "UPDATE reminders SET fired_at = ? WHERE id = ? AND fired_at = ''",
                (stamp, str(reminder_id)),
            )
        return cursor.rowcount == 1

    def delete(self, reminder_id: str) -> Reminder | None:
        """Remove one reminder that has not fired, and return it."""
        reminder = self.get(reminder_id)
        if reminder is None or reminder.fired_at:
            return None
        with self._lock, self._connect() as connection:
            connection.execute("DELETE FROM reminders WHERE id = ?", (str(reminder_id),))
        return reminder

    def prune_fired(self, keep_days: int = 7) -> int:
        """Forget old fired reminders, so the table does not grow forever."""
        cutoff = datetime.now().astimezone() - timedelta(days=max(1, int(keep_days)))
        with self._lock, self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM reminders WHERE fired_at != '' AND fired_at < ?",
                (_stamp(cutoff),),
            )
        return cursor.rowcount


# --------------------------------------------------------------------------- service


class ReminderService:
    """Set, list, cancel and fire reminders. The only place the rules live."""

    def __init__(
        self,
        store: ReminderStore,
        *,
        audit: Any = None,
        clock: Callable[[], datetime] | None = None,
    ):
        self.store = store
        self.audit = audit
        self.clock = clock or (lambda: datetime.now().astimezone())
        # ``main.py`` points this at the conversation memory, so a fired reminder is
        # part of the chat history the page loads, not a floating notification.
        self.remember: Callable[[str, str], None] | None = None
        self._subscribers: set[queue.Queue] = set()
        self._subscribers_lock = threading.Lock()

    # -- setting ----------------------------------------------------------
    def add(self, text: str, due_at: datetime, *, conversation_id: str = "default") -> dict[str, Any]:
        """Save one reminder, with the words and the moment it fires."""
        words = " ".join(str(text or "").split())
        if not words:
            return _refused(ACTION_ADD, "invalid_text", "There is nothing to remind him about.")
        if len(words) > MAX_TEXT_CHARS:
            return _refused(
                ACTION_ADD,
                "too_long",
                f"The reminder is longer than {MAX_TEXT_CHARS} characters.",
                {"chars": len(words)},
            )
        if self.store.count_pending() >= MAX_REMINDERS:
            return _refused(
                ACTION_ADD,
                "too_many",
                f"There are already {MAX_REMINDERS} reminders waiting.",
                {"limit": MAX_REMINDERS},
            )
        now = self.clock()
        if due_at <= now - timedelta(seconds=1):
            # A time in the past would fire on the next tick; say so instead of
            # pretending it was set for later.
            due_at = now
        if due_at - now > timedelta(seconds=MAX_DELAY_SECONDS):
            return _refused(
                ACTION_ADD,
                "too_far",
                "That is more than a year away.",
                {"limit_seconds": MAX_DELAY_SECONDS},
            )
        reminder = self.store.add(text=words, due_at=due_at, conversation_id=conversation_id or "default")
        self._audit(
            "reminder_added",
            {
                "reminder_id": reminder.id,
                "chars": len(words),
                "due_at": reminder.due_at,
                "in_seconds": max(0, int((due_at - now).total_seconds())),
                "conversation_id": reminder.conversation_id,
            },
        )
        return _ok(ACTION_ADD, self._detail(reminder, now))

    def remind_in(self, argument: str, text: str, conversation_id: str = "default") -> dict[str, Any]:
        """``remind_in``: the delay is the argument, the words are the text."""
        delay = parse_delay(argument)
        if delay is None:
            return _refused(
                ACTION_ADD,
                "invalid_delay",
                "I could not read how long from now.",
                {"argument": str(argument or "")[:MAX_ARGUMENT_CHARS]},
            )
        if delay > MAX_DELAY_SECONDS:
            return _refused(ACTION_ADD, "too_far", "That is more than a year away.")
        result = self.add(text, self.clock() + timedelta(seconds=delay), conversation_id=conversation_id)
        if result.get("status") == "ok":
            # The reply says "in 5 minutes" for a delay and "tomorrow at 9" for a
            # clock time, so the result carries which one he asked for.
            result["detail"]["set_by"] = "remind_in"
            result["detail"]["delay_seconds"] = delay
        return result

    def remind_at(self, argument: str, text: str, conversation_id: str = "default") -> dict[str, Any]:
        """``remind_at``: the clock time is the argument, the words are the text."""
        moment = parse_clock(argument, now=self.clock())
        if moment is None:
            return _refused(
                ACTION_ADD,
                "invalid_time",
                "I could not read the time of day.",
                {"argument": str(argument or "")[:MAX_ARGUMENT_CHARS]},
            )
        result = self.add(text, moment, conversation_id=conversation_id)
        if result.get("status") == "ok":
            result["detail"]["set_by"] = "remind_at"
        return result

    def list(self, *, include_fired: bool = False) -> dict[str, Any]:
        now = self.clock()
        reminders = [self._detail(reminder, now) for reminder in self.store.pending()]
        payload: dict[str, Any] = {
            "reminders": reminders,
            "count": len(reminders),
            "now": _stamp(now),
        }
        if include_fired:
            payload["fired"] = [
                {**reminder.public(), "fired_at": reminder.fired_at}
                for reminder in self.store.fired(5)
            ]
        self._audit("reminders_listed", {"count": len(reminders)})
        return _ok(ACTION_LIST, payload)

    def cancel(self, reference: str) -> dict[str, Any]:
        """Remove the reminder he named, by id or by the words in it."""
        wanted = " ".join(str(reference or "").split())
        if not wanted:
            return _refused(ACTION_DELETE, "invalid_argument", "Which reminder should I cancel?")
        reminder = self._match(wanted)
        if reminder is None:
            return _refused(
                ACTION_DELETE,
                "not_found",
                f'No reminder matches "{wanted[:60]}".',
                {"reference": wanted[:60], "count": self.store.count_pending()},
            )
        removed = self.store.delete(reminder.id)
        if removed is None:
            return _refused(ACTION_DELETE, "not_found", "That reminder already fired.", {"reference": wanted[:60]})
        self._audit("reminder_cancelled", {"reminder_id": removed.id, "chars": len(removed.text)})
        return _ok(ACTION_DELETE, self._detail(removed, self.clock()))

    def _match(self, reference: str) -> Reminder | None:
        """A reminder by id, or the soonest one whose words contain what he said."""
        exact = self.store.get(reference)
        if exact is not None and not exact.fired_at:
            return exact
        needle = _normalise(reference)
        if not needle:
            return None
        for reminder in self.store.pending():
            if needle in _normalise(reminder.text):
                return reminder
        return None

    # -- firing -----------------------------------------------------------
    def fire_due(self, now: datetime | None = None) -> list[dict[str, Any]]:
        """Speak every reminder whose time has come, once. Called by the thread."""
        moment = now or self.clock()
        fired: list[dict[str, Any]] = []
        for reminder in self.store.due(moment):
            if not self.store.mark_fired(reminder.id, moment):
                # Another tick claimed it between the read and the write.
                continue
            event = self._event(reminder, moment)
            fired.append(event)
            self._deliver(event)
        if fired:
            self.store.prune_fired()
        return fired

    def _event(self, reminder: Reminder, moment: datetime) -> dict[str, Any]:
        due = reminder.due or moment
        spoken = f"تذكير: {reminder.text}"
        return {
            "type": "reminder_fired",
            "id": reminder.id,
            "text": reminder.text,
            "spoken": spoken,
            "due_at": reminder.due_at,
            "fired_at": _stamp(moment),
            "late_seconds": max(0, int((moment - due).total_seconds())),
            "conversation_id": reminder.conversation_id,
            # The page speaks this through the voice route it already uses; JARVIS
            # has no audio player of its own, and does not need one.
            "voice": {"url": VOICE_ROUTE, "text": spoken},
        }

    def _deliver(self, event: dict[str, Any]) -> None:
        """Put the reminder in the conversation, the audit log and the stream."""
        conversation_id = str(event.get("conversation_id") or "default")
        spoken = str(event.get("spoken") or "")
        if self.remember is not None:
            try:
                self.remember(conversation_id, spoken)
            except Exception as exc:  # a memory that will not write must not stop the reminder
                self._audit("reminder_memory_failed", {"reminder_id": event.get("id"), "error": type(exc).__name__})
        self._audit(
            "reminder_fired",
            {
                "reminder_id": event.get("id"),
                "chars": len(str(event.get("text") or "")),
                "due_at": event.get("due_at"),
                "late_seconds": event.get("late_seconds"),
                "conversation_id": conversation_id,
            },
        )
        self.publish(event)

    def publish(self, event: dict[str, Any]) -> int:
        """Hand one event to every open stream. Returns how many took it."""
        with self._subscribers_lock:
            subscribers = list(self._subscribers)
        taken = 0
        for subscriber in subscribers:
            try:
                subscriber.put_nowait(dict(event))
                taken += 1
            except queue.Full:
                # A tab that stopped reading loses the event rather than blocking
                # the thread that speaks reminders; it still sees it in the chat.
                continue
        return taken

    def subscribe(self) -> queue.Queue:
        """One queue per open stream, filled by ``publish``."""
        subscriber: queue.Queue = queue.Queue(maxsize=SUBSCRIBER_BACKLOG)
        with self._subscribers_lock:
            self._subscribers.add(subscriber)
        return subscriber

    def unsubscribe(self, subscriber: queue.Queue) -> None:
        with self._subscribers_lock:
            self._subscribers.discard(subscriber)

    @property
    def subscriber_count(self) -> int:
        with self._subscribers_lock:
            return len(self._subscribers)

    # -- the chat tools ---------------------------------------------------
    def run_tool(
        self,
        tool: str,
        argument: str = "",
        text: str = "",
        *,
        conversation_id: str = "default",
    ) -> dict[str, Any]:
        """Run one chat tool by name: the time in the argument, the words in the text."""
        name = str(tool or "").strip()
        if name not in TOOL_ACTIONS:
            return _refused(name or "reminders", "unknown_tool", "That reminder tool does not exist.")
        if name == "remind_list":
            return self.list()
        if name == "remind_cancel":
            return self.cancel(argument or text)
        if name == "remind_in":
            return self.remind_in(argument, text, conversation_id)
        return self.remind_at(argument, text, conversation_id)

    # -- helpers ----------------------------------------------------------
    def _detail(self, reminder: Reminder, now: datetime) -> dict[str, Any]:
        due = reminder.due
        detail = reminder.public()
        detail["due_in_seconds"] = max(0, int((due - now).total_seconds())) if due else 0
        detail["when_text"] = describe_moment(due, now, arabic=True) if due else ""
        detail["when_text_en"] = describe_moment(due, now, arabic=False) if due else ""
        return detail

    def _audit(self, event: str, detail: dict[str, Any]) -> None:
        if self.audit is None:
            return
        try:
            self.audit.record(event, detail)
        except Exception:
            pass


# --------------------------------------------------------------------------- thread


class ReminderScheduler:
    """One thread that asks the store what is due, and says it.

    A single uvicorn worker serves JARVIS, so one thread here is one speaker. It
    ticks every second by default: "بعد خمس دقايق" should land on the minute he
    asked for, not up to twenty seconds late like the routine clock, which runs a
    command and can afford a coarser tick. The thread is a daemon, and it stops
    with the app.
    """

    def __init__(
        self,
        service: ReminderService,
        *,
        tick_seconds: float = DEFAULT_TICK_SECONDS,
        audit: Any = None,
    ):
        self.service = service
        self.tick_seconds = max(MIN_TICK_SECONDS, float(tick_seconds))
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
        self._thread = threading.Thread(target=self._loop, name="jarvis-reminders", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=2)
        self._thread = None

    def _loop(self) -> None:
        # The first pass runs immediately: a reminder that came due while the app
        # was closed is still owed to him when it starts again.
        while not self._stop.is_set():
            try:
                self.service.fire_due()
            except Exception as exc:  # one bad reminder must not stop the clock
                if self.audit is not None:
                    try:
                        self.audit.record("reminder_tick_failed", {"error": f"{type(exc).__name__}: {exc}"[:200]})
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


# --------------------------------------------------------------------------- words out


def describe_delay(seconds: int, *, arabic: bool = True) -> str:
    """``300`` → ``"5 دقايق"`` / ``"5 minutes"``."""
    total = max(0, int(seconds))
    parts: list[tuple[str, int]] = []
    for unit, size in (("day", 86400), ("hour", 3600), ("minute", 60), ("second", 1)):
        if total >= size:
            parts.append((unit, total // size))
            total %= size
    if not parts:
        parts = [("second", 0)]
    rendered: list[str] = []
    for unit, count in parts:
        if arabic:
            one, two, few, many = _ARABIC_UNIT_FORMS[unit]
            if count == 1:
                rendered.append(one)
            elif count == 2:
                rendered.append(two)
            elif 3 <= count <= 10:
                rendered.append(f"{count} {few}")
            else:
                rendered.append(f"{count} {many}")
        else:
            one, many = _ENGLISH_UNIT_FORMS[unit]
            rendered.append(f"{count} {one if count == 1 else many}")
    return (" و" if arabic else " ").join(rendered)


def _clock_text(moment: datetime, *, arabic: bool) -> str:
    hour = moment.hour % 12 or 12
    if arabic:
        return f"{hour}:{moment.minute:02d} {'ص' if moment.hour < 12 else 'م'}"
    return f"{hour}:{moment.minute:02d} {'AM' if moment.hour < 12 else 'PM'}"


def describe_moment(moment: datetime, now: datetime, *, arabic: bool = True) -> str:
    """``"بكرة 9:00 ص"`` / ``"tomorrow at 9:00 AM"``, with today left unspoken."""
    days = (moment.date() - now.date()).days
    clock = _clock_text(moment, arabic=arabic)
    if days == 0:
        return clock if not arabic else f"النهاردة {clock}"
    if days == 1:
        return f"بكرة {clock}" if arabic else f"tomorrow at {clock}"
    if days == 2:
        return f"بعد بكرة {clock}" if arabic else f"the day after tomorrow at {clock}"
    names = _WEEKDAYS_AR if arabic else _WEEKDAYS_EN
    name = names[moment.weekday()]
    return f"يوم {name} {clock}" if arabic else f"on {name} at {clock}"


def describe_reminder(result: dict[str, Any], *, arabic: bool = True) -> str:
    """The one sentence JARVIS says after setting, listing or cancelling a reminder."""
    action = str(result.get("action") or "")
    status = str(result.get("status") or "")
    reason = str(result.get("reason") or "")
    detail = dict(result.get("detail") or {})

    if status == "ok":
        if action == ACTION_ADD:
            text = str(detail.get("text") or "")
            due = _parse_stamp(str(detail.get("due_at") or ""))
            clock = _clock_text(due, arabic=arabic) if due else ""
            if detail.get("set_by") == "remind_in":
                delay = describe_delay(int(detail.get("delay_seconds") or detail.get("due_in_seconds") or 0), arabic=arabic)
                if arabic:
                    return f"تمام، هفكرك بعد {delay} (الساعة {clock}): «{text}»."
                return f'Okay, I will remind you in {delay} (at {clock}): "{text}".'
            when = str(detail.get("when_text") or "") if arabic else str(detail.get("when_text_en") or "")
            if arabic:
                return f"تمام، هفكرك {when}: «{text}»."
            return f'Okay, I will remind you {when}: "{text}".'
        if action == ACTION_LIST:
            reminders = list(detail.get("reminders") or [])
            if not reminders:
                return "مفيش تذكيرات مستنية." if arabic else "There are no reminders waiting."
            lines = ["عندك تذكيرات:" if arabic else "You have reminders:"]
            for index, item in enumerate(reminders[:6], start=1):
                when = str(item.get("when_text") or "") if arabic else str(item.get("when_text_en") or "")
                lines.append(f"{index}) {when}: «{item.get('text', '')}»")
            if len(reminders) > 6:
                extra = len(reminders) - 6
                lines.append(f"و{extra} كمان." if arabic else f"and {extra} more.")
            return "\n".join(lines)
        if action == ACTION_DELETE:
            return (
                f"شلت التذكير: «{detail.get('text', '')}»."
                if arabic
                else f'Cancelled the reminder: "{detail.get("text", "")}".'
            )
        return ("تم." if arabic else "Done.")

    if status == "refused":
        if reason == "invalid_delay":
            return (
                "محتاج أعرف بعد قد إيه أفكرك. قول مثلاً «5 دقايق» أو «نص ساعة» أو «ساعتين»."
                if arabic
                else "I need to know how far ahead. Say 5 minutes, 10m, or two hours."
            )
        if reason == "invalid_time":
            return (
                "محتاج أعرف الساعة كام. قول مثلاً «18:30» أو «8:00 PM» أو «بكرة 9»."
                if arabic
                else "I need the time of day. Say 18:30, 8:00 PM, or tomorrow 9."
            )
        if reason == "invalid_text":
            return ("أفكرك بإيه بالظبط؟" if arabic else "What should I remind you about?")
        if reason == "too_long":
            return ("التذكير طويل أوي." if arabic else "That reminder is too long.")
        if reason == "too_many":
            return (
                f"عندك {detail.get('limit', MAX_REMINDERS)} تذكير مستني بالفعل، شيل واحد الأول."
                if arabic
                else f"You already have {detail.get('limit', MAX_REMINDERS)} reminders waiting; cancel one first."
            )
        if reason == "too_far":
            return ("مش هجدول تذكير أبعد من سنة." if arabic else "I will not set a reminder more than a year ahead.")
        if reason == "not_found":
            count = int(detail.get("count") or 0)
            if arabic:
                return (
                    f"مفيش تذكير بالوصف ده. عندك {count} تذكير مستني."
                    if count
                    else "مفيش تذكير بالوصف ده."
                )
            return (
                f'No reminder matches that. You have {count} waiting.'
                if count
                else "No reminder matches that."
            )
        if reason == "invalid_argument":
            return ("ألغي أنهي تذكير؟" if arabic else "Which reminder should I cancel?")
        return ("مش هعمل ده." if arabic else "I will not do that.")

    return ("مش عارف أقول إيه حصل." if arabic else "I cannot say what happened.")
