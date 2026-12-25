"""His own sentences about the phone, placed in code before the model is asked.

As with the television, every rule needs a phone word in the sentence - «الموبايل»,
«تليفون», «فون», "phone", "android" - so "افتح واتساب" is still the laptop and
"افتح واتساب على الموبايل" is the phone. The parser answers with the tool name and
its one argument, in the same shape the command table uses, so the turn it builds
runs through the ordinary dispatcher, tiers, audit rows and reply writer.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from jarvis.android.adb import normalise_key
from jarvis.devices.arabic import device_of
from jarvis.desktop.intents import Normalized

ANDROID_STATUS = "android_status"
ANDROID_PAIR = "android_pair"
ANDROID_CONNECT = "android_connect"
ANDROID_APP = "android_app"
ANDROID_INPUT = "android_input"
ANDROID_SCREENSHOT = "android_screenshot"
ANDROID_READ = "android_read"
ANDROID_APP_MANAGE = "android_app_manage"
ANDROID_SETTINGS = "android_settings"
ANDROID_BROWSER = "android_browser"
ANDROID_DIAL = "android_dial"
ANDROID_WHATSAPP = "android_whatsapp"
ANDROID_FILES = "android_files"
ANDROID_RECORD = "android_record"
ANDROID_CLIPBOARD = "android_clipboard"
ANDROID_STAY_AWAKE = "android_stay_awake"
ANDROID_DOZE_WHITELIST = "android_doze_whitelist"
ANDROID_SCREEN_TIMEOUT = "android_screen_timeout"
ANDROID_SEARCH = "android_search"
ANDROID_OPEN_URL = "android_open_url"

# The words that make a sentence about the phone. «تلفون» without the ي and «هاتف»
# and «جوال» are here because he says all three, and a marker that misses one sends
# the sentence to the model - which is how «اربط بالتلفون» reached the television.
PHONE_MARKER = re.compile(
    r"(?:الموبايل|موبايل|الموبايلات|التليفون|تليفون|تلفون|التلفون|الهاتف|هاتف|"
    r"الجوال|جوال|الفون|فون|phone|android|اندرويد|أندرويد|ريلمي|realme|سامسونج|"
    r"samsung|شاومي|xiaomi|redmi|بوكو|poco)",
    re.IGNORECASE,
)

_PAIR = re.compile(
    r"(?:اربط|اربطلي|اقرن|pair)\s*(?:ب|بـ|مع)?\s*(?:ال)?(?:موبايل|تليفون|تلفون|هاتف|جوال|فون|phone|android)"
    r"(?:\s+(?P<host>\d{1,3}(?:\.\d{1,3}){3})\s+(?P<port>\d{2,5})\s+(?P<code>\d{6}))?",
    re.IGNORECASE,
)
_CONNECT = re.compile(
    r"(?:وصل|اوصل|اتوصل|اتصل|connect)\s*(?:ال)?(?:موبايل|تليفون|تلفون|هاتف|جوال|فون|phone|android)\s*"
    r"(?:علي|على|في|ب|علي\s+بورت|port)?\s*(?P<port>\d{2,5})",
    re.IGNORECASE,
)
_STATUS = re.compile(
    r"(?:حاله|حالة|status|اخبار)\s*(?:ال)?(?:موبايل|تليفون|تلفون|هاتف|جوال|فون|phone|android)"
    r"|(?:ال)?(?:موبايل|تليفون|phone)\s*(?:متوصل|موصول|واصل|شغال|فين|موجود|connected)",
    re.IGNORECASE,
)
_SCREENSHOT = re.compile(
    r"(?:سكرين\s*شوت|سكرينشوت|screenshot|صور|صوره|صورة|صوّر|صورلي|خد\s+صوره|خد\s+صورة)"
    r".*?(?:ال)?(?:موبايل|تليفون|فون|phone)",
    re.IGNORECASE,
)
_BATTERY = re.compile(
    r"(?:البطاريه|البطارية|الشحن|battery).*?(?:ال)?(?:موبايل|تليفون|فون|phone)"
    r"|(?:ال)?(?:موبايل|تليفون|phone).*?(?:البطاريه|البطارية|الشحن|battery)",
    re.IGNORECASE,
)
_NOTIFICATIONS = re.compile(
    r"(?:الاشعارات|الإشعارات|اشعارات|notifications).*?(?:ال)?(?:موبايل|تليفون|فون|phone)"
    r"|(?:ال)?(?:موبايل|تليفون|phone).*?(?:الاشعارات|الإشعارات|notifications)",
    re.IGNORECASE,
)
_APP = re.compile(
    r"(?:افتح|شغل|open|launch)\s+(?:لي\s+)?(?:ال)?(?:تطبيق|ابليكيشن|app)?\s*"
    r"(?P<app>.+?)\s*(?:علي|على|في|on)\s*(?:ال)?(?:موبايل|تليفون|تلفون|هاتف|جوال|فون|phone|android)",
    re.IGNORECASE,
)
_TYPE = re.compile(
    r"(?:اكتب|type)\s*(?:علي|على|في|علي\s+ال)?\s*(?:ال)?(?:موبايل|تليفون|فون|phone)?\s*"
    r"(?:[:：]\s*)?(?P<text>.+?)\s*(?:علي|على|في|on)?\s*(?:ال)?(?:موبايل|تليفون|فون|phone)?\s*$",
    re.IGNORECASE,
)
_TAP = re.compile(
    r"(?:دوس|اضغط|كليك|tap|click)\s*(?:علي|على|في|at)?\s*(?:ال)?(?:موبايل|تليفون|فون|phone)?\s*"
    r"(?:علي|على|في|at|عند)?\s*(?P<coords>\d{1,4}\s+\d{1,4})",
    re.IGNORECASE,
)
_SWIPE = re.compile(
    r"(?:اسحب|سحب|swipe)\s*(?:علي|على|في)?\s*(?:ال)?(?:موبايل|تليفون|فون|phone)?\s*"
    r"(?:من)?\s*(?P<coords>\d{1,4}\s+\d{1,4}(?:\s+\d{1,4}\s+\d{1,4})(?:\s+\d{2,5})?)",
    re.IGNORECASE,
)
_MEDIA = re.compile(
    r"(?P<verb>شغل|وقف|بطل|play|pause|stop)\s*(?:ال)?(?:موسيقي|موسيقى|اغنيه|أغنية|فيديو|music|song|video)"
    r"|(?:ال)?(?:موسيقي|موسيقى|الاغنيه|الأغنية)\s*(?P<verb2>اللي\s+بعدها|اللي\s+قبلها)",
    re.IGNORECASE,
)
_KEY = re.compile(
    r"(?:دوس|اضغط|press)?\s*(?:زرار|key)?\s*(?:ال)?(?P<key>رجوع|ارجع|back|الرئيسيه|الرئيسية|هوم|home|"
    r"اقفل|قفل|lock|قايمه|قائمة|recents|انتر|enter|التالي|next|السابق|previous)",
    re.IGNORECASE,
)


# The wider surface, in the order it is checked. Each row is a sentence shape, the
# tool it maps to, and how to build that tool's argument from the match. They all
# still need the phone word in the sentence, which is checked before this table.
_WIDE: tuple[tuple[re.Pattern[str], str, str], ...] = (
    # He asked to change the battery settings and was answered with the battery
    # level, because reading was the only phone tool there was. These come before
    # the reading rule, so "غير إعدادات البطارية" can never be read as a question.
    (re.compile(
        r"(?:غير|غيّر|عدل|عدّل|اظبط|اضبط|ظبط)\s+(?:ال)?(?:اعدادات|إعدادات|setting|settings)?\s*"
        r"(?:ال)?(?:بطاريه|بطارية|battery)"
        r"|(?:خلي|خلى|سيب)\s+(?:ال)?(?:شاشه|شاشة)\s*(?:ال)?(?:موبايل|تليفون|فون|phone)?\s*"
        r"(?:مش\s*)?(?:تقفل|بتقفل|تنام|تطفي|بتطفي)",
        re.IGNORECASE), ANDROID_STAY_AWAKE, "keep"),
    (re.compile(r"(?:مهله|مهلة|مدة|مده|timeout)\s*(?:ال)?(?:شاشه|شاشة)\s*(?P<x>\d{1,2})",
                re.IGNORECASE), ANDROID_SCREEN_TIMEOUT, "{x}"),
    (re.compile(r"(?:شيل|اخرج)\s+(?P<x>[A-Za-z][\w.]*)\s+(?:من|from)\s*(?:ال)?doze",
                re.IGNORECASE), ANDROID_DOZE_WHITELIST, "{x}"),
    (re.compile(r"(?:افتح|open)\s+(?:ال)?(?:رابط|لينك|link|url)\s+(?P<x>https?://\S+)",
                re.IGNORECASE), ANDROID_OPEN_URL, "{x}"),
    (re.compile(r"(?:افتح\s+)?(?:ال)?(?:بحث|بحث|google)\s*(?:و)?\s*(?:اكتب|دور|ابحث|search)\s*"
                r"(?:عن|علي|على|for)?\s*(?P<x>.+?)\s*"
                r"(?:علي|على|في|on)?\s*(?:ال)?(?:موبايل|تليفون|تلفون|فون|phone)\s*$",
                re.IGNORECASE), ANDROID_SEARCH, "{x}"),
    (re.compile(r"(?:دور|ابحث|search)\s+(?:علي|على|عن|for)?\s*(?P<x>.+?)\s*"
                r"(?:في|علي|على|in)?\s*(?:ال)?(?:موبايل|تليفون|فون|phone)\s*$",
                re.IGNORECASE), ANDROID_SEARCH, "{x}"),
    (re.compile(r"(?:سطب|نصب|install)\s+(?P<x>\S+\.apk)", re.IGNORECASE),
     ANDROID_APP_MANAGE, "install {x}"),
    (re.compile(r"(?:شيل|امسح|uninstall)\s+(?:تطبيق\s+)?(?P<x>[^\s]+)\s+"
                r"(?:من|off)\s*(?:ال)?(?:موبايل|تليفون|فون|phone)", re.IGNORECASE),
     ANDROID_APP_MANAGE, "uninstall {x}"),
    (re.compile(r"(?:اقفل|اوقف|force[- ]?stop)\s+(?P<x>[^\s]+)\s+"
                r"(?:علي|على|في|on)\s*(?:ال)?(?:موبايل|تليفون|فون|phone)", re.IGNORECASE),
     ANDROID_APP_MANAGE, "stop {x}"),
    (re.compile(r"(?:التطبيقات|تطبيقات)\s*(?:ال)?(?:مسطبه|مسطبة)?\s*(?:علي|على|في)?\s*"
                r"(?:ال)?(?:موبايل|تليفون|فون|phone)", re.IGNORECASE), ANDROID_APP_MANAGE, "list"),
    (re.compile(r"(?:السطوع|النور|brightness)\s*(?:في|علي|على|of)?\s*(?:ال)?"
                r"(?:موبايل|تليفون|فون|phone)?\s*(?P<x>\d{1,3}|auto|تلقائي)", re.IGNORECASE),
     ANDROID_SETTINGS, "brightness {x}"),
    (re.compile(r"(?:صوت|volume)\s*(?:ال)?(?:موبايل|تليفون|فون|phone)\s*"
                r"(?P<x>\d{1,2})", re.IGNORECASE), ANDROID_SETTINGS, "volume music {x}"),
    (re.compile(r"(?:رنين|ringer)\s*(?:ال)?(?:موبايل|تليفون|فون|phone)?\s*"
                r"(?P<x>عادي|اهتزاز|صامت|normal|vibrate|silent)", re.IGNORECASE),
     ANDROID_SETTINGS, "ringer {x}"),
    (re.compile(r"(?:خلي\s+)?(?:ال)?(?:موبايل|تليفون|فون|phone)\s*"
                r"(?P<x>صامت|علي\s+الاهتزاز|اهتزاز)", re.IGNORECASE),
     ANDROID_SETTINGS, "ringer {x}"),
    (re.compile(r"(?:افتح|open)\s*(?:شاشه|شاشة|اعدادات|إعدادات|settings)\s*"
                r"(?P<x>الواي\s*فاي|wifi|البلوتوث|bluetooth|الشاشه|الشاشة|display|الصوت|sound|"
                r"التطبيقات|apps|المساحه|storage)?\s*(?:في|علي|على|on)?\s*"
                r"(?:ال)?(?:موبايل|تليفون|فون|phone)", re.IGNORECASE), ANDROID_SETTINGS, "open {x}"),
    (re.compile(r"(?P<on>شغل|افتح|اقفل|اوقف|on|off)?\s*(?:ال)?"
                r"(?P<radio>واي\s*فاي|wifi|بلوتوث|bluetooth|وضع\s+الطيران|airplane)\s*"
                r"(?:في|علي|على|in|on)?\s*(?:ال)?(?:موبايل|تليفون|فون|phone)",
                re.IGNORECASE), ANDROID_SETTINGS, ""),
    (re.compile(r"(?:افتح\s+)?(?:ال)?(?:بحث|بحث|google)\s*(?:و)?\s*(?:اكتب|دور|ابحث|search)\s*"
                r"(?:عن|علي|على|for)?\s*(?P<x>.+?)\s*"
                r"(?:علي|على|في|on)?\s*(?:ال)?(?:موبايل|تليفون|تلفون|فون|phone)\s*$",
                re.IGNORECASE), ANDROID_SEARCH, "{x}"),
    (re.compile(r"(?:دور|ابحث|search)\s+(?:علي|على|عن|for)?\s*(?P<x>.+?)\s*"
                r"(?:في|علي|على|in)?\s*(?:متصفح|browser)\s*(?:ال)?"
                r"(?:موبايل|تليفون|فون|phone)", re.IGNORECASE), ANDROID_BROWSER, "{x}"),
    (re.compile(r"(?:اطلب|اتصل|dial)\s*(?:رقم|number)?\s*(?P<x>[\d+*#]{3,})", re.IGNORECASE),
     ANDROID_DIAL, "{x}"),
    (re.compile(r"(?:رقم|number)\s*(?P<x>[\d+*#]{3,})", re.IGNORECASE), ANDROID_DIAL, "{x}"),
    (re.compile(r"(?:ابعت|send)\s*(?:واتساب|whatsapp)\s*(?:ل|لـ|to)\s*(?P<who>[^:]+)"
                r"\s*:\s*(?P<msg>.+?)\s*(?:من|from)\s*(?:ال)?(?:موبايل|تليفون|فون|phone)",
                re.IGNORECASE), ANDROID_WHATSAPP, ""),
    (re.compile(r"(?:افتح|open)\s*(?:شات\s*)?(?:واتساب|whatsapp)\s*(?:ل|لـ|with)?\s*"
                r"(?P<who>[^\s]+)\s*(?:من|from)\s*(?:ال)?(?:موبايل|تليفون|فون|phone)",
                re.IGNORECASE), ANDROID_WHATSAPP, ""),
    (re.compile(r"(?:انقل|push)\s+(?:ملف\s+)?(?P<x>\S+)\s*(?:ل|لـ|لل|to)\s*"
                r"(?:ال)?(?:موبايل|تليفون|فون|phone)", re.IGNORECASE), ANDROID_FILES, "push {x}"),
    (re.compile(r"(?:نزل|pull)\s+(?:ملف\s+|صوره\s+|صورة\s+)?(?P<x>/\S+)\s*"
                r"(?:من|from)\s*(?:ال)?(?:موبايل|تليفون|فون|phone)", re.IGNORECASE),
     ANDROID_FILES, "pull {x}"),
    (re.compile(r"(?:ملفات|صور)\s*(?:ال)?(?:موبايل|تليفون|فون|phone)", re.IGNORECASE),
     ANDROID_FILES, "list"),
    (re.compile(r"(?:وقف|اقفل|stop)\s*(?:ال)?تسجيل\s*(?:ال)?(?:موبايل|تليفون|فون|phone)?",
                re.IGNORECASE), ANDROID_RECORD, "stop"),
    (re.compile(r"(?:سجل|record)\s*(?:فيديو\s*)?(?:شاشه|شاشة)?\s*(?:ال)?"
                r"(?:موبايل|تليفون|فون|phone)?\s*(?P<x>\d{1,3})?", re.IGNORECASE),
     ANDROID_RECORD, "start"),
    (re.compile(r"(?:حط|اكتب|write)\s*(?:في\s*)?(?:ال)?(?:كليبورد|clipboard)\s*"
                r"(?:ال)?(?:موبايل|تليفون|فون|phone)?\s*:?\s*(?P<x>.+)", re.IGNORECASE),
     ANDROID_CLIPBOARD, "write {x}"),
    (re.compile(r"(?:ال)?(?:كليبورد|clipboard)\s*(?:ال)?(?:موبايل|تليفون|فون|phone)",
                re.IGNORECASE), ANDROID_CLIPBOARD, "read"),
    (re.compile(r"(?:مساحه|مساحة|storage|المساحه|المساحة)[^.]*?"
                r"(?:ال)?(?:موبايل|تليفون|فون|phone)"
                r"|(?:ال)?(?:موبايل|تليفون|فون|phone)[^.]*?(?:مساحه|مساحة|storage)",
                re.IGNORECASE), ANDROID_READ, "storage"),
)


@dataclass(frozen=True)
class PhoneIntent:
    tool: str
    argument: str = ""
    text: str = ""
    matched: str = ""

    def turn(self) -> dict[str, object]:
        return {"tool": self.tool, "tool_argument": self.argument, "text": self.text}


# A radio, a settings screen or the clipboard is not an app name. These words own
# their own rules below, and without this list "اقفل البلوتوث في الموبايل" would be
# a force-stop of an app called "البلوتوث".
_NOT_AN_APP: tuple[str, ...] = (
    "واي فاي", "الواي فاي", "wifi", "wi-fi", "بلوتوث", "البلوتوث", "bluetooth", "bt",
    "وضع الطيران", "الطيران", "airplane", "كليبورد", "الليبورد", "clipboard",
    "الموسيقي", "الموسيقى", "موسيقى", "الاغنيه", "الأغنية", "music",
)
_SETTINGS_HEAD: tuple[str, ...] = ("شاشه", "شاشة", "اعدادات", "إعدادات", "settings")
_SEARCH_WORDS: tuple[str, ...] = ("بحث", "ابحث", "دور", "صور", "صوره", "صورة", "هات")
_LINK_WORDS: tuple[str, ...] = ("رابط", "لينك", "link", "url", "http")

# The tail of "دور على كذا وهات صوره" is not part of the topic.
_QUERY_TAIL = re.compile(
    r"\s*(?:و\s*)?(?:هات|جيب|وريني|و?افتحها|و?افتحه|صورلي|و?صور|و?صوره|و?صورة)\b.*$",
    re.IGNORECASE,
)
_KIND_WORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("images", ("صور", "صوره", "صورة", "images", "image")),
    ("youtube", ("يوتيوب", "youtube", "فيديو")),
    ("maps", ("خرايط", "خرائط", "maps")),
    ("play", ("بلاي ستور", "play store")),
)


def _search_argument(value: str) -> str:
    """`images بلانت سيل` - the kind first, then the words he said."""
    text = _clean(value)
    kind = "web"
    for name, words in _KIND_WORDS:
        if any(word in text for word in words):
            kind = name
            break
    topic = _QUERY_TAIL.sub("", text)
    topic = re.sub(r"^(?:ال)?(?:صوره|صورة|صور|فيديو|نتايج|نتائج)\s+", "", topic).strip()
    return f"{kind} {topic}".strip()


def _is_phone(text: str) -> bool:
    """The word decides, and the folded word list is the source of truth for it."""
    if PHONE_MARKER.search(text) is not None:
        return True
    status, _matches = device_of(text)
    return status in ("phone", "both")


def _clean(value: str) -> str:
    return " ".join(str(value or "").strip(" .،,؟?!:").split())


def parse(text: str) -> PhoneIntent | None:
    """The phone request in this sentence, or None when it is not about the phone."""
    original = str(text or "").strip()
    if not original or not _is_phone(original):
        return None
    normalized = Normalized(original)
    flat = normalized.text

    match = _PAIR.search(flat)
    if match:
        host = match.groupdict().get("host") or ""
        port = match.groupdict().get("port") or ""
        code = match.groupdict().get("code") or ""
        if host and port and code:
            return PhoneIntent(ANDROID_PAIR, f"{host} {port} {code}", matched="pair")
        return PhoneIntent(ANDROID_PAIR, "", matched="pair")

    match = _APP.search(flat)
    if match:
        app = _clean(normalized.group(match, "app"))
        # A radio, a settings screen or the clipboard is not an app name: the rules
        # below own those words, and this one would otherwise open a "واي فاي" app.
        head = app.split(" ")[0] if app else ""
        # A search sentence is not an app name: "افتح البحث واكتب بلانت سيل" would
        # otherwise open an app called "البحث واكتب بلانت سيل".
        looks_like_search = (
            any(word in app for word in _SEARCH_WORDS)
            or any(word in app for word in _LINK_WORDS)
            or len(app.split()) > 6
        )
        if (app and app not in _NOT_AN_APP and head not in _SETTINGS_HEAD
                and not looks_like_search):
            return PhoneIntent(ANDROID_APP, app, matched="app")

    for pattern, tool, template in _WIDE:
        match = pattern.search(flat)
        if match is None:
            continue
        if tool == ANDROID_APP_MANAGE and template.startswith("stop"):
            named = _clean(normalized.group(match, "x"))
            if named in _NOT_AN_APP:
                # "اقفل البلوتوث" is the radio rule's, not an app called البلوتوث.
                continue
        if tool == ANDROID_SETTINGS and template == "":
            # The radios: the verb in his sentence is the state, the radio the name.
            said = _clean(normalized.group(match, "radio")).replace(" ", "_")
            radio = {"واي_فاي": "wifi", "بلوتوث": "bluetooth", "وضع_الطيران": "airplane"}.get(
                said, said.lower())
            verb = _clean(normalized.group(match, "on")).lower()
            state = "off" if verb in {"اقفل", "اوقف", "off"} else "on"
            return PhoneIntent(ANDROID_SETTINGS, f"{radio} {state}", matched="radio")
        if tool == ANDROID_WHATSAPP:
            who = _clean(normalized.group(match, "who"))
            message = _clean(normalized.group(match, "msg")) if "msg" in match.groupdict() else ""
            return PhoneIntent(ANDROID_WHATSAPP, who, text=message, matched="whatsapp")
        if tool == ANDROID_SEARCH:
            if "متصفح" in flat or "browser" in flat:
                # "دور ... في متصفح الموبايل" is the browser rule's sentence, and the
                # browser capability already does search-and-show.
                continue
            value = _clean(normalized.group(match, "x"))
            if not value:
                continue
            return PhoneIntent(ANDROID_SEARCH, _search_argument(value), matched="search")
        if tool == ANDROID_DOZE_WHITELIST:
            value = _clean(normalized.group(match, "x"))
            return PhoneIntent(ANDROID_DOZE_WHITELIST, value, matched="doze")
        if tool == ANDROID_CLIPBOARD and template.startswith("write"):
            words = _clean(normalized.group(match, "x"))
            return PhoneIntent(ANDROID_CLIPBOARD, "write", text=words, matched="clipboard")
        if tool == ANDROID_SETTINGS and template.startswith("open"):
            # The screen name is optional: "افتح اعدادات الموبايل" opens Settings
            # itself, and a named one opens its own activity.
            screen = _clean(normalized.group(match, "x")) if "x" in match.groupdict() else ""
            return PhoneIntent(ANDROID_SETTINGS, f"open {screen}".strip(), matched="settings")
        if "{x}" in template:
            value = _clean(normalized.group(match, "x"))
            if not value:
                continue
            return PhoneIntent(tool, template.replace("{x}", value), matched=tool)
        return PhoneIntent(tool, template, matched=tool)

    match = _CONNECT.search(flat)
    if match:
        return PhoneIntent(ANDROID_CONNECT, match.group("port"), matched="connect")

    match = _SCREENSHOT.search(flat)
    if match:
        return PhoneIntent(ANDROID_SCREENSHOT, "", matched="screenshot")

    match = _BATTERY.search(flat)
    if match:
        return PhoneIntent(ANDROID_READ, "battery", matched="battery")

    match = _NOTIFICATIONS.search(flat)
    if match:
        return PhoneIntent(ANDROID_READ, "notifications", matched="notifications")

    match = _TYPE.search(flat)
    if match and ("اكتب" in flat or "type" in flat):
        words = _clean(normalized.group(match, "text"))
        if words:
            return PhoneIntent(ANDROID_INPUT, f"type {words}", text=words, matched="type")

    match = _SWIPE.search(flat)
    if match:
        return PhoneIntent(ANDROID_INPUT, "swipe " + " ".join(match.group("coords").split()), matched="swipe")

    match = _TAP.search(flat)
    if match:
        return PhoneIntent(ANDROID_INPUT, "tap " + " ".join(match.group("coords").split()), matched="tap")

    # Music and video before apps: "شغل الموسيقى على الموبايل" is a media key, not
    # an app called "الموسيقى".
    match = _MEDIA.search(flat)
    if match:
        verb = (match.groupdict().get("verb") or "").lower()
        verb2 = match.groupdict().get("verb2") or ""
        if verb2:
            return PhoneIntent(ANDROID_INPUT, "media next", matched="media")
        if verb in {"شغل", "play"}:
            return PhoneIntent(ANDROID_INPUT, "media play", matched="media")
        if verb in {"وقف", "بطل", "stop", "pause"}:
            return PhoneIntent(ANDROID_INPUT, "media pause", matched="media")


    match = _KEY.search(flat)
    if match:
        # The name the phone knows, not the word he used: "ارجع" and "رجوع" are both
        # "back", and the service sends the keycode.
        key = normalise_key(match.group("key")) or match.group("key")
        return PhoneIntent(ANDROID_INPUT, f"key {key}", matched="key")

    if _STATUS.search(flat):
        return PhoneIntent(ANDROID_STATUS, "", matched="status")

    return None
