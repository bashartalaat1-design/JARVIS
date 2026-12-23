"""A deterministic router in front of the model for the commands he repeats.

The model is good at a conversation and unreliable at a one-line command. Asked
for "افتح يوتيوب" it picks ``web_search``, drops the app name, or answers "تمام"
without opening anything. The commands that fill a day are short and regular, so
they are recognised here, in code, before the model is asked anything.

What this module is not: a second brain. It answers with the exact shape
``AssistantBrain.respond`` returns - one tool with its arguments, or one
two-step plan (open an app, then type into it) - so the caller hands it to the
same dispatcher, the same permission tiers, the same preview/confirm tokens and
the same audit rows as a model turn. It also refuses to guess: a message that is
not clearly one of these commands is left alone, and the model answers it
exactly as it does today. That refusal is the important half. A router that
fires on a sentence turns "اكتب إيه الفرق بين الحرارة والضغط" into a typing
request, and "افتح موضوع عن الطاقة الشمسية" into an attempt to launch an app
called "موضوع".

Matching is tolerant the way ``jarvis.desktop.intents`` is: diacritics and
tatweel dropped, أ/إ/آ folded to ا, ى to ي, ة to ه, English lowercased, question
marks and commas read as spaces. Every match keeps a map back to the original
characters, so the app name, the words to type and the search topic keep their
real spelling.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

# A long message is a conversation, not a command. The cap keeps the router away
# from the paragraphs he pastes in and lets the model read them.
MAX_MESSAGE_CHARS = 600
# A name to click on or an app to open is short. Anything longer is a sentence.
MAX_NAME_CHARS = 60
# The words to type, or the topic to search for.
MAX_TEXT_CHARS = 600
# The same 120 the tool schema allows for "tool_argument".
MAX_ARGUMENT_CHARS = 120

# Two steps at most: open an app, then type into it. A plan longer than that is
# a request the model should plan, not a command this table should guess at.
MAX_ROUTED_STEPS = 2

_DIACRITICS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
# Folded per character, so a match still maps back to one original position.
_NORMALISE = str.maketrans({
    "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا",
    "ى": "ي", "ئ": "ي", "ؤ": "و", "ة": "ه",
    **{character: " " for character in "؟?!؛;:«»\"'`()[]{}…،"},
})


class _Text:
    """The message, normalised for matching, with a map back to the original."""

    __slots__ = ("original", "flat", "_index")

    def __init__(self, original: str):
        chars: list[str] = []
        index: list[int] = []
        for position, character in enumerate(original):
            if _DIACRITICS.match(character):
                continue
            for piece in character.translate(_NORMALISE).lower():
                chars.append(piece)
                index.append(position)
        self.original = original
        self.flat = "".join(chars)
        self._index = index

    def slice(self, start: int, end: int) -> str:
        """The original characters behind one normalised span."""
        if start < 0 or end <= start or not self._index:
            return ""
        last = min(end, len(self._index)) - 1
        return self.original[self._index[start]: self._index[last] + 1].strip()

    def group(self, match: re.Match[str], name: str) -> str:
        start, end = match.span(name)
        return self.slice(start, end) if start >= 0 else ""


# --------------------------------------------------------------------------- result


@dataclass(frozen=True)
class RoutedCommand:
    """One command the code placed: a tool call, or a two-step plan.

    ``turn()`` is deliberately the same dictionary ``AssistantBrain.respond``
    returns, so nothing downstream can tell the two apart: the same chat branch,
    the same ``run_steps`` loop, the same tiers and the same audit rows.
    """

    pattern: str
    tool: str = "none"
    tool_argument: str = ""
    chat: str = ""
    text: str = ""
    steps: tuple[Mapping[str, str], ...] = ()
    reply: str = ""

    @property
    def tools(self) -> list[str]:
        """Every tool this command will run, in order."""
        if self.steps:
            return [str(step.get("tool") or "") for step in self.steps]
        return [self.tool] if self.tool not in {"", "none"} else []

    def turn(self) -> dict[str, Any]:
        """The routed turn, in the shape the model's turn has."""
        if self.steps:
            return {
                "reply": self.reply or "تمام.",
                "tool": "none",
                "tool_argument": "",
                "chat": "",
                "text": "",
                "steps": [dict(step) for step in self.steps[:MAX_ROUTED_STEPS]],
            }
        return {
            "reply": self.reply or "تمام.",
            "tool": self.tool,
            "tool_argument": self.tool_argument[:MAX_ARGUMENT_CHARS],
            "chat": self.chat[:MAX_ARGUMENT_CHARS],
            "text": self.text[:2000],
            "steps": [],
        }


# --------------------------------------------------------------------------- words

# Courtesy words in front of a command. They carry no meaning of their own, so
# they are removed before matching; everything after them still has to match.
_POLITE = re.compile(
    r"^\s*(?:ممكن|لو\s+سمحت|لو\s+تكرمت|ياريت|من\s+فضلك|please|can\s+you|could\s+you|would\s+you)\s+"
)
# Articles and fillers inside an argument ("ده", "بس", "كده") that he says around
# the name he means.
_FILLERS = re.compile(r"^(?:لي|لى|ليا|ده|دي|دلوقتي|بس|كده|the|a|an)\s+")

_OPEN_VERB = r"(?:افتح|افتحلي|افتح\s+لي|افتحلى|تفتحلي|تفتح|شغل|شغلي|تشغل|فتح|open|launch|start)"
_TYPE_VERB = r"(?:اكتب|اكتبلي|اكتب\s+لي|اكتبلى|تكتبلي|type|write)"
_CLICK_VERB = r"(?:دوس|دوسي|دوسلي|تدوس|اضغط|اضغطي|اضغطلي|كليك|click|press)"

