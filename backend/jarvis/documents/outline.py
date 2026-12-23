"""Which Office file he asked for, and what actually goes on its pages.

The one thing this module will not do is invent content. Every heading and every
line in a deck comes from his own sentence: the topic he named, the points he
listed, the sentences he wrote. When he gives a topic and nothing else there is
nothing to fill a slide with, so the deck is not quietly padded with plausible
filler - it is proposed to him first, one short question with a default he can
accept, and only the words he then approves are used.

That is also what stops the two confusions the model kept making: "باور بوينت" is
a deck and "وورد" is a document, and the words for each are listed here once, in
one table, so the router, the tool and the reply writer all read the same answer.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

PRESENTATION = "presentation"
DOCUMENT = "document"
SPREADSHEET = "spreadsheet"

KINDS: tuple[str, ...] = (PRESENTATION, DOCUMENT, SPREADSHEET)

SUFFIXES: dict[str, str] = {
    PRESENTATION: ".pptx",
    DOCUMENT: ".docx",
    SPREADSHEET: ".xlsx",
}

# What he calls each file. Arabic first, then the English he mixes in, then the
# extension itself. Longest phrases first inside the regex, so "عرض تقديمي" is not
# read as "عرض".
_KIND_WORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        PRESENTATION,
        (
            "باور بوينت", "باوربوينت", "بوربوينت", "بريزنتيشن", "بريزنتيشن",
            "عرض تقديمي", "سلايدات", "سلايد", "powerpoint", "power point",
            "presentation", "slides", "slide deck", "pptx", "ppt",
        ),
    ),
    (
        DOCUMENT,
        (
            "مستند", "وورد", "ورد", "تقرير", "مقال", "مذكره", "ملف وورد",
            "word document", "word", "docx", "document", "report", "essay",
        ),
    ),
    (
        SPREADSHEET,
        (
            "اكسل", "اكسيل", "شيت", "جدول بيانات", "جدول", "excel", "xlsx",
            "spreadsheet", "sheet",
        ),
    ),
)

# "باور بوينت" inside a sentence that is asking what one is ("ايه هو الباور بوينت؟")
# is a question, not a request to build one.
_QUESTION_START = re.compile(
    r"^\s*(?:ايه|إيه|يعني\s+ايه|هل|ازاي|إزاي|ليه|امتى|إمتى|فين|مين|كام|"
    r"what|how|why|when|where|who|is|are|does|can)\b"
)
# A question about the file type, or about how to make one, is not a request to
# make one, wherever the question word sits.
_NOT_A_REQUEST = re.compile(
    r"(?:ايه\s+هو|إيه\s+هو|يعني\s+ايه|يعني\s+إيه|ازاي\s+اعمل|إزاي\s+أعمل|"
    r"بتعرف|تعرف\s+تعمل|تقدر\s+تعمل|how\s+do\s+i|how\s+to|what\s+is|what's)"
)
# The verb that makes it a request. Without one, "باور بوينت" alone is a topic,
# and the reply is the model's to write.
_MAKE_VERB = re.compile(
    r"(?:اعمل|اعملي|اعمللي|اعمله|اعملها|سوي|سويلي|جهز|جهزلي|حضر|حضرلي|اكتب|اكتبلي|"
    r"اكتب\s+لي|طلع|طلعلي|عمل|عايز|عاوز|محتاج|make|create|build|prepare|write|generate|draft|do|"
    r"need|want)",
    re.IGNORECASE,
)

_TOPIC_MARKERS = re.compile(
    r"^(?:لي|لى|ليا|ل|من|عن|علي|على|حول|بخصوص|في|ف|about|on|for|regarding|of)\s+",
    re.IGNORECASE,
)
# What he says after the file type when he is describing the shape, not the topic.
# The word that introduces his subject: everything after it is the topic.
_TOPIC_MARKER_ANYWHERE = re.compile(
    r"(?:^|\s)(?:عن|علي|على|حول|بخصوص|about|on|for|of|regarding)\s+",
    re.IGNORECASE,
)
# Courtesy and shape words that sit in front of his subject when there is no
# joining word: "اعمل لي اكسل فيه مصاريف الشهر" -> "مصاريف الشهر".
_SUBJECT_FILLERS = re.compile(r"^(?:لي|لى|ليا|فيه|فيها|with|including|containing)\s+", re.IGNORECASE)
_SHAPE_MARKERS = re.compile(
    r"^(?:فيه|فيها|في|بي|ب|with|containing|including)\s+"
)
# Words that sit between the verb and the subject and mean nothing on their own.
_FILLERS = re.compile(r"^(?:me|us|a|an|the|my|our|some)\s+", re.IGNORECASE)

_BULLET_LINE = re.compile(r"^\s*(?:[-•*·]|\d{1,2}\s*[.)\-:]|[٠-٩]{1,2}\s*[.)\-:]|\(?\d{1,2}\)?)\s*")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?؟])\s+|\n+|؛|;")
_CLAUSE_SPLIT = re.compile(r"\s*[،,]\s*|\s+-\s+")

# The sentence that introduces a list: "النقاط: أ، ب، ج".
_LIST_INTRO = re.compile(
    r"(?:النقاط|العناصر|المحتويات|نقاط|عناصر|فيه|فيها|مكون\s+من|"
    r"points|outline|contents|sections|with|including|containing)\s*[:：]\s*"
)

_TITLE_STOPWORDS = {"فيه", "فيها", "with", "about", "عن", "علي", "على", "لي", "me"}
_NOTES_WORDS = ("سكريبت", "script", "ملاحظات المتحدث", "كلام المتحدث", "speaker notes", "notes")
_ACCEPT_WORDS = ("اعمله", "اعملها", "اعملهم", "كمل", "كمّل", "بس كده", "علي طول", "على طول", "go ahead")

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
_SLIDE_COUNT = re.compile(r"(\d{1,2})\s*(?:سلايد|سلايدز|شريحه|شرائح|slide|slides)")

_DIACRITICS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
_FOLD = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ئ": "ي", "ؤ": "و", "ة": "ه"})


def fold(text: str) -> str:
    """The same folding the router uses, so both read "باوربوينت" as one word."""
    return _DIACRITICS.sub("", str(text or "")).translate(_FOLD).lower()


@dataclass(frozen=True)
class Section:
    """One heading and the lines under it, all of them his own words."""

    heading: str
    bullets: tuple[str, ...] = ()


@dataclass(frozen=True)
class Outline:
    """What will be built, before anything is built."""

    kind: str
    title: str
    topic: str
    # Only what he gave. ``proposed`` is the structure offered in the question,
    # and it is used to build only after he says yes to it.
    sections: tuple[Section, ...] = ()
    proposed: tuple[str, ...] = ()
    notes: str = ""
    requested_slides: int = 0
    instruction: str = ""
    extra: tuple[str, ...] = field(default_factory=tuple)

    @property
    def bullet_count(self) -> int:
        return sum(len(section.bullets) for section in self.sections)

    @property
    def enough(self) -> bool:
        """True when his own words can fill the file without a question.

        Two sentences he wrote are content; one sentence is a topic with a caption,
        and that comes back as the question instead of a deck of empty headings.
        """
        return self.bullet_count >= 2 or len(self.sections) >= 3

    def build_sections(self) -> tuple[Section, ...]:
        """What actually goes in the file: his points, or the headings he approved."""
        if self.sections:
            return self.sections
        return tuple(Section(heading=heading) for heading in self.proposed)

    def headings(self) -> list[str]:
        return [section.heading for section in self.build_sections()]


# --------------------------------------------------------------------------- kind


def document_kind(message: str) -> str:
    """The file type this message asks for, or "" when it asks for none.

    A question about a file type is not a request for one, and a file type with no
    verb ("باور بوينت") is a topic the model should answer in prose.
    """
    folded = fold(message)
    if not folded.strip() or _QUESTION_START.match(folded) or _NOT_A_REQUEST.search(folded):
        return ""
    if not _MAKE_VERB.search(folded):
        return ""
    for kind, words in _KIND_WORDS:
        for word in words:
            if re.search(rf"(?<![\w]){re.escape(fold(word))}(?![\w])", folded):
                return kind
    return ""


def kind_word(message: str, kind: str) -> str:
    """The word he used for the file type, so the reply can repeat his word back."""
    folded = fold(message)
    for name, words in _KIND_WORDS:
        if name != kind:
            continue
        for word in words:
            if re.search(rf"(?<![\w]){re.escape(fold(word))}(?![\w])", folded):
                return word
    return kind


def wants_notes(message: str) -> bool:
    folded = fold(message)
    return any(fold(word) in folded for word in _NOTES_WORDS)


def requested_slides(message: str) -> int:
    match = _SLIDE_COUNT.search(fold(message).translate(_DIGITS))
    if match is None:
        return 0
    return max(1, min(30, int(match.group(1))))


def accepts_offer(message: str) -> bool:
    """True when his message is a yes to the question we just asked."""
    folded = " ".join(fold(message).split())
    return any(fold(word) in folded for word in _ACCEPT_WORDS)


# --------------------------------------------------------------------------- text


def _clean(text: str) -> str:
    return " ".join(str(text or "").split()).strip(" :،,.-؟?!؛;")


def topic_of(message: str) -> str:
    """The subject he named, in his own words, with the request around it removed.

    "اعمل باور بوينت عن الطاقة المتجددة" -> "الطاقة المتجددة". What follows the
    joining word is his subject and is kept exactly; the instruction in front of it
    (the verb, the file type, the courtesy words) is dropped. Without a joining
    word the whole remainder is the subject once those words are gone.
    """
    original = _clean(message)
    if not original:
        return ""
    remainder = _SENTENCE_SPLIT.split(original)[0]
    remainder = re.split(r"[:：]|\n|\s[-•*]\s|\s-\s", remainder, maxsplit=1)[0]
    remainder = _clean(remainder)
    if not remainder:
        return ""

    marker = _TOPIC_MARKER_ANYWHERE.search(remainder)
    if marker is not None:
        head, tail = remainder[: marker.start()], remainder[marker.end():]
    else:
        head, tail = remainder, ""

    # The head is the instruction: drop the file type, the verb and the fillers.
    for word in sorted((w for _, words in _KIND_WORDS for w in words), key=len, reverse=True):
        head = re.sub(rf"(?<![\w]){re.escape(fold(word))}(?![\w])", " ", fold(head))
    head = _MAKE_VERB.sub(" ", head)
    head = _clean(head)
    for _ in range(3):
        trimmed = _clean(_SHAPE_MARKERS.sub("", _FILLERS.sub("", head)))
        if trimmed == head:
            break
        head = trimmed

    subject = _clean(tail) if tail else head
    for _ in range(3):  # "the quarterly report" -> "quarterly report"
        trimmed = _clean(_SUBJECT_FILLERS.sub("", _FILLERS.sub("", subject)))
        if trimmed == subject:
            break
        subject = trimmed
    subject = re.sub(
        r"(?:\s+|^)(?:فيه|فيها|بتاع|بخصوص|النقاط|العناصر|المحتويات|نقاط|عناصر|points|contents)\s*$",
        "", subject, flags=re.IGNORECASE,
    ).strip(" ،,")
    return subject[:160]


def sections_from(message: str) -> tuple[Section, ...]:
    """The points he gave, as sections. Empty when he gave none.

    Three shapes count as his own structure: real bullet lines, a list after a
    colon ("النقاط: أ، ب، ج"), and two or more sentences. Anything else is a topic
    with no content, and the caller asks him for it.
    """
    text = str(message or "").strip()
    if not text:
        return ()

    lines = [line for line in text.splitlines() if line.strip()]
    bullets = [_clean(_BULLET_LINE.sub("", line)) for line in lines if _BULLET_LINE.match(line)]
    bullets = [line for line in bullets if line]
    if len(bullets) >= 2:
        return tuple(Section(heading=line) for line in bullets[:20])

    intro = _LIST_INTRO.search(text)
    if intro is not None:
        listed = [_clean(part) for part in _CLAUSE_SPLIT.split(text[intro.end():])]
        listed = [part for part in listed if part]
        if len(listed) >= 2:
            heading = topic_of(text[: intro.start()]) or _clean(text[: intro.start()])
            if heading:
                return (Section(heading=heading[:120], bullets=tuple(listed[:20])),)
            return tuple(Section(heading=part) for part in listed[:20])

    sentences = [_clean(part) for part in _SENTENCE_SPLIT.split(text)]
    sentences = [part for part in sentences if len(part) > 3]
    if len(sentences) >= 2:
        # The first sentence is the subject; the rest are the lines under it.
        heading = topic_of(sentences[0]) or sentences[0]
        return (Section(heading=heading[:120], bullets=tuple(sentences[1:21])),)
    return ()


def proposal(kind: str, topic: str) -> tuple[str, ...]:
    """The default structure offered when he gave a topic and no points.

    These are headings, not content: he sees them in the question and says yes to
    them, or sends his own points instead. Nothing is written under a heading he
    has not approved.
    """
    subject = topic or ("الملف" )
    if kind == SPREADSHEET:
        return ("البند", "التفاصيل")
    if kind == DOCUMENT:
        return (subject, "المقدمة", "التفاصيل", "الخلاصة")
    return (subject, "المقدمة", "النقاط الأساسية", "الخلاصة")


def plan_for(kind: str, message: str) -> Outline:
    """Everything the builder needs, or a plan that will be sent back as a question."""
    topic = topic_of(message)
    sections = sections_from(message)
    title = topic or (sections[0].heading if sections else "") or _clean(message)[:80]
    if fold(title).strip() in _TITLE_STOPWORDS:
        title = sections[0].heading if sections else ""
    title = _SENTENCE_SPLIT.split(title)[0].strip(" ،,.؟?!")
    if len(title) > 70:
        # A title is one line, not the paragraph he dictated.
        title = _SENTENCE_SPLIT.split(title)[0][:70].strip(" ،,")
    if not title:
        title = "عرض" if kind == PRESENTATION else "ملف"
    return Outline(
        kind=kind,
        title=title[:120],
        topic=topic,
        sections=sections,
        proposed=proposal(kind, topic),
        notes=_clean(message) if wants_notes(message) else "",
        requested_slides=requested_slides(message),
        instruction=_clean(message),
    )


def is_heavy_request(message: str) -> bool:
    """True for a request a small local model should never be handed.

    A file to build, or research to read: both need the capable provider. Asking a
    3B model for either is how a turn ends up "thinking" for two minutes and
    coming back with nothing.
    """
    if document_kind(message):
        return True
    folded = fold(message)
    heavy_words = (
        "ابحث", "بحث عن", "قارن", "مقارنه", "لخص", "تلخيص", "اشرح بالتفصيل",
        "research", "compare", "summarize", "in depth", "deep dive",
    )
    return any(fold(word) in folded for word in heavy_words)
