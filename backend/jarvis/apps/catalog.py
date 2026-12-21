"""Start Menu discovery, the built-in app map, and tolerant name matching.

Every Windows path comes from the environment passed in, so this module imports
and tests cleanly on any platform. Nothing here launches anything; the launcher
in ``jarvis.apps.service`` owns execution.
"""

from __future__ import annotations

import hashlib
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Mapping

TATWEEL = "\u0640"
ARABIC_MARKS = set(range(0x064B, 0x0653)) | {0x0670} | set(range(0x06D6, 0x06EE))
LETTER_MAP = str.maketrans(
    {
        "\u0623": "\u0627",  # أ
        "\u0625": "\u0627",  # إ
        "\u0622": "\u0627",  # آ
        "\u0671": "\u0627",  # ٱ
        "\u0649": "\u064a",  # ى
        "\u0626": "\u064a",  # ئ
        "\u0624": "\u0648",  # ؤ
        "\u0629": "\u0647",  # ة
        "\ufefb": "\u0644\u0627",  # ﻻ
    }
)

STOP_WORDS = {
    "open",
    "launch",
    "start",
    "run",
    "app",
    "apps",
    "application",
    "program",
    "the",
    "please",
    "for",
    "me",
    "my",
    "افتح",
    "افتحلي",
    "افتحلى",
    "شغل",
    "شغلي",
    "شغلى",
    "فتح",
    "برنامج",
    "تطبيق",
    "البرنامج",
    "التطبيق",
    "لي",
    "لى",
    "من",
    "فضلك",
    "لو",
    "سمحت",
    "عايز",
    "عاوز",
    "بليز",
}

SKIP_NAME_TOKENS = (
    "uninstall",
    "unins",
    "readme",
    "read me",
    "help",
    "website",
    "manual",
    "documentation",
    "licence",
    "license",
    "release notes",
    "changelog",
    "repair",
    "setup",
    "remove ",
)

MAX_SHORTCUTS = 400
MAX_SCAN_DEPTH = 4


def normalize(text: str) -> str:
    """Case-fold, drop Arabic diacritics and tatweel, unify letter shapes, keep words."""
    value = unicodedata.normalize("NFKC", str(text or "")).casefold()
    characters = [ch for ch in value if ch != TATWEEL and ord(ch) not in ARABIC_MARKS]
    value = "".join(characters).translate(LETTER_MAP)
    value = "".join(ch if (ch.isalnum() or ch.isspace()) else " " for ch in value)
    return " ".join(value.split())


def strip_article(word: str) -> str:
    if len(word) > 3 and word.startswith("ال"):
        return word[2:]
    return word


def _without_article(text: str) -> str:
    return " ".join(strip_article(word) for word in text.split())


def _without_stop_words(text: str) -> str:
    return " ".join(word for word in text.split() if word not in STOP_WORDS)


def match_variants(text: str) -> set[str]:
    """Every spelling of one name that should be compared against another."""
    base = normalize(text)
    variants: set[str] = set()
    for value in (base, _without_article(base), _without_stop_words(base)):
        for candidate in (value, _without_article(value)):
            if candidate:
                variants.add(candidate)
    return variants


@dataclass(frozen=True)
class BuiltinApp:
    key: str
    name: str
    aliases: tuple[str, ...] = ()
    executables: tuple[str, ...] = ()
    store_package: str = ""
    store_app_id: str = "App"