# Words that make an "open X" something other than an app: a page, a topic, a
# chat, a file. They are refused here so the model reads the sentence instead of
# Windows being asked to launch an app called "موضوع".
_NOT_AN_APP = {
    "موضوع", "بحث", "معلومه", "معلومات", "صفحه", "لينك", "رابط", "موقع", "ويب",
    "شات", "محادثه", "رساله", "ايميل", "ميل", "ملف", "فايل", "فولدر", "مجلد",
    "program", "page", "link", "website", "file", "folder", "chat", "message",
}
# Question words. An argument built out of these is a question, not a command.
_QUESTION_WORDS = {
    "ايه", "هل", "ازاي", "إزاي", "ليه", "ليش", "امتى", "إمتى", "كام", "مين",
    "يعني", "بتعرف", "تقدر", "تعرف", "ينفع", "what", "why", "how", "when",
    "who", "which", "does", "can", "is", "are",
}
# A recipient marker after "اكتب" makes it a message to someone, not typing.
_RECIPIENT = re.compile(r"^(?:ل|الي|to)\s*\S")
# "اكتبلي بريزنتيشن عن ..." is asking him to compose something, not asking him to
# type into the window in front. Those requests belong to the model, so a first
# word from this list sends the message back to it.
_COMPOSE_NOUNS = {
    "بريزنتيشن", "عرض", "مقال", "مقاله", "بحث", "تقرير", "رساله", "ايميل", "ميل",
    "موضوع", "سيناريو", "كود", "برنامج", "قصه", "بوست", "خطاب", "مذكره", "ملخص",
    "presentation", "essay", "article", "report", "message", "email", "code",
    "story", "post", "summary",
}

_COMBOS = {
    "ctrl+s", "ctrl+c", "ctrl+v", "ctrl+x", "ctrl+z", "ctrl+y", "ctrl+a", "ctrl+f",
    "ctrl+p", "ctrl+n", "ctrl+o", "ctrl+w", "ctrl+t", "ctrl+tab", "ctrl+shift+esc",
    "alt+tab", "alt+f4", "win+d", "win+e", "win+r", "win+l", "shift+tab",
    "enter", "return", "tab", "esc", "escape", "space", "delete", "backspace",
    "home", "end", "pageup", "pagedown", "up", "down", "left", "right",
    "f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "f9", "f10", "f11", "f12",
}
_COMBO = re.compile(
    r"^(?:(?:ctrl|control|alt|shift|win|cmd)\s*\+\s*){1,4}(?:[a-z]|enter|return|tab|esc|escape|"
    r"space|delete|backspace|home|end|pageup|pagedown|up|down|left|right|f\d{1,2})$"
)
_COORDINATES = re.compile(r"^(\d{1,4})\s*,\s*(\d{1,4})$")
_URL = re.compile(r"^(?:https?://)?[\w-]+(?:\.[\w-]+)+(?:[/?#]\S*)?$")


def _fold(value: str) -> str:
    """The same folding the matching uses, for a value that keeps its spelling."""
    return value.translate(_NORMALISE).lower()


def _words(value: str) -> list[str]:
    return [word for word in value.split() if word]


def _without_article(word: str) -> str:
    return word[2:] if len(word) > 3 and word.startswith("ال") else word


def _looks_like_url(value: str) -> bool:
    candidate = value.strip().lower()
    if " " in candidate or len(candidate) < 4:
        return False
    return bool(_URL.match(candidate)) and "." in candidate


def _looks_like_app(value: str) -> bool:
    """True when this reads as the name of a program and nothing else."""
    name = _FILLERS.sub("", value.strip()).strip()
    words = _words(name)
    if not name or len(name) > MAX_NAME_CHARS or not words:
        return False
    if len(words) > 4:
        return False
    folded = [_without_article(_fold(word)) for word in words]
    if any(word in _QUESTION_WORDS for word in folded):
        return False
    if any(word in _NOT_AN_APP for word in folded):
        return False
    if " عن " in f" {name} " or name.endswith(" عن"):
        return False
    return True


def _clean_argument(value: str, *, limit: int = MAX_TEXT_CHARS) -> str:
    """Trim the fillers he says around the thing he means, and bound the length."""
    cleaned = " ".join(value.split()).strip(" :،,.-؟?!")
    cleaned = _FILLERS.sub("", cleaned).strip()
    return cleaned[:limit].strip()


def _is_question(value: str) -> bool:
    return value.strip().endswith("?") or value.strip().endswith("؟")


# --------------------------------------------------------------------------- rules
# Each rule reads the folded text and either answers with a command or returns
# None, in which case the next rule (and finally the model) gets the message.


def _route_open_page(text: _Text) -> RoutedCommand | None:
    match = re.match(
        rf"^\s*{_OPEN_VERB}\s+(?:ال)?(?:صفحه|لينك|رابط|موقع|ويب\s+سايت|url|page|link|website)\s+(?P<arg>\S.*)$",
        text.flat,
    )
    if match is None:
        return None
    target = _clean_argument(text.group(match, "arg"))
    # "افتح صفحة ..." with words instead of an address is a sentence about a page,
    # not a page: leave it to the model.
    if not target or (" " in target and not _looks_like_url(target)):
        return None
    return RoutedCommand(
        pattern="open_page",
        tool="web_open",
        tool_argument=target,
        reply=f"بفتح {target}.",
    )


