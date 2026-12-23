"""His own sentences about the television, placed in code before the model is asked.

Every one of these needs a television word in it - «التلفزيون», «تلفزيوني», "tv",
"television" - so nothing here can steal a request meant for the laptop: "افتح
يوتيوب" is still the PC, and "افتح يوتيوب على التلفزيون" is the TV. That marker is
the whole safety property of this module, and the tests hold it in both directions.

The parser answers with a tool name and its one argument, in the same shape the
command table in :mod:`jarvis.intelligence.router` uses, so the turn it produces
runs through the ordinary dispatcher, tiers, audit rows and reply writer.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from jarvis.desktop.intents import Normalized

TV_STATUS = "tv_status"
TV_POWER = "tv_power"
TV_VOLUME = "tv_volume"
TV_CHANNEL = "tv_channel"
TV_APP = "tv_app"
TV_INPUT = "tv_input"
TV_KEY = "tv_key"
TV_BROWSE = "tv_browse"
TV_PAIR = "tv_pair"
TV_CHECK = "tv_check"

# The words that make a sentence about the television. "شاشة" alone is not here:
# it is his laptop screen in most of his sentences.
TV_MARKER = re.compile(
    r"(?:التلفزيون|التلفزيوني|تلفزيون|التليفزيون|تليفزيون|\btv\b|\btelevision\b|\btelly\b)",
    re.IGNORECASE,
)

# «اربط التلفزيون 192.168.1.20» pairs with the address he gives, so a flaky network
# search cannot stop the one step that needs his hands anyway.
_ADDRESS = r"(?P<host>\d{1,3}(?:\.\d{1,3}){3})"
_PAIR = re.compile(
    r"^\s*(?:اربط|اربطلي|وصل|اوصل|اتصل|اقرن|pair|connect)\s+(?:ب|بـ|مع)?\s*(?:ال)?"
    r"(?:the\s+)?(?:تلفزيون|تليفزيون|tv|television)\b\s*(?:" + _ADDRESS + r")?",
    re.IGNORECASE,
)
_FORGET = re.compile(
    r"^\s*(?:امسح|الغي|شيل)\s+(?:بيانات|ربط|صلاحيه|صلاحية)?\s*(?:ال)?(?:تلفزيون|تليفزيون|tv)\b",
    re.IGNORECASE,
)

_BROWSE = re.compile(
    r"(?:دور|ابحث|بحث|search|look\s+up)\s+(?:علي|على|في|عن|for)?\s*(?P<engine>يوتيوب|youtube)?"
    r"\s*(?:عن|for)?\s+(?P<query>.+?)\s*(?:علي|على|في|on)?\s*(?:ال)?(?:تلفزيون|تليفزيون|tv)\b",
    re.IGNORECASE,
)
_BROWSE_YOUTUBE = re.compile(
    r"(?:افتح|شغل|open)\s+(?:يوتيوب|youtube)\s+(?:و)?(?:ابحث|دور)\s+(?:عن|علي|على)?\s*"
    r"(?P<query>.+?)\s*(?:علي|على|في|on)?\s*(?:ال)?(?:تلفزيون|تليفزيون|tv)\b",
    re.IGNORECASE,
)

_VOLUME_SET = re.compile(
    r"(?:الصوت|صوت|volume)\s*(?:ال)?(?:تلفزيون|تلفزيوني)?\s*(?:علي|على|ل|الى|to|=)?\s*(?P<level>\d{1,3})\b",
    re.IGNORECASE,
)
# A word on its own, never the first letters of a longer Arabic word: "علي" is
# "raise" only when it stands alone, not the start of "عليها".
_BEFORE_WORD = r"(?<![\w\u0621-\u064A])"
_AFTER_WORD = r"(?![\w\u0621-\u064A])"
_VOLUME_WORD = re.compile(
    _BEFORE_WORD + r"(?P<word>علي|زود|ارفع|وطي|قلل|نزل|اكتم|كتم|اسكت|شيل\s+الكتم|الغاء\s+الكتم|"
    r"unmute|mute|volume\s+up|volume\s+down|turn\s+(?:it\s+)?up|turn\s+(?:it\s+)?down)"
    + _AFTER_WORD + r"\s*(?:ال)?(?:صوت|volume)?",
    re.IGNORECASE,
)

_CHANNEL_NUMBER = re.compile(
    r"(?:قناه|قناة|channel)\s*(?:رقم)?\s*(?:ل|الي|إلى|to|=)?\s*(?P<number>\d{1,4})\b",
    re.IGNORECASE,
)
_CHANNEL_STEP = re.compile(
    r"(?:القناه|القناة|channel)\s*(?P<word>اللي\s+بعدها|اللي\s+قبلها|بعدها|قبلها|التالي|السابقه|next|previous)"
    r"|(?P<word2>القناه\s+اللي\s+بعدها|غير\s+للقناه\s+اللي\s+بعدها)",
    re.IGNORECASE,
)
_CHANNEL_BY_NAME = re.compile(
    r"(?:افتح|شغل|روح|غير\s+ل|حول\s+ل)\s*(?:علي|على|ل)?\s*(?:قناه|قناة|channel)\s+"
    r"(?P<name>[^\d\s][^.]*?)\s*(?:علي|على|في|on)?\s*(?:ال)?(?:تلفزيون|تليفزيون|tv)?\s*$",
    re.IGNORECASE,
)

_APP = re.compile(
    r"(?:افتح|شغل|open|launch|start)\s+(?:لي\s+)?(?:ال)?(?:ابليكيشن|تطبيق|app)?\s*"
    r"(?P<app>.+?)\s*(?:علي|على|في|on)\s*(?:ال)?(?:تلفزيون|تليفزيون|tv)\b",
    re.IGNORECASE,
)

_INPUT = re.compile(
    r"(?:(?:حول|خلي|غير|وصّل|وصل|switch|set)\s*(?:ال)?(?:تلفزيون|تلفزيوني)?\s*(?:علي|على|ل|to)?\s*"
    r"(?:مدخل|المدخل|input)?\s*(?P<input>hdmi\s*\d|av\s*\d?|tv|antenna|usb\d?))"
    r"|(?:(?:مدخل|المدخل|input)\s*(?P<input2>hdmi\s*\d|av\s*\d?|tv|antenna|usb\d?))",
    re.IGNORECASE,
)

_KEY = re.compile(
    r"(?:دوس|اضغط|زرار|ضغط|press|hit)\s*(?:علي|على|ال)?\s*(?P<key>"
    r"ok|okay|enter|select|up|down|left|right|back|home|exit|menu|play|pause|stop|"
    r"rewind|fastforward|ff|red|green|yellow|blue|"
    r"اوك|اوكي|موافق|فوق|تحت|شمال|يمين|يسار|رجوع|ارجع|الرئيسيه|الرئيسية|خروج|شغل|وقف|احمر|اخضر|اصفر|ازرق"
    r")\b",
    re.IGNORECASE,
)

_POWER_OFF = re.compile(
    r"(?:اقفل|قفل|اطفي|اطفئ|اطفى|غلق|off|sleep)\s*(?:ال)?(?:تلفزيون|تليفزيون|tv)\b"
    r"|(?:ال)?(?:تلفزيون|تليفزيون|tv)\s*(?:يتقفل|يقفل|يطفي)",
    re.IGNORECASE,
)
_POWER_ON = re.compile(
    r"(?:شغل|افتح|وصّل|وصل|on|wake|turn\s+on)\s*(?:ال)?(?:تلفزيون|تليفزيون|tv)\b"
    r"|(?:ال)?(?:تلفزيون|تلفزيوني)\s*(?:شغله|افتحه|شغّل)",
    re.IGNORECASE,
)
_CHECK = re.compile(
    r"(?:اتاكد|اتأكد|تشيك|افحص|جرب|check|diagnose)\s*(?:من|علي|على|في|with)?\s*"
    r"(?:ال)?(?:اتصال\s+ب)?(?:ال)?(?:تلفزيون|تليفزيون|tv)\b"
    r"|(?:ال)?(?:تلفزيون|تليفزيون|tv)\s*(?:مش\s+راضي\s+يتوصل|مش\s+متوصل|مش\s+بيتوصل|مش\s+لاقيه)",
    re.IGNORECASE,
)
_STATUS = re.compile(
    r"(?:حاله|حالة|اخبار|status|state)\s*(?:ال)?(?:تلفزيون|تليفزيون|tv)"
    r"|(?:ال)?(?:تلفزيون|تليفزيون|tv)\s*(?:شغال|فاتح|مقفول|قافل|علي\s+ايه|على\s+إيه|فين|كام|صوته)"
    r"|(?:ال)?(?:تلفزيون|تليفزيون|tv)\s*(?:status|on\?)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class TvIntent:
    """One television request, already reduced to a tool and its argument."""

    tool: str
    argument: str = ""
    text: str = ""
    matched: str = ""

    def turn(self) -> dict[str, object]:
        return {"tool": self.tool, "tool_argument": self.argument, "text": self.text}


def _is_tv(text: str) -> bool:
    return TV_MARKER.search(text) is not None


def _clean(value: str) -> str:
    return " ".join(str(value or "").strip(" .،,؟?!").split())


def parse(text: str) -> TvIntent | None:
    """The television request in this sentence, or None when it is not about the TV."""
    original = str(text or "").strip()
    if not original or not _is_tv(original):
        return None
    normalized = Normalized(original)
    flat = normalized.text

    match = _PAIR.search(flat)
    if match:
        address = (match.groupdict().get("host") or "").strip()
        return TvIntent(TV_PAIR, address, matched="pair" if address else "pair_search")
    if _FORGET.search(flat):
        return TvIntent(TV_PAIR, "forget", matched="forget")

    match = _BROWSE_YOUTUBE.search(flat) or _BROWSE.search(flat)
    if match:
        engine = "youtube" if "youtube" in match.group(0).lower() or "يوتيوب" in match.group(0) else "google"
        query = _clean(normalized.group(match, "query"))
        if query:
            return TvIntent(TV_BROWSE, f"{engine}: {query}", text=query, matched="browse")

    match = _VOLUME_SET.search(flat)
    if match and _is_tv(flat):
        level = match.group("level")
        if level.isdigit():
            return TvIntent(TV_VOLUME, level, matched="volume")

    match = _CHANNEL_NUMBER.search(flat)
    if match:
        return TvIntent(TV_CHANNEL, match.group("number"), matched="channel")

    match = _CHANNEL_STEP.search(flat)
    if match:
        word = (match.groupdict().get("word") or match.groupdict().get("word2") or "").lower()
        up = "بعدها" in word or "التالي" in word or "next" in word
        return TvIntent(TV_CHANNEL, "up" if up else "down", matched="channel_step")

    match = _INPUT.search(flat)
    if match:
        value = match.groupdict().get("input") or match.groupdict().get("input2") or ""
        return TvIntent(TV_INPUT, _clean(value).replace(" ", "").upper(), matched="input")

    match = _CHANNEL_BY_NAME.search(flat)
    if match:
        name = _clean(normalized.group(match, "name"))
        if name and name not in {"التلفزيون", "تلفزيون", "tv"}:
            return TvIntent(TV_CHANNEL, name, matched="channel_name")

    match = _APP.search(flat)
    if match:
        app = _clean(normalized.group(match, "app"))
        # "افتح الصوت على التلفزيون" is not an app; the volume rules above own that.
        if app and app not in {"الصوت", "صوت", "volume", "القناه", "القناة", "channel"}:
            return TvIntent(TV_APP, app, matched="app")

    match = _KEY.search(flat)
    if match:
        return TvIntent(TV_KEY, _clean(match.group("key")), matched="key")

    if _POWER_OFF.search(flat):
        return TvIntent(TV_POWER, "off", matched="power_off")
    if _POWER_ON.search(flat):
        return TvIntent(TV_POWER, "on", matched="power_on")

    match = _VOLUME_WORD.search(flat)
    # "علي" and "وطي" are the sound only when the sentence is about the sound: the
    # same words appear in "علي التلفزيون", which is not a volume change at all.
    if match and ("صوت" in flat or "volume" in flat or match.group("word").lower() in
                  {"اكتم", "كتم", "اسكت", "mute", "unmute", "شيل الكتم", "الغاء الكتم"}):
        word = match.group("word").lower()
        if "كتم" in word or "اسكت" in word or word == "mute":
            return TvIntent(TV_VOLUME, "mute", matched="mute")
        if "شيل" in word or "الغاء" in word:
            return TvIntent(TV_VOLUME, "unmute", matched="unmute")
        if word in {"علي", "علّي", "زود", "ارفع"} or "up" in word:
            return TvIntent(TV_VOLUME, "up", matched="volume_up")
        return TvIntent(TV_VOLUME, "down", matched="volume_down")

    if _CHECK.search(flat):
        return TvIntent(TV_CHECK, "", matched="check")

    if _STATUS.search(flat):
        return TvIntent(TV_STATUS, "", matched="status")

    # The sentence names the television and none of the rules above: let the model
    # read it rather than guessing at a command here.
    return None