BUILTIN_APPS: tuple[BuiltinApp, ...] = (
    BuiltinApp(
        key="whatsapp",
        name="WhatsApp",
        aliases=("واتساب", "واتس اب", "واتس أب", "وتساب", "whats app", "whatsapp desktop"),
        executables=(
            r"%LOCALAPPDATA%\Programs\WhatsApp\WhatsApp.exe",
            r"%PROGRAMFILES%\WhatsApp\WhatsApp.exe",
        ),
        store_package="5319275A.WhatsAppDesktop",
    ),
    BuiltinApp(
        key="telegram",
        name="Telegram",
        aliases=("تليجرام", "تلجرام", "تليقرام", "تلغرام", "تيليجرام", "telegram desktop"),
        executables=(
            r"%APPDATA%\Telegram Desktop\Telegram.exe",
            r"%LOCALAPPDATA%\Programs\Telegram Desktop\Telegram.exe",
        ),
        store_package="TelegramMessengerLLP.TelegramDesktop",
        store_app_id="TelegramDesktop",
    ),
    BuiltinApp(
        key="chrome",
        name="Google Chrome",
        aliases=("كروم", "جوجل كروم", "متصفح جوجل", "متصفح", "chrome", "browser"),
        executables=(
            r"%PROGRAMFILES%\Google\Chrome\Application\chrome.exe",
            r"%PROGRAMFILES(X86)%\Google\Chrome\Application\chrome.exe",
            r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
        ),
    ),
    BuiltinApp(
        key="edge",
        name="Microsoft Edge",
        aliases=("ايدج", "إيدج", "ايدج بلس", "edge"),
        executables=(
            r"%PROGRAMFILES(X86)%\Microsoft\Edge\Application\msedge.exe",
            r"%PROGRAMFILES%\Microsoft\Edge\Application\msedge.exe",
        ),
    ),
    BuiltinApp(
        key="code",
        name="Visual Studio Code",
        aliases=("في كود", "فيزوال ستوديو كود", "فيسكود", "vs code", "vscode", "code"),
        executables=(
            r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe",
            r"%PROGRAMFILES%\Microsoft VS Code\Code.exe",
        ),
    ),
    BuiltinApp(
        key="notepad",
        name="Notepad",
        aliases=("المفكره", "مفكره", "نوتباد", "نوت باد", "دفتر", "دفتر الملاحظات"),
        executables=(r"%SYSTEMROOT%\System32\notepad.exe", r"%WINDIR%\notepad.exe"),
        store_package="Microsoft.WindowsNotepad",
    ),
    BuiltinApp(
        key="calculator",
        name="Calculator",
        aliases=("الاله الحاسبه", "اله حاسبه", "الحاسبه", "حاسبه", "كالكوليتور", "calc"),
        executables=(r"%SYSTEMROOT%\System32\calc.exe",),
        store_package="Microsoft.WindowsCalculator",
    ),
    BuiltinApp(
        key="paint",
        name="Paint",
        aliases=("الرسام", "رسام", "بانت", "بينت", "mspaint"),
        executables=(r"%SYSTEMROOT%\System32\mspaint.exe",),
        store_package="Microsoft.Paint",
    ),
    BuiltinApp(
        key="explorer",
        name="File Explorer",
        aliases=("مستكشف الملفات", "الملفات", "اكسبلورر", "إكسبلورر", "explorer", "files"),
        executables=(r"%SYSTEMROOT%\explorer.exe",),
    ),
    BuiltinApp(
        key="word",
        name="Microsoft Word",
        aliases=("وورد", "الوورد", "word", "ms word"),
        executables=(
            r"%PROGRAMFILES%\Microsoft Office\root\Office16\WINWORD.EXE",
            r"%PROGRAMFILES(X86)%\Microsoft Office\root\Office16\WINWORD.EXE",
        ),
    ),
    BuiltinApp(
        key="excel",
        name="Microsoft Excel",
        aliases=("اكسل", "إكسل", "الاكسل", "excel", "ms excel"),
        executables=(
            r"%PROGRAMFILES%\Microsoft Office\root\Office16\EXCEL.EXE",
            r"%PROGRAMFILES(X86)%\Microsoft Office\root\Office16\EXCEL.EXE",
        ),
    ),
    BuiltinApp(
        key="powerpoint",
        name="Microsoft PowerPoint",
        aliases=("بوربوينت", "بور بوينت", "بوربينت", "powerpoint", "ppt"),
        executables=(
            r"%PROGRAMFILES%\Microsoft Office\root\Office16\POWERPNT.EXE",
            r"%PROGRAMFILES(X86)%\Microsoft Office\root\Office16\POWERPNT.EXE",
        ),
    ),
    BuiltinApp(
        key="spotify",
        name="Spotify",
        aliases=("سبوتيفاي", "سبوتيفى", "سبوتي فاي"),
        executables=(
            r"%APPDATA%\Spotify\Spotify.exe",
            r"%PROGRAMFILES%\Spotify\Spotify.exe",
        ),
        store_package="SpotifyAB.SpotifyMusic",
        store_app_id="Spotify",
    ),
    BuiltinApp(
        key="terminal",
        name="Windows Terminal",
        aliases=("الطرفيه", "ترمينال", "تيرمنال", "terminal", "wt"),
        executables=(r"%LOCALAPPDATA%\Microsoft\WindowsApps\wt.exe",),
        store_package="Microsoft.WindowsTerminal",
    ),
    BuiltinApp(
        key="settings",
        name="Settings",
        aliases=("الاعدادات", "اعدادات", "settings"),
        store_package="windows.immersivecontrolpanel",
        store_app_id="microsoft.windows.immersivecontrolpanel",
    ),
)