def _route_topic_search(text: _Text) -> RoutedCommand | None:
    """"افتح موضوع عن ..." is a search. It must never reach the app launcher."""
    match = re.match(
        r"^\s*(?:افتح|هات|اعمل|اعملي|اعمللي|قولي|كلمني|اتكلم|دور)\s+(?:ال)?"
        r"(?:موضوع|بحث|معلومه|معلومات)\s+(?:عن|علي|بتاع|about|on)\s+(?P<arg>\S.*)$",
        text.flat,
    )
    if match is None:
        return None
    topic = _clean_argument(text.group(match, "arg"))
    if not topic:
        return None
    return RoutedCommand(
        pattern="topic_search",
        tool="web_research",
        tool_argument=topic,
        reply=f"بدور على {topic}.",
    )


_MODEL_VERBS = re.compile(
    r"^\s*(?:اعمل|اعملي|صمم|صممي|ارسم|ارسملي|ابني|ابنلي|هات|وريني|"
    r"make|build|create|design|show)\s+"
)
_MODEL_WORDS = re.compile(
    r"(موديل|مجسم|ثلاثي\s*الابعاد|ثلاثى\s*الابعاد|3\s*دي|3d|ثري\s*دي|"
    r"موليكول|جزيء|جزيي|مolecule|scene)"
)
_MODEL_VERB_STRIP = re.compile(
    r"^\s*(?:اعمل|أعمل|اعملي|صمم|صممي|ارسم|ارسملي|ابني|ابنلي|هات|وريني|"
    r"make|build|create|design|show)\s+",
    re.IGNORECASE,
)
_MODEL_TOPIC_PARTS = (
    re.compile(r"^(?:لي|me)\s+", re.IGNORECASE),
    re.compile(r"^(?:موديل|مجسم|موليكول|جزيء|جزيي|scene|model)\b\s*", re.IGNORECASE),
    re.compile(r"^(?:ثلاثي\s*الابعاد|ثلاثى\s*الابعاد|3\s*دي|3d|ثري\s*دي)\s*", re.IGNORECASE),
    re.compile(r"^(?:عن|of|for|about)\s+", re.IGNORECASE),
    re.compile(r"^لل"),
    re.compile(r"^(?:لـ|ل)"),
)


def _topic_of(original: str) -> str:
    """The thing he wants a model of, with the verb and the wrapper words gone."""
    text = _MODEL_VERB_STRIP.sub("", str(original or ""), count=1).strip()
    for _ in range(4):
        before = text
        for pattern in _MODEL_TOPIC_PARTS:
            if pattern.pattern == "^لل":
                text = pattern.sub("ال", text, count=1)
            else:
                text = pattern.sub("", text, count=1)
            text = text.strip(" :،,-")
        if text == before:
            break
    return text


def _route_model3d(text: _Text) -> RoutedCommand | None:
    """"اعمل موديل 3D للذرة" is a scene file, not a conversation.

    Same reason as the document router: the model answered this with a paragraph
    about atoms. The verb and the word for a model are read here, in code, so the
    request reaches the studio without a model choosing anything. A sentence that
    mentions 3D without asking for one is left alone.
    """
    flat = text.flat
    if not _MODEL_WORDS.search(flat):
        return None
    if not _MODEL_VERBS.match(flat):
        return None
    topic = _topic_of(text.original)
    if not topic:
        return None
    return RoutedCommand(
        pattern="model3d",
        tool="create_3d_scene",
        tool_argument=topic[:MAX_ARGUMENT_CHARS],
        reply=f"بجهز موديل 3D لـ {topic}.",
    )


_UI_RULES: tuple[tuple[str, str], ...] = (
    # Ordered: the mode phrases before the bare "افتح الاستوديو".
    (r"^\s*(?:وضع|طور|mode)\s*(?:ال)?كيمياء\s*$", "chemistry"),
    (r"^\s*(?:وضع|طور|mode)\s*(?:ال)?فيزياء\s*$", "physics"),
    (r"^\s*(?:وضع|طور|mode)\s*(?:ال)?هندسه\s*$", "geometry"),
    (r"^\s*(?:وضع|طور|mode)\s*(?:ال)?بناء\s*$", "build"),
    (r"^\s*(?:شغل|فعّل|فعلا|open|start)\s*(?:ال)?تحكم\s*(?:ب|بال)?(?:ال)?ايد\s*$", "hand_on"),
    (r"^\s*(?:اقفل|وقف|close|stop)\s*(?:ال)?تحكم\s*(?:ب|بال)?(?:ال)?ايد\s*$", "hand_off"),
    (r"^\s*(?:شغل|فعّل|open)\s*(?:ال)?صوت\s*$", "voice_on"),
    (r"^\s*(?:اقفل|وقف)\s*(?:ال)?صوت\s*$", "voice_off"),
    (r"^\s*(?:اسكت|اسكتي|سكت|هس|mute|quiet)\s*$", "mute"),
    (r"^\s*(?:اقفل|وقف)\s*(?:ال)?مايك\s*$", "mute"),
    (r"^\s*(?:ثيم|وضع|شكل)\s*(?:ال)?حديد\s*$", "theme_iron"),
    (r"^\s*(?:الوضع|الثيم)\s*(?:ال)?عادي\s*$", "theme_normal"),
    (r"^\s*(?:افتح|وريني|open|show)\s*(?:ال)?(?:خريطه|خريطة)\s*(?:ال)?دماغ\s*$", "brain"),
    (r"^\s*(?:هو|انت)\s*فاكر\s*(?:عني|عني ايه|عنيا)\s*(?:ايه)?\s*$", "brain"),
    (r"^\s*(?:وريهم|وريني|هاتهم|show)\s*(?:ك)?(?:ال)?كروت\s*$", "cards"),
    (r"^\s*(?:افتح|open)\s*(?:ال)?استوديو\s*$", "studio"),
    (r"^\s*(?:اقفل|close)\s*(?:ال)?استوديو\s*$", "studio_close"),
    (r"^\s*(?:افتح|وريني)\s*(?:ال)?ميل\s*$", None),
)


