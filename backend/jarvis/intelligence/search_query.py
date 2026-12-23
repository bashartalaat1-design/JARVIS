"""What actually goes to the search engine, and which results are worth reading.

His sentence is not a query. "ماده تنتج الكهرباء وخفيفه وهل ممكن دمجها مع مواد تانيه"
sent as-is returned three football match reports: the engine was handed a whole
question with its filler words in it, and nothing downstream checked whether a
result had anything to do with materials.

So the query is built here, in code: the filler and the question words go, the
meaningful terms stay, and there are at most six of them. A second query carries an
English rendering of the same terms, because the good technical pages on a subject
like this are usually in English and an Arabic-only search misses them.

Relevance is checked after the results come back: every result is scored against the
terms in both languages, and a result that matches nothing is dropped. The football
reports cannot survive a question about materials, and if everything is dropped the
answer says so instead of pretending.

The Arabic-to-English part is a small term map, deliberately not a model call: the
query has to be built in milliseconds and the model that would translate it is the
same one that was down when this went wrong. A caller may pass its own translator.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, Iterable, Sequence

MAX_TERMS = 6
MAX_QUERY_CHARS = 200

# Words that carry the asking, not the question. Dropped before the query is built.
_FILLER = {
    # Arabic: asking, connecting, hedging
    "هل", "ممكن", "ينفع", "ازاي", "إزاي", "ايه", "إيه", "يعني", "عايز", "عاوز", "محتاج",
    "ممكن", "قولي", "قوللى", "يا", "من", "فضلك", "لو", "سمحت", "بليز", "بس", "كده",
    "ازاى", "أزاي", "هو", "هي", "في", "فيه", "فى", "عن", "على", "علي", "من", "الى", "إلى",
    "و", "أو", "او", "ثم", "كمان", "برضه", "بردو", "دلوقتي", "اللي", "التي", "الذي",
    "أنا", "انا", "انت", "إنت", "مين", "امتى", "إمتى", "ليه", "كام", "فين", "اكون", "أكون",
    "ابحث", "ابحثلي", "دور", "دورلي", "اعرف", "أعرف", "احسن", "أحسن", "افضل", "أفضل",
    "تاني", "تانيه", "مع", "بين", "كل", "اي", "أي", "بتاع", "بتاعت", "عشان", "علشان",
    "عايزه", "عاوزة", "حاجه", "حاجة", "شيء", "شئ", "ده", "دي", "دا",
    # English
    "the", "a", "an", "is", "are", "can", "could", "would", "should", "i", "we", "you",
    "please", "tell", "me", "what", "which", "how", "why", "when", "where", "who",
    "and", "or", "of", "for", "to", "in", "on", "with", "about", "it", "this", "that",
    "do", "does", "did", "be", "been", "am", "want", "need", "know", "search", "look",
    "find", "google", "jarvis", "best", "good", "any", "some", "more", "most", "kind", "type",
    # The asking verb, not the subject: "write about cell" is about a cell.
    "write", "اكتب", "اكتبلي", "اكتبلى", "اكتبه", "أكتب",
}

# The words a technical question is actually about. Small on purpose: it covers what
# he asks about, and anything missing simply stays Arabic in both queries.
TERM_MAP: dict[str, str] = {
    "ماده": "material", "مادة": "material", "مواد": "materials", "خامه": "material",
    "كهرباء": "electricity", "الكهرباء": "electricity", "كهربا": "electricity",
    "كهربيه": "electricity", "طاقه": "energy", "الطاقه": "energy", "طاقة": "energy",
    "خفيف": "lightweight", "خفيفه": "lightweight", "خفيفة": "lightweight", "وزن": "weight",
    "دمج": "combine", "تدمج": "combine", "دمجها": "combine", "خلط": "mix", "مزيج": "mixture",
    "توصيل": "conductive", "موصل": "conductor", "عازل": "insulator",
    "معدن": "metal", "معادن": "metals", "بلاستيك": "plastic", "بوليمر": "polymer",
    "سيراميك": "ceramic", "كربون": "carbon", "جرافين": "graphene", "سيليكون": "silicon",
    "شمسيه": "solar", "شمسية": "solar", "شمس": "sun", "ضوء": "light", "حراره": "heat",
    "بطاريه": "battery", "بطارية": "battery", "شاحن": "charger", "خلايا": "cells",
    "الكترونات": "electrons", "الكترون": "electron", "جهد": "voltage", "تيار": "current",
    "سعر": "price", "اسعار": "prices", "أسعار": "prices", "دولار": "dollar", "جنيه": "pound",
    "دراسه": "study", "بحث": "research", "مشروع": "project", "تقرير": "report",
    "جامعه": "university", "كليه": "college", "امتحان": "exam", "درجات": "grades",
    "ساعه": "clock", "وقت": "time", "مباراه": "match", "كوره": "football",
}

# A query that is shopping, news, a score, a download or a site is not a topic to
# learn: videos belong at the bottom of those, or not at all.
TRANSACTIONAL_WORDS = (
    "سعر", "اسعار", "أسعار", "بكام", "اشتري", "أشتري", "شراء", "بيع", "ارخص", "أرخص",
    "خصم", "كوبون", "عرض", "اعلان", "إعلان", "اخبار", "أخبار", "نتيجه", "نتيجة", "مباراه",
    "مباراة", "تحميل", "تنزيل", "وظيفه", "وظيفة", "تذكره", "تذكرة", "حجز", "رقم",
    "price", "buy", "cheap", "cheapest", "deal", "discount", "coupon", "news", "score",
    "download", "job", "ticket", "booking", "phone number", "login", "sign in",
)
SITE_MARKERS = (
    "amazon", "noon", "jumia", "olx", "github", "stackoverflow", "facebook", "whatsapp",
    ".com", ".net", ".org", ".eg", ".io", "http", "www.",
)

# A hit on a word he actually wrote is worth more than a hit on the English
# rendering of it. Without this, "سعر الدولار النهارده" put Merriam-Webster's "PRICE"
# above the Arabic pages about the dollar: the English query matched a generic word
# and won on nothing else.
PRIMARY_WEIGHT = 3
SECONDARY_WEIGHT = 1

# English words that a dictionary, a company or a news index will always match. They
# say nothing about the subject, so a page that matches only one of these is not a
# match at all - it is dropped, not merely ranked lower.
GENERIC_ENGLISH = {
    "price", "prices", "news", "download", "report", "reports", "buy", "cheap", "deal",
    "deals", "discount", "coupon", "score", "scores", "job", "jobs", "ticket", "tickets",
    "booking", "time", "clock", "meaning", "definition", "dictionary", "wikipedia",
    "official", "site", "website", "home", "login",
}

# Dictionary and thesaurus sites define words. They never answer what a thing is made
# of, what it costs, or how it works, so they are dropped - unless the question is
# about the word itself.
DEFINITION_DOMAINS = (
    "merriam-webster.", "dictionary.cambridge.", "dictionary.com", "thesaurus.com",
    "collinsdictionary.", "vocabulary.com", "wordreference.", "ldoceonline.",
    "oxfordlearnersdictionaries.", "bab.la", "glosbe.", "almaany.",
)
DEFINITION_WORDS = (
    "معنى", "معني", "كلمة", "كلمه", "مرادف", "تعريف",
    "meaning", "definition", "define", "synonym", "translation", "ترجمة",
)

# Enough relevant results from his own words, and the English rendering is not sent
# at all: one query instead of two, and no chance for a generic English word to win.
SECONDARY_QUERY_NEEDED_BELOW = 3

# Letters and digits in either script, so "خفيفه" and "lightweight" both survive.
_WORD = re.compile(r"[\w\u0600-\u06FF]+", re.UNICODE)
_ARABIC = re.compile(r"[\u0600-\u06FF]")
_ARABIC_PREFIXES = ("ال", "وال", "بال", "كال", "فال", "لل")
_ARABIC_SUFFIXES = ("ها", "هم", "ه", "ات", "ين", "ون", "ية", "يه")


def fold(text: str) -> str:
    """Lowercase, drop diacritics, and fold the letters Arabic spells two ways."""
    cleaned = re.sub(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]", "", str(text or ""))
    return (
        cleaned.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ٱ", "ا")
        .replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
        .lower()
    )


def stem(word: str) -> str:
    """A comparable form: no article, no common suffix, no case."""
    value = fold(word).strip()
    for prefix in _ARABIC_PREFIXES:
        if value.startswith(prefix) and len(value) > len(prefix) + 2:
            value = value[len(prefix):]
            break
    for suffix in _ARABIC_SUFFIXES:
        if value.endswith(suffix) and len(value) > len(suffix) + 2:
            value = value[: -len(suffix)]
            break
    return value


def words_of(text: str) -> list[str]:
    return [match.group(0) for match in _WORD.finditer(str(text or ""))]


def terms_of(text: str, *, limit: int = MAX_TERMS) -> list[str]:
    """The meaningful terms of his sentence, in his words, at most ``limit``.

    Filler and question words go; a word shorter than two characters goes; a repeat
    goes. What is left is what he is asking about.
    """
    kept: list[str] = []
    seen: set[str] = set()
    for word in words_of(text):
        if len(word) < 2:
            continue
        # "و" glued to the front: "وهل" is "and is", "وخفيفه" is "and light".
        candidate = word
        if fold(candidate).startswith("و") and len(candidate) >= 3:
            stripped = candidate[1:]
            if fold(stripped) in _FILLER:
                continue
            candidate = stripped
        if fold(candidate) in _FILLER:
            continue
        word = candidate
        key = stem(word)
        if not key or key in seen:
            continue
        seen.add(key)
        kept.append(word)
        if len(kept) >= limit:
            break
    return kept


def english_for(terms: Sequence[str], *, translator: Callable[[Sequence[str]], str] | None = None) -> str:
    """The same terms in English, from the term map, or from a translator if given."""
    if translator is not None:
        try:
            rendered = translator(terms)
            if rendered and rendered.strip():
                return " ".join(rendered.split())[:MAX_QUERY_CHARS]
        except Exception:  # noqa: BLE001 - a translator that fails must not block a search
            pass
    mapped: list[str] = []
    for term in terms:
        english = TERM_MAP.get(term) or TERM_MAP.get(fold(term)) or TERM_MAP.get(stem(term))
        if english and english not in mapped:
            mapped.append(english)
    return " ".join(mapped)[:MAX_QUERY_CHARS]


@dataclass(frozen=True)
class SearchPlan:
    """What will actually be sent, so the next bad search can be read back."""

    original: str
    terms: tuple[str, ...] = ()
    queries: tuple[tuple[str, str], ...] = ()
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def primary(self) -> str:
        return self.queries[0][1] if self.queries else ""

    @property
    def english_terms(self) -> tuple[str, ...]:
        """The terms that came from the English rendering, not from his own words."""
        primary = {stem(term) for term in self.terms if term}
        extra: list[str] = []
        for _label, query in self.queries[1:]:
            for word in words_of(query):
                if stem(word) not in primary:
                    extra.append(word)
        return tuple(dict.fromkeys(extra))

    @property
    def all_terms(self) -> tuple[str, ...]:
        extra: list[str] = []
        for _, query in self.queries[1:]:
            extra.extend(words_of(query))
        return tuple(dict.fromkeys([*self.terms, *extra]))

    @property
    def arabic(self) -> bool:
        return bool(_ARABIC.search(self.original))

    def line(self, *, arabic: bool = True) -> str:
        """One line naming the queries that ran, for the reply and the log."""
        shown = " | ".join(query for _, query in self.queries if query)
        if not shown:
            return ""
        return f"بحثت بـ: {shown}" if arabic else f"Searched: {shown}"


def build(text: str, *, translator: Callable[[Sequence[str]], str] | None = None) -> SearchPlan:
    """Turn his sentence into the one or two queries that will be sent."""
    original = " ".join(str(text or "").split())
    terms = terms_of(original)
    notes: list[str] = []
    if not terms:
        # Nothing meaningful left: the whole sentence, trimmed, is the best guess.
        fallback = original[:MAX_QUERY_CHARS]
        terms = tuple(words_of(fallback)[:MAX_TERMS])
        notes.append("no terms survived the filler filter; the sentence was sent as written")
    queries: list[tuple[str, str]] = []
    primary = " ".join(terms)[:MAX_QUERY_CHARS]
    if primary:
        queries.append(("his words", primary))
    english = english_for(terms, translator=translator)
    if english and english != primary:
        queries.append(("english", english))
    return SearchPlan(original=original, terms=tuple(terms), queries=tuple(queries), notes=tuple(notes))


def is_concept(text: str, terms: Sequence[str] | None = None) -> bool:
    """True when this reads as a topic to learn, not a thing to buy or a score.

    "ماده تنتج الكهرباء" is a topic: a video explaining it is worth putting first.
    "سعر الدولار" is a price: a video is noise, so videos go last or not at all.
    """
    folded = fold(text)
    if not folded.strip():
        return False
    if any(fold(word) in folded for word in TRANSACTIONAL_WORDS):
        return False
    if any(marker in folded for marker in SITE_MARKERS):
        return False
    kept = list(terms) if terms is not None else terms_of(text)
    return len(kept) >= 1


def score(result: dict[str, object], terms: Iterable[str]) -> int:
    """How many of the query's terms appear in a result's title or snippet."""
    haystack = f"{result.get('title', '')} {result.get('snippet', '')} {result.get('url', '')}"
    folded = fold(haystack)
    stems = {stem(term) for term in terms if term}
    hits = 0
    for term in stems:
        if len(term) < 2:
            continue
        if term in folded:
            hits += 1
    return hits


def score_weighted(
    result: dict[str, object],
    terms: Sequence[str],
    english_terms: Sequence[str] = (),
) -> int:
    """A match on his own words counts for more than a match on the translation.

    ``terms`` are the words he wrote; ``english_terms`` came from the term map. A hit
    on one of his words is worth ``PRIMARY_WEIGHT``, a hit on an English rendering
    ``SECONDARY_WEIGHT``, and a hit on a generic English word alone is worth nothing -
    that is the Merriam-Webster "PRICE" page losing to the Arabic page about the
    dollar.
    """
    haystack = fold(f"{result.get('title', '')} {result.get('snippet', '')} {result.get('url', '')}")
    primary = {stem(term) for term in terms if term}
    secondary = {stem(term) for term in english_terms if term} - primary
    total = 0
    for term in primary:
        if len(term) >= 2 and term in haystack:
            total += PRIMARY_WEIGHT
    for term in secondary:
        if len(term) < 2 or term in GENERIC_ENGLISH:
            continue
        if term in haystack:
            total += SECONDARY_WEIGHT
    return total


def rank(
    results: Iterable[dict[str, object]],
    terms: Sequence[str],
    *,
    minimum: int = 1,
    english_terms: Sequence[str] = (),
) -> list[dict[str, object]]:
    """The results that are about the query, best first. Everything else is dropped.

    A result has to match at least one term of the query, in either language. That is
    a low bar on purpose - one shared word is enough for a real page about a
    technical subject - but it is a bar: a football report shares nothing with a
    question about a lightweight material that produces electricity.

    When ``english_terms`` is given, his own words outrank their English rendering
    and a page that matches only a generic English word is dropped. Without it,
    every term counts once, exactly as before.
    """
    if not any(term for term in terms if len(stem(term)) >= 2):
        # No usable term at all: accepting everything is the one thing not to do.
        return []
    scored: list[tuple[int, int, dict[str, object]]] = []
    for position, result in enumerate(results):
        hits = (
            score_weighted(result, terms, english_terms)
            if english_terms
            else score(result, terms)
        )
        if hits < minimum:
            continue
        scored.append((hits, -position, dict(result)))
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    kept = []
    for hits, _, result in scored:
        result["relevance"] = hits
        kept.append(result)
    return kept


def is_definition_query(text: str) -> bool:
    """True when he is asking about a word, not about a thing."""
    folded = fold(text)
    return any(fold(word) in folded for word in DEFINITION_WORDS)


def drop_definition_sites(
    results: Iterable[dict[str, object]], original: str
) -> list[dict[str, object]]:
    """Drop dictionary pages from an answer about a thing rather than a word."""
    items = [dict(result) for result in results]
    if is_definition_query(original):
        return items
    kept: list[dict[str, object]] = []
    for result in items:
        url = fold(str(result.get("url") or ""))
        if any(domain in url for domain in DEFINITION_DOMAINS):
            continue
        kept.append(result)
    return kept


def order(
    text: str,
    pages: Sequence[dict[str, object]],
    videos: Sequence[dict[str, object]],
    *,
    concept_videos: int = 3,
    transactional_videos: int = 2,
) -> list[dict[str, object]]:
    """The final list: videos first for a topic, last for a price or a score."""
    if is_concept(text):
        return [*videos[:concept_videos], *pages]
    if transactional_videos <= 0:
        return list(pages)
    return [*pages, *videos[:transactional_videos]]


def merge(*batches: Iterable[dict[str, object]]) -> list[dict[str, object]]:
    """Every result once, in the order the batches arrived."""
    seen: set[str] = set()
    merged: list[dict[str, object]] = []
    for batch in batches:
        for result in batch:
            url = str(result.get("url") or "").strip()
            if not url or url in seen:
                continue
            seen.add(url)
            merged.append(dict(result))
    return merged