# Aliases for apps that are only known through their Start Menu shortcut.
EXTRA_ALIASES: dict[str, str] = {
    "فيس بوك": "facebook",
    "فيسبوك": "facebook",
    "انستجرام": "instagram",
    "انستقرام": "instagram",
    "تويتر": "twitter",
    "كاميرا": "camera",
    "الكاميرا": "camera",
    "الصور": "photos",
    "ستيم": "steam",
    "فوتوشوب": "photoshop",
    "اديوب": "adobe",
    "ادوبي": "adobe",
    "زوم": "zoom",
    "تيمز": "teams",
    "مايكروسوفت تيمز": "teams",
    "ديسكورد": "discord",
    "فلكس": "vlc",
    "مشغل الوسائط": "media player",
}


def alias_map(builtins: Iterable[BuiltinApp] = BUILTIN_APPS) -> dict[str, str]:
    """Normalized alias -> normalized canonical app name."""
    mapping: dict[str, str] = {}
    for app in builtins:
        canonical = normalize(app.name)
        for alias in (app.name, app.key, *app.aliases):
            key = normalize(alias)
            if key:
                mapping.setdefault(key, canonical)
    for alias, canonical in EXTRA_ALIASES.items():
        mapping.setdefault(normalize(alias), normalize(canonical))
    return mapping


def app_id(kind: str, target: str) -> str:
    digest = hashlib.sha1(f"{kind}:{target.casefold()}".encode("utf-8")).hexdigest()
    return f"app-{digest[:10]}"


@dataclass(frozen=True)
class AppEntry:
    id: str
    name: str
    source: str  # builtin | start_menu_user | start_menu_all_users
    kind: str  # executable | shortcut | aumid
    target: str
    match_keys: frozenset[str] = field(default_factory=frozenset)

    def public(self) -> dict[str, str]:
        return {"id": self.id, "name": self.name, "source": self.source, "kind": self.kind}


def make_entry(
    name: str,
    source: str,
    kind: str,
    target: str,
    extra_keys: Iterable[str] = (),
) -> AppEntry:
    keys = match_variants(name)
    for key in extra_keys:
        keys.update(match_variants(key))
    return AppEntry(
        id=app_id(kind, target),
        name=name,
        source=source,
        kind=kind,
        target=target,
        match_keys=frozenset(keys),
    )