def _route_ui(text: _Text) -> RoutedCommand | None:
    """A sentence that only changes the screen, so it works without a click."""
    for pattern, view in _UI_RULES:
        if not re.match(pattern, text.flat):
            continue
        if view is None:
            return None
        return RoutedCommand(
            pattern="ui",
            tool="ui_control",
            tool_argument=view,
            reply="",
        )
    return None


def _route_document(text: _Text) -> RoutedCommand | None:
    """"اعمل باور بوينت عن ..." is a file, not a conversation.

    The model answered this one with "I cannot make Word" because nothing in the
    tree could make a file. The file type is read here, in code, so the request
    reaches the tool that builds it without a model deciding which of the three it
    is. A question about a file type, or a file type with no verb, is left alone.
    """
    from jarvis.documents.outline import PRESENTATION, SPREADSHEET, document_kind  # noqa: PLC0415 - lazy

    kind = document_kind(text.original)
    if not kind:
        return None
    tool = {
        PRESENTATION: "create_presentation",
        "document": "create_document",
        SPREADSHEET: "create_spreadsheet",
    }[kind]
    instruction = " ".join(text.original.split()).strip()
    if not instruction:
        return None
    return RoutedCommand(
        pattern=f"document_{kind}",
        tool=tool,
        text=instruction[:2000],
        reply="بعمله." if _is_arabic_text(instruction) else "Making it.",
    )


def _is_arabic_text(value: str) -> bool:
    return any("\u0600" <= character <= "\u06ff" for character in value)


def _route_file_find(text: _Text) -> RoutedCommand | None:
    match = re.match(
        r"^\s*(?:دور|دورلي|دور\s+لي|هاتلي|هات\s+لي|فين|لاقي|search|find|where\s+is)\s*"
        r"(?:علي|on|for)?\s*(?:ال)?(?:ملفات|فايلات|files|ملف|فايل|file|document|مستند|فولدر|folder)\s*"
        r"(?:اسمه|اسمها|باسم|بتاع|عن|:)?\s*(?P<arg>\S.*)$",
        text.flat,
    )
    if match is None:
        return None
    name = _clean_argument(text.group(match, "arg"), limit=MAX_ARGUMENT_CHARS)
    if not name or name in _QUESTION_WORDS:
        return None
    return RoutedCommand(
        pattern="file_find",
        tool="file_find",
        tool_argument=name,
        reply=f"بدور على ملف اسمه {name}.",
    )


def _route_search(text: _Text) -> RoutedCommand | None:
    match = re.match(
        r"^\s*(?:ابحث|ابحثلي|ابحث\s+لي|ابحثلى|بحث|دور|دورلي|دور\s+لي|search|look\s+up|research|google)"
        r"\s*(?:لي|لى)?\s*(?:عن|علي|في|on|for|about)?\s*(?P<arg>\S.*)$",
        text.flat,
    )
    if match is None:
        return None
    topic = _clean_argument(text.group(match, "arg"))
    if not topic or _fold(topic.split()[0]) in {"ملف", "ملفات", "فايل", "فايلات", "file", "files"}:
        return None
    return RoutedCommand(
        pattern="web_research",
        tool="web_research",
        tool_argument=topic,
        reply=f"بدور على {topic}.",
    )


_AT_TIME = re.compile(
    r"(?:الساعه|الساعة|at)\s*(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*"
    r"(?P<meridiem>الصبح|صباحا|ص|مساء|بالليل|بعد\s+الظهر|م|am|pm)?"
)
_EVERY_HOUR = re.compile(r"(?:كل|every)\s*(?:ساعه|ساعة|ساعات|hour|hours)")
_EVERY_HALF = re.compile(r"(?:كل|every)\s*نص\s*(?:ساعه|ساعة)")
_EVERY_MINUTES = re.compile(
    r"(?:كل|every)\s*(?P<count>\d{1,3})\s*(?:دقيقه|دقيقة|دقايق|دقائق|minutes?|mins?)"
)


def _repeat_schedule(phrase: str) -> str | None:
    """A repeating schedule the routine store understands, or None.

    Only the "every ..." forms: "كل 30 دقيقة", "كل ساعة", "كل نص ساعة". A clock
    time is not a routine any more, because 0.15.0 has one-shot reminders and
    "فكرني الساعة 8" means once, not every morning.
    """
    every_half = _EVERY_HALF.search(phrase)
    if every_half is not None:
        return "every 30 minutes"
    every_hour = _EVERY_HOUR.search(phrase)
    if every_hour is not None:
        return "every 60 minutes"
    every_minutes = _EVERY_MINUTES.search(phrase)
    if every_minutes is not None:
        count = int(every_minutes.group("count"))
        if 1 <= count <= 1440:
            return f"every {count} minutes"
    return None


