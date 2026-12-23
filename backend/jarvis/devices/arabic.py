"""Arabic word matching for device routing: «بالتلفون» is «تلفون».

The routing bug is not the verb. It is the article and the preposition glued to the
front of the device word: he says «اربط بالتلفون», «وصل الموبايل», «شغّل يوتيوب على
التلفزيون». A term list that matches whole tokens sees «بالتلفون» and finds nothing,
so the sentence falls through to the model and the model picks the device it saw
paired last time - the TV.

This module answers two questions and nothing else:

    device_of(sentence)          -> "phone" | "tv" | None
    nearest_to_verb(sentence)    -> the device named closest to the verb

It never calls a device, never guesses, and when a sentence names both devices it
says so instead of picking silently.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Sequence

PHONE_TERMS: tuple[str, ...] = (
    "تلفون",
    "تليفون",
    "هاتف",
    "هواتف",
    "موبايل",
    "موبايلات",
    "جوال",
    "جوالات",
    "فون",
    "اندرويد",
    "أندرويد",
    "phone",
    "android",
    "mobile",
    "realme",
    "ريلمي",
    "شاومي",
    "xiaomi",
    "سامسونج",
    "samsung",
    "redmi",
    "ريدمي",
    "بوكو",
    "poco",
    "oppo",
    "اوبو",
    "infinix",
    "انفينكس",
    "oneplus",
    "ون بلس",
    "هواوي",
    "huawei",
)

TV_TERMS: tuple[str, ...] = (
    "تلفزيون",
    "تليفزيون",
    "tv",
    "television",
    "lg",
    "ال جي",
    "ريموت",
    "remot",
    "قناه",
    "قناة",
    "قنوات",
    "webos",
)

# «الشاشة» is not always the TV: «خلي الشاشة متقفلش» is the phone's own screen. It counts
# as the TV only when the sentence names no phone at all.
WEAK_TV_TERMS: tuple[str, ...] = ("شاشه", "شاشة")

PAIRING_VERBS: tuple[str, ...] = (
    "اربط",
    "ربط",
    "وصل",
    "اوصل",
    "أوصل",
    "اتصل",
    "connect",
    "pair",
)

# Prefixes that Arabic glues to a word: the article, and the prepositions that can
# sit in front of it. Longest first so «بال» is tried before «ب».
_PREFIXES: tuple[str, ...] = (
    "وبال",
    "وكال",
    "وفال",
    "بال",
    "كال",
    "فال",
    "وال",
    "لل",
    "ال",
    "و",
    "ب",
    "ل",
    "ف",
    "ك",
)

_SUFFIXES: tuple[str, ...] = ("ات", "ين", "ها", "هم", "ه", "ي")

_DIACRITICS = re.compile(r"[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06dc\u06df-\u06e8\u06ea-\u06ed\u0640]")
_LETTER = re.compile(r"[^0-9a-z\u0621-\u063a\u0641-\u064a\u0671-\u06d3]+", re.UNICODE)
_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

# Arabic letter folding. Both directions matter: he types ة/ه and ى/ي interchangeably.
_FOLD = str.maketrans(
    {
        "أ": "ا",
        "إ": "ا",
        "آ": "ا",
        "ٱ": "ا",
        "ى": "ي",
        "ئ": "ي",
        "ؤ": "و",
        "ة": "ه",
    }
)


def normalize(text: str) -> str:
    """Fold a sentence down to the letters that actually distinguish words."""
    if not text:
        return ""
    lowered = text.translate(_ARABIC_DIGITS).lower()
    without_marks = _DIACRITICS.sub("", lowered)
    folded = without_marks.translate(_FOLD)
    return _LETTER.sub(" ", folded).strip()


def tokens(text: str) -> list[str]:
    return normalize(text).split()


def _stems(token: str) -> list[str]:
    """The token, then the token with one or two glued prefixes removed."""
    forms = [token]
    for prefix in _PREFIXES:
        if token.startswith(prefix) and len(token) - len(prefix) >= 3:
            stripped = token[len(prefix) :]
            forms.append(stripped)
            for second in _PREFIXES:
                if stripped.startswith(second) and len(stripped) - len(second) >= 3:
                    forms.append(stripped[len(second) :])
            break
    return forms


def _variants(token: str) -> list[str]:
    """Every form a term list should be compared against, stems plus plurals."""
    variants: list[str] = []
    for stem in _stems(token):
        variants.append(stem)
        for suffix in _SUFFIXES:
            if stem.endswith(suffix) and len(stem) - len(suffix) >= 3:
                variants.append(stem[: -len(suffix)])
    return variants


def variants(token: str) -> list[str]:
    """Public form of the prefix/suffix folding, for other Arabic name matchers."""
    return _variants(token)


def _term_set(terms: Iterable[str]) -> set[str]:
    return {normalize(term) for term in terms if normalize(term)}


@dataclass(frozen=True)
class Match:
    device: str  # phone | tv
    term: str  # the term that matched, as it appears in the list
    index: int  # token position in the sentence
    token: str  # the word he actually wrote

    def public(self) -> dict[str, object]:
        return {"device": self.device, "term": self.term, "index": self.index, "token": self.token}


def find_matches(
    text: str,
    terms: Iterable[str],
    device: str,
) -> list[Match]:
    """Every place a device term appears, after prefix and suffix folding."""
    table = {normalize(term): term for term in terms if normalize(term)}
    found: list[Match] = []
    for index, token in enumerate(tokens(text)):
        for variant in _variants(token):
            term = table.get(variant)
            if term is not None:
                found.append(Match(device=device, term=term, index=index, token=token))
                break
    return found


def device_of(
    text: str,
    phone_terms: Sequence[str] = PHONE_TERMS,
    tv_terms: Sequence[str] = TV_TERMS,
) -> tuple[str | None, list[Match]]:
    """Which device this sentence names, and every match that decided it.

    None means the sentence names neither: «افتح يوتيوب» is the laptop, and the
    caller must not invent a device for it.
    """
    phone = find_matches(text, phone_terms, "phone")
    tv = find_matches(text, tv_terms, "tv")
    weak = find_matches(text, WEAK_TV_TERMS, "tv")

    if phone and tv:
        return "both", sorted(phone + tv, key=lambda m: m.index)
    if phone:
        # «التلفون» beats «الشاشة»: the screen he means is the one in his hand.
        return "phone", phone
    if tv:
        return "tv", tv
    if weak:
        return "tv", weak
    return None, []


def verb_index(
    text: str,
    verbs: Sequence[str] = PAIRING_VERBS,
) -> int | None:
    """Where the pairing verb sits, so the device attached to it can win a tie."""
    matches = find_matches(text, verbs, "verb")
    return matches[0].index if matches else None


def nearest_to_verb(
    text: str,
    verbs: Sequence[str] = PAIRING_VERBS,
    phone_terms: Sequence[str] = PHONE_TERMS,
    tv_terms: Sequence[str] = TV_TERMS,
) -> str | None:
    """The device whose name sits closest to the verb.

    «اربط الموبايل على التلفزيون» is the phone: that is the device he attached the
    verb to. The TV is only where it should end up.
    """
    status, matches = device_of(text, phone_terms, tv_terms)
    if status in (None, "phone", "tv"):
        return status
    anchor = verb_index(text, verbs)
    if anchor is None:
        return None
    return min(matches, key=lambda m: (abs(m.index - anchor), m.index)).device


def describe_device(device: str | None) -> str:
    """The name used in sentences, so an error can say التلفون and mean it."""
    return {"phone": "التلفون", "tv": "التلفزيون", "both": "التلفون والتلفزيون"}.get(
        device or "", "الجهاز"
    )