def default_start_menu_dirs(environ: Mapping[str, str] | None = None) -> list[tuple[Path, str]]:
    """Per-user and all-users Start Menu Programs folders."""
    import os

    env = os.environ if environ is None else environ
    directories: list[tuple[Path, str]] = []
    appdata = env.get("APPDATA")
    programdata = env.get("PROGRAMDATA")
    if appdata:
        directories.append((Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs", "start_menu_user"))
    if programdata:
        directories.append((Path(programdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs", "start_menu_all_users"))
    return directories


def _expand(pattern: str, environ: Mapping[str, str]) -> Path:
    expanded = pattern
    for key, value in environ.items():
        expanded = expanded.replace(f"%{key}%", value)
    return Path(expanded)


def _skip_shortcut(name: str) -> bool:
    lowered = name.casefold()
    return any(token in lowered for token in SKIP_NAME_TOKENS)


def _iter_shortcuts(root: Path, max_depth: int = MAX_SCAN_DEPTH) -> Iterable[Path]:
    stack: list[tuple[Path, int]] = [(root, 0)]
    while stack:
        directory, depth = stack.pop()
        try:
            children = sorted(directory.iterdir(), key=lambda item: item.name.casefold())
        except OSError:
            continue
        for child in children:
            if child.name.startswith("."):
                continue
            if child.is_dir():
                if depth + 1 <= max_depth:
                    stack.append((child, depth + 1))
                continue
            if child.suffix.casefold() == ".lnk":
                yield child


def scan_start_menu(
    directories: Iterable[tuple[Path, str]],
    *,
    max_shortcuts: int = MAX_SHORTCUTS,
) -> list[AppEntry]:
    entries: list[AppEntry] = []
    for directory, source in directories:
        root = Path(directory)
        if not root.is_dir():
            continue
        for path in _iter_shortcuts(root):
            if len(entries) >= max_shortcuts:
                return entries
            name = path.stem.strip()
            if not name or _skip_shortcut(name):
                continue
            entries.append(make_entry(name=name, source=source, kind="shortcut", target=str(path)))
    return entries


STORE_PACKAGE_ROOTS = (
    r"Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages",
    r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages",
)


def installed_store_families() -> dict[str, str]:
    """Case-folded package name -> package family name, for installed Store apps."""
    import os

    if os.name != "nt":
        return {}
    try:
        import winreg
    except ImportError:
        return {}

    families: dict[str, str] = {}
    for repository in STORE_PACKAGE_ROOTS:
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, repository)
        except OSError:
            continue
        try:
            index = 0
            while index < 2000:
                try:
                    package = winreg.EnumKey(key, index)
                except OSError:
                    break
                index += 1
                parts = package.split("_")
                if len(parts) >= 5 and parts[0] and parts[-1]:
                    families.setdefault(parts[0].casefold(), f"{parts[0]}_{parts[-1]}")
        finally:
            winreg.CloseKey(key)
    return families


def builtin_entries(
    builtins: Iterable[BuiltinApp] = BUILTIN_APPS,
    environ: Mapping[str, str] | None = None,
    store_families: Mapping[str, str] | None = None,
) -> list[AppEntry]:
    import os

    env = os.environ if environ is None else environ
    families = installed_store_families() if store_families is None else store_families
    entries: list[AppEntry] = []
    for app in builtins:
        created: AppEntry | None = None
        for pattern in app.executables:
            path = _expand(pattern, env)
            try:
                exists = path.is_file()
            except OSError:
                exists = False
            if exists:
                created = make_entry(
                    name=app.name,
                    source="builtin",
                    kind="executable",
                    target=str(path),
                    extra_keys=app.aliases,
                )
                break
        if created is None and app.store_package:
            family = families.get(app.store_package.casefold())
            if family:
                created = make_entry(
                    name=app.name,
                    source="builtin",
                    kind="aumid",
                    target=f"{family}!{app.store_app_id}",
                    extra_keys=app.aliases,
                )
        if created is not None:
            entries.append(created)
    return entries


SOURCE_PRIORITY = {"builtin": 0, "start_menu_user": 1, "start_menu_all_users": 2}


def build_index(
    start_menu_dirs: Iterable[tuple[Path, str]],
    builtins: Iterable[BuiltinApp] = BUILTIN_APPS,
    environ: Mapping[str, str] | None = None,
    store_families: Mapping[str, str] | None = None,
) -> list[AppEntry]:
    """One entry per app name, preferring the built-in map, then the user Start Menu."""
    entries = builtin_entries(builtins, environ, store_families) + scan_start_menu(start_menu_dirs)
    best: dict[str, AppEntry] = {}
    for entry in entries:
        key = normalize(entry.name)
        if not key:
            continue
        current = best.get(key)
        if current is None or SOURCE_PRIORITY.get(entry.source, 9) < SOURCE_PRIORITY.get(current.source, 9):
            best[key] = entry
    return sorted(best.values(), key=lambda entry: entry.name.casefold())


def query_keys(name: str, aliases: Mapping[str, str] | None = None) -> list[str]:
    """Search keys for what the user said, including alias expansions."""
    mapping = alias_map() if aliases is None else aliases
    keys: list[str] = []

    def add(value: str) -> None:
        if value and value not in keys:
            keys.append(value)

    for variant in sorted(match_variants(name)):
        add(variant)
    for key in list(keys):
        add(mapping.get(key, ""))
        add(_without_article(mapping.get(key, "")))
    return keys