# A delay: a number (or a fraction word) and a unit, and the unit may be said on
# its own ("ساعة" is an hour). The router passes the phrase to the reminder
# service, which is the one that reads it into seconds.
_NUMBER = r"(?:\d{1,3}|نص|نصف|ربع|واحد|اتنين|تلاته|تلات|اربعه|خمسه|سته|سبعه|تمنيه|تسعه|عشره|half|a|an|one|two|three|five|ten)"
_UNIT = (
    r"(?:ثانيه|ثواني|دقيقه|دقيقتين|دقايق|دقائق|ساعه|ساعتين|ساعات|يوم|يومين|ايام|"
    r"seconds?|secs?|minutes?|mins?|m|hours?|hrs?|h|days?|d)"
)
_AFTER = re.compile(
    rf"^(?:بعد|بعدين|in|after)\s+(?P<delay>(?:{_NUMBER}\s*)?{_UNIT}(?:\s*(?:و|and)\s*(?:{_NUMBER}\s*)?{_UNIT})*)"
    r"\s*(?:ان|بـ|ب|:)?\s*(?P<command>.*)$"
)


def _clock_24(match: re.Match[str]) -> str | None:
    """The clock time a matched "الساعة ..." phrase means, as 24-hour "HH:MM"."""
    hour = int(match.group("hour"))
    minute = int(match.group("minute") or 0)
    meridiem = (match.group("meridiem") or "").replace(" ", "")
    if meridiem in {"مساء", "بالليل", "بعدالظهر", "م", "pm"} and hour < 12:
        hour += 12
    if meridiem in {"الصبح", "صباحا", "ص", "am"} and hour == 12:
        hour = 0
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return f"{hour:02d}:{minute:02d}"


def _route_reminder(text: _Text) -> RoutedCommand | None:
    """"فكرني ..." is a reminder: once, after a delay or at a clock time.

    0.15.0 gave the backend one-shot reminders, so a reminder no longer has to be
    bent into a repeating routine. What repeats ("كل 30 دقيقة") is still a
    routine; a delay becomes ``remind_in`` with his own words for the delay, and a
    clock time becomes ``remind_at`` as 24-hour "HH:MM", the form the reminder
    service reads without guessing.
    """
    match = re.match(r"^\s*(?:فكرني|فكرنى|ذكرني|remind\s+me)\s+(?P<rest>.+)$", text.flat)
    if match is None:
        return None
    rest = text.group(match, "rest")
    inner = _Text(rest)
    flat = inner.flat

    # Repeating: "كل 30 دقيقة", "كل ساعة" - a routine, on a clock.
    schedule = _repeat_schedule(rest)
    if schedule is not None:
        command = _AT_TIME.sub(" ", rest)
        command = _EVERY_HALF.sub(" ", command)
        command = _EVERY_HOUR.sub(" ", command)
        command = _EVERY_MINUTES.sub(" ", command)
        command = _clean_argument(re.sub(r"^(?:بعد|في|عند|علي)\s+", " ", command.strip()))
        command = _clean_argument(re.sub(r"^(?:ان|بـ|ب)\s+", "", command).strip())
        if not command:
            return None
        return RoutedCommand(
            pattern="routine_reminder",
            tool="routine_add",
            tool_argument=schedule,
            text=command,
            reply=f"هحفظ الروتين ده: {command}.",
        )

    # Once, at a clock time: "الساعة 8 الصبح".
    at_time = _AT_TIME.search(flat)
    if at_time is not None:
        clock = _clock_24(at_time)
        command = _clean_argument(_AT_TIME.sub(" ", rest))
        command = _clean_argument(re.sub(r"^(?:ان|بـ|ب|:)\s+", "", command).strip())
        if clock is not None and command:
            return RoutedCommand(
                pattern="reminder_at",
                tool="remind_at",
                tool_argument=clock,
                text=command,
                reply=f"هفكرك الساعة {clock}: {command}.",
            )

    # Once, after a delay: "بعد 10 دقايق".
    after = _AFTER.match(flat)
    if after is not None:
        delay = " ".join(inner.group(after, "delay").split())
        command = _clean_argument(inner.group(after, "command"))
        command = _clean_argument(re.sub(r"^(?:ان|بـ|ب|:)\s+", "", command).strip())
        if delay and command:
            return RoutedCommand(
                pattern="reminder_in",
                tool="remind_in",
                tool_argument=delay,
                text=command,
                reply=f"هفكرك بعد {delay}: {command}.",
            )
    return None



# --------------------------------------------------------------------------- system

# The machine itself. He says "النت", "الصوت", "النور", "البلوتوث" and expects the
# laptop to change, not a sentence about it. The capability names here are the ones
# the tool table knows; anything not listed is left to the model.
_SWITCH_CAPS: dict[str, tuple[str, ...]] = {
    "wifi": ("الواي فاي", "الوايفاي", "واي فاي", "النت", "الشبكه", "wifi", "wi-fi", "wireless"),
    "bluetooth": ("البلوتوث", "بلوتوث", "bluetooth"),
}
_LEVEL_CAPS: dict[str, tuple[str, ...]] = {
    "volume": ("الصوت", "صوت", "volume", "sound"),
    "brightness": ("السطوع", "النور", "الاضاءه", "brightness"),
}
_SIMPLE_CAPS: dict[str, tuple[str, ...]] = {
    "lock": ("اقفل الشاشه", "قفل الشاشه", "اقفل الشاشة", "lock screen", "lock"),
    "recycle_bin": ("سله المحذوفات", "المحذوفات", "recycle bin"),
    "airplane": ("وضع الطيران", "الطيران", "airplane mode", "airplane"),
}
_SWITCH_ON = ("شغل", "شغلي", "فعل", "on", "enable", "افتح")
_SWITCH_OFF = ("اقفل", "قفل", "اقفلي", "عطل", "off", "disable", "وقف")
_STATUS_QUESTIONS = {
    "battery": ("البطاريه كام", "نسبه البطاريه", "الشحن كام", "البطاريه", "battery"),
}
_POWER_WORDS = {
    "shutdown": ("اقفل الجهاز", "اقفل اللاب", "اطفي الجهاز", "اطفي اللاب", "shutdown"),
    "restart": ("اعمل ريستارت", "ريستارت", "restart", "reboot", "اعد تشغيل"),
    "sign_out": ("اخرج من الحساب", "سجل خروج", "sign out", "log out"),
    "hibernate": ("هيبرنيت", "hibernate"),
}


_SYSTEM_QUESTION = re.compile(
    r"^(?:ازاي|إزاي|ايه|إيه|هل|ليه|امتى|إمتى|فين|مين|كام|بتعرف|تعرف|تقدر|ينفع|"
    r"how|what|why|when|where|who|is|are|does|can)\b|\?|؟"
)


def _system_question(flat: str) -> bool:
    """A question about the machine is the model's, not an action on the machine."""
    return bool(_SYSTEM_QUESTION.search(flat.strip()))


def _system_set(capability: str, value: str, *, reply: str) -> RoutedCommand:
    return RoutedCommand(
        pattern=f"system_set_{capability}",
        tool="system_set",
        tool_argument=f"{capability} {value}".strip(),
        reply=reply,
    )


def _route_system_switch(text: _Text) -> RoutedCommand | None:
    """«شغل النت», «اقفل البلوتوث», «الواي فاي off»."""
    flat = text.flat
    if len(flat.split()) > 8 or _system_question(flat):
        return None
    for capability, words in _SWITCH_CAPS.items():
        if not any(word in flat for word in words):
            continue
        wants_on = any(word in flat.split() or f" {word} " in f" {flat} " for word in _SWITCH_ON)
        wants_off = any(word in flat.split() or f" {word} " in f" {flat} " for word in _SWITCH_OFF)
        if wants_on == wants_off:  # neither, or both
            continue
        return _system_set(capability, "on" if wants_on else "off", reply="تمام.")
    return None


def _route_system_level(text: _Text) -> RoutedCommand | None:
    """«الصوت 40», «خلي النور 60», «السطوع 30%»."""
    flat = text.flat
    if len(flat.split()) > 8 or _system_question(flat):
        return None
    number = re.search(r"(?<!\d)(\d{1,3})(?!\d)", flat)
    if number is None:
        return None
    level = int(number.group(1))
    if level > 100:
        return None
    for capability, words in _LEVEL_CAPS.items():
        if any(word in flat for word in words):
            return _system_set(capability, str(level), reply="تمام.")
    return None


def _route_system_simple(text: _Text) -> RoutedCommand | None:
    flat = text.flat.strip()
    if len(flat.split()) > 6 or _system_question(flat):
        return None
    for capability, words in _SIMPLE_CAPS.items():
        for word in words:
            if word in flat:
                value = "on"
                if capability == "airplane" and any(off in flat for off in _SWITCH_OFF):
                    value = "off"
                return _system_set(capability, value, reply="تمام.")
    return None


def _route_system_status(text: _Text) -> RoutedCommand | None:
    flat = text.flat.strip()
    if len(flat.split()) > 6:
        return None
    for reading, words in _STATUS_QUESTIONS.items():
        for word in words:
            if flat == word or flat.startswith(word) or flat.endswith(word):
                return RoutedCommand(
                    pattern=f"system_status_{reading}",
                    tool="system_status",
                    tool_argument=reading,
                    reply="ثانية.",
                )
    return None


def _route_system_power(text: _Text) -> RoutedCommand | None:
    flat = text.flat.strip()
    if len(flat.split()) > 6 or _system_question(flat):
        return None
    for action, words in _POWER_WORDS.items():
        for word in words:
            if word in flat:
                return RoutedCommand(
                    pattern=f"system_power_{action}",
                    tool="system_power",
                    tool_argument=action,
                    reply="محتاج تأكيدك.",
                )
    return None


def _route_open_then_type(text: _Text) -> RoutedCommand | None:
    match = re.match(
        rf"^\s*{_OPEN_VERB}\s+(?:ال)?(?P<app>.+?)\s+(?:و|ثم|و\s*بعدين|and\s+then|then|and)\s*"
        rf"{_TYPE_VERB}\s+(?P<text>.+)$",
        text.flat,
    )
    if match is None:
        return None
    app = _clean_argument(text.group(match, "app"), limit=MAX_NAME_CHARS)
    words = _clean_argument(text.group(match, "text"))
    if not _looks_like_app(app) or not words:
        return None
    if _is_question(words) or _fold(words.split()[0]) in _QUESTION_WORDS:
        return None
    return RoutedCommand(
        pattern="open_app_then_type",
        steps=(
            {"tool": "open_app", "tool_argument": app, "chat": "", "text": ""},
            {"tool": "type_text", "tool_argument": "", "chat": "", "text": words},
        ),
        reply=f"بفتح {app} وبكتب.",
    )


def _route_open_app(text: _Text) -> RoutedCommand | None:
    match = re.match(rf"^\s*{_OPEN_VERB}\s+(?:ال)?(?P<app>.+)$", text.flat)
    if match is None:
        return None
    app = _clean_argument(text.group(match, "app"), limit=MAX_NAME_CHARS)
    if _looks_like_url(app):
        return RoutedCommand(pattern="open_url", tool="web_open", tool_argument=app, reply=f"بفتح {app}.")
    if not _looks_like_app(app):
        return None
    return RoutedCommand(pattern="open_app", tool="open_app", tool_argument=app, reply=f"بفتح {app}.")


def _route_type_text(text: _Text) -> RoutedCommand | None:
    match = re.match(rf"^\s*{_TYPE_VERB}\s+(?P<text>.+)$", text.flat)
    if match is None:
        return None
    words = text.group(match, "text").strip()
    if not words or len(words) > MAX_TEXT_CHARS:
        return None
    folded = words.lower()
    if _is_question(words):
        return None
    if _RECIPIENT.match(folded):
        return None
    first = _without_article(_fold(words.split()[0]))
    if first in _QUESTION_WORDS:
        return None
    if first in _COMPOSE_NOUNS:
        return None
    return RoutedCommand(pattern="type_text", tool="type_text", text=words, reply="بكتب.")


_MODIFIER_KEYS = {"ctrl", "control", "alt", "shift", "win", "cmd"}
# Words that turn a name into a sentence: a conjunction joining two actions, or a
# relative pronoun describing which thing he means.
_NOT_A_NAME_WORD = {
    "وبعدين", "بعدين", "وبعد", "ثم", "و", "اللي", "التي", "الذي", "بتاع", "بتاعت",
    "and", "then", "which", "that",
}


def _as_combo(folded: str) -> str | None:
    """"ctrl+s" and "ctrl shift esc" are the same hotkey."""
    compact = re.sub(r"\s+", "", folded)
    if _COMBO.match(compact) or compact in _COMBOS:
        return compact
    words = folded.split()
    if len(words) < 2:
        return None
    if any(word not in _MODIFIER_KEYS for word in words[:-1]):
        return None
    candidate = "+".join(words)
    return candidate if candidate in _COMBOS else None


def _click_arguments(value: str) -> tuple[str, str, str] | None:
    """(tool, tool_argument, text) for what he asked to click."""
    cleaned = _clean_argument(value, limit=MAX_NAME_CHARS + 20)
    if not cleaned:
        return None
    folded = cleaned.lower()
    coordinates = _COORDINATES.match(folded)
    if coordinates is not None:
        return "click_at", f"{coordinates.group(1)},{coordinates.group(2)}", ""
    combo = _as_combo(folded)
    if combo is not None:
        return "press_keys", combo, ""
    name = cleaned
    modifier = ""
    for word in ("دبل", "مرتين", "double"):
        if re.search(rf"\b{re.escape(word)}\b", folded):
            modifier = "double"
            name = re.sub(rf"\b{re.escape(word)}\b", " ", name, flags=re.IGNORECASE)
    for word, button in (("بيمين", "right"), ("يمين", "right"), ("right", "right")):
        if re.search(rf"\b{re.escape(word)}\b", folded):
            modifier = f"{modifier} {button}".strip()
            name = re.sub(rf"\b{re.escape(word)}\b", " ", name, flags=re.IGNORECASE)
    # "دوس دبل كليك على الملف" says the click twice: drop the second telling and
    # the preposition, so the control is looked up by the name on it.
    name = re.sub(r"^(?:دبل\s+)?(?:كليك|ضغطه|ضغطة|click)\s+", "", name.strip(), flags=re.IGNORECASE)
    name = re.sub(r"^(?:علي|على|on)\s+", "", name.strip(), flags=re.IGNORECASE)
    name = _clean_argument(name, limit=MAX_NAME_CHARS)
    # The name on a control is short and it is the name of one thing. A phrase
    # with a conjunction or a relative word in it ("حفظ وبعدين اقفل", "الرابط
    # اللي في الرسالة") is a sentence about several things, which is the model's
    # job to plan, not a name to look up.
    words = [_fold(word) for word in name.split()]
    if not name or len(words) > 4 or any(word in _NOT_A_NAME_WORD for word in words):
        return None
    return "screen_click", name, modifier


def _route_click(text: _Text) -> RoutedCommand | None:
    match = re.match(rf"^\s*{_CLICK_VERB}\s+(?:علي|on|the)?\s*(?P<arg>.+)$", text.flat)
    if match is None:
        return None
    parsed = _click_arguments(text.group(match, "arg"))
    if parsed is None:
        return None
    tool, argument, extra = parsed
    if tool == "screen_click" and _fold(argument.split()[0]) in _QUESTION_WORDS:
        return None
    return RoutedCommand(
        pattern=f"click_{tool}",
        tool=tool,
        tool_argument=argument,
        text=extra,
        reply="بضغط.",
    )


_SCROLL_AR = re.compile(r"^\s*(?P<verb>انزل|نزل|انزلي|طلع|اطلع|ارفع|اطلعلي)\s*(?P<count>\d{1,3})?\s*$")
_SCROLL_EN = re.compile(r"^\s*scroll\s+(?P<dir>down|up)\s*(?P<count>\d{1,3})?\s*$")


def _route_scroll(text: _Text) -> RoutedCommand | None:
    match = _SCROLL_AR.match(text.flat) or _SCROLL_EN.match(text.flat)
    if match is None:
        return None
    groups = match.groupdict()
    verb = groups.get("verb") or ""
    direction = groups.get("dir") or ""
    down = verb in {"انزل", "نزل", "انزلي"} or direction == "down"
    count = int(groups.get("count") or 3)
    if not 1 <= count <= 50:
        return None
    notches = -count if down else count
    return RoutedCommand(pattern="scroll", tool="scroll", tool_argument=str(notches), reply="بسكرول.")


_DRAG = re.compile(
    r"^\s*(?:اسحب|اسحبي|drag)\s*(?:من)?\s*(?P<x1>\d{1,4})\s*,\s*(?P<y1>\d{1,4})\s+"
    r"(?:ل|الي|to)\s*(?P<x2>\d{1,4})\s*,\s*(?P<y2>\d{1,4})\s*$"
)


def _route_drag(text: _Text) -> RoutedCommand | None:
    match = _DRAG.match(text.flat)
    if match is None:
        return None
    groups = match.groupdict()
    return RoutedCommand(
        pattern="drag",
        tool="drag",
        tool_argument=f"{groups['x1']},{groups['y1']},{groups['x2']},{groups['y2']}",
        reply="بسحب.",
    )


_CLIP_WRITE = re.compile(
    r"^\s*(?:حط|حطلي|خلي|سيب|ضع|copy|put)\s+(?:في|على|in|on|to)\s+(?:ال)?(?:كليبورد|حافظه|clipboard)\s+"
    r"(?P<text>\S.*)$"
)
_CLIP_WRITE_ORDERED = re.compile(
    r"^\s*(?:انسخ|كوبي|copy)\s+(?P<text>\S.*?)\s+(?:في|على|to|in)\s+(?:ال)?(?:كليبورد|حافظه|clipboard)\s*$"
)


def _route_clipboard_write(text: _Text) -> RoutedCommand | None:
    match = _CLIP_WRITE.match(text.flat) or _CLIP_WRITE_ORDERED.match(text.flat)
    if match is None:
        return None
    words = _clean_argument(text.group(match, "text"))
    if not words:
        return None
    return RoutedCommand(pattern="clipboard_write", tool="clipboard_write", text=words, reply="نسخت.")


_CLIP_READ = re.compile(
    r"^\s*(?:(?:اقرا|اقرأ|هات|وريني|read|show|paste)\s+(?:لي|me)?\s*)?(?:اللي\s+)?(?:في\s+)?"
    r"(?:ال)?(?:نسخته|نسختها|نسخت|كوبيته|كليبورد|clipboard|copy)\s*$"
)
_CLIP_READ_QUESTION = re.compile(
    r"^\s*(?:(?:ايه|what)\s+(?:اللي\s+)?(?:نسخته|نسختها|نسخت)\s*$"
    r"|(?:اللي\s+)?نسخته\s+ايه\s*$"
    r"|what\s+is\s+on\s+the\s+clipboard\s*$)"
)


def _route_clipboard_read(text: _Text) -> RoutedCommand | None:
    if _CLIP_READ.match(text.flat) or _CLIP_READ_QUESTION.match(text.flat):
        return RoutedCommand(pattern="clipboard_read", tool="clipboard_read", reply="بقرا الكليبورد.")
    return None


_ELEMENTS = re.compile(
    r"^\s*(?:مين\s+فاتح|ايه\s+اللي\s+(?:قدامي|علي\s+الشاشه|في\s+النافذه|مفتوح)|"
    r"اللي\s+قدامي\s+ايه|اقرا\s+(?:ال)?نافذه|read\s+the\s+window|"
    r"what\s+is\s+in\s+front\s+of\s+me|whats\s+in\s+front\s+of\s+me)\s*$"
)


def _route_screen_elements(text: _Text) -> RoutedCommand | None:
    if _ELEMENTS.match(text.flat):
        return RoutedCommand(pattern="screen_elements", tool="screen_elements", reply="بقرا اللي قدامي.")
    return None


# Order matters: a page before an app, a topic search before an app, a file
# search before a web search, and the two-step open-and-type before the plain
# open, so "افتح وورد واكتب التقرير" is not read as an app called "وورد واكتب التقرير".
_RULES: Sequence[Callable[[_Text], RoutedCommand | None]] = (
    _route_open_page,
    _route_topic_search,
    _route_file_find,
    _route_reminder,
    # The machine: before the app launcher, so "اقفل الشاشة" is not an app called
    # "الشاشة", and before the power words, so "اقفل الشاشة" is not a shutdown.
    _route_system_simple,
    _route_system_switch,
    _route_system_level,
    _route_system_status,
    _route_system_power,
    _route_open_then_type,
    # After open-and-type, so "افتح وورد واكتب التقرير" stays the two-step plan it
    # was: typing into Word is not building a Word file.
    _route_document,
    # The screen: a sentence that only changes what the page shows.
    _route_ui,
    # After the document router, so "اعمل موديل 3D للذرة" is a scene and not a
    # document, and before the app launcher, so the topic is never an app name.
    _route_model3d,
    _route_clipboard_write,
    _route_clipboard_read,
    _route_screen_elements,
    _route_scroll,
    _route_drag,
    _route_click,
    _route_search,
    _route_open_app,
    _route_type_text,
)


def route(message: str) -> RoutedCommand | None:
    """The command this message is, or None when it is not clearly one.

    None is the common answer on purpose: an ordinary question, a sentence that
    starts with اكتب, a request that needs a plan. The caller asks the model.
    """
    original = str(message or "").strip()
    if not original or len(original) > MAX_MESSAGE_CHARS:
        return None
    stripped = _POLITE.sub("", original).strip()
    if not stripped:
        return None
    text = _Text(stripped)
    for rule in _RULES:
        command = rule(text)
        if command is not None:
            return command
    return None


class CommandRouter:
    """The rule table as an object, so the app holds one and tests can swap it."""

    def route(self, message: str) -> RoutedCommand | None:
        return route(message)
