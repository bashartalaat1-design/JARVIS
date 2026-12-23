"""Opening his own browser, in the profile he is already signed into.

Nothing here stores a password, reads the browser's password store or copies a
cookie. It starts the browser he already uses, with the profile directory that holds
his existing sessions, on a page he asked for - and then reports what actually
opened. If the page is a sign-in page, that is said in one line and nothing is typed
into it: signing in is his step, not JARVIS's.
"""
from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

# The sites he named, with the names he uses for them in either language.
SITES: dict[str, str] = {
    "gmail": "https://mail.google.com/",
    "mail": "https://mail.google.com/",
    "ايميل": "https://mail.google.com/",
    "الايميل": "https://mail.google.com/",
    "جيميل": "https://mail.google.com/",
    "الجيميل": "https://mail.google.com/",
    "إيميل": "https://mail.google.com/",
    "الميل": "https://mail.google.com/",
    "drive": "https://drive.google.com/",
    "درايف": "https://drive.google.com/",
    "docs": "https://docs.google.com/document/",
    "مستندات": "https://docs.google.com/document/",
    "sheets": "https://docs.google.com/spreadsheets/",
    "calendar": "https://calendar.google.com/",
    "تقويم": "https://calendar.google.com/",
    "التقويم": "https://calendar.google.com/",
    "classroom": "https://classroom.google.com/",
    "كلاس روم": "https://classroom.google.com/",
    "github": "https://github.com/",
    "جيت هاب": "https://github.com/",
    "youtube studio": "https://studio.youtube.com/",
    "يوتيوب ستوديو": "https://studio.youtube.com/",
    "youtube": "https://www.youtube.com/",
    "يوتيوب": "https://www.youtube.com/",
    "maps": "https://maps.google.com/",
    "خرايط": "https://maps.google.com/",
    "photos": "https://photos.google.com/",
    "meet": "https://meet.google.com/",
}

# What a sign-in page's window title looks like, in the two languages he sees it in.
SIGN_IN_MARKERS = (
    "sign in", "sign-in", "log in", "login", "تسجيل الدخول", "دخول", "s'authentifier",
)
URL_SHAPE = re.compile(r"^(?:https?://)?[A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,}(?:/[^\s]*)?$")

# Where each browser keeps its executable and its profiles, per platform.
CANDIDATES: dict[str, tuple[tuple[str, str], ...]] = {
    "chrome": (
        (r"%ProgramFiles%\Google\Chrome\Application\chrome.exe", r"%LocalAppData%\Google\Chrome\User Data"),
        (r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe", r"%LocalAppData%\Google\Chrome\User Data"),
        (r"%LocalAppData%\Google\Chrome\Application\chrome.exe", r"%LocalAppData%\Google\Chrome\User Data"),
    ),
    "edge": (
        (r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe", r"%LocalAppData%\Microsoft\Edge\User Data"),
        (r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe", r"%LocalAppData%\Microsoft\Edge\User Data"),
    ),
}
LINUX_NAMES = {
    "chrome": ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"),
    "edge": ("microsoft-edge", "microsoft-edge-stable"),
}


@dataclass(frozen=True)
class BrowserProfile:
    """One installed browser and the profile directory that holds his sessions."""

    name: str
    executable: Path
    user_data_dir: Path | None
    profile_dir: str = "Default"

    def public(self) -> dict[str, object]:
        return {
            "browser": self.name,
            "profile": self.profile_dir,
            "signed_in_profile": self.user_data_dir is not None,
        }

    def arguments(self, url: str) -> list[str]:
        """The exact command line: his profile, then the page. No temporary profile."""
        command = [str(self.executable)]
        if self.user_data_dir is not None:
            # Naming the existing profile is what keeps every saved session. A
            # --user-data-dir pointing anywhere else would open a signed-out window.
            command.append(f"--profile-directory={self.profile_dir}")
        command.append(url)
        return command


def _expand(template: str) -> Path:
    return Path(os.path.expandvars(template))


def find_profiles() -> list[BrowserProfile]:
    """Every browser installed here, Chrome first, with its real profile directory."""
    found: list[BrowserProfile] = []
    for name, candidates in CANDIDATES.items():
        for exe_template, data_template in candidates:
            executable = _expand(exe_template)
            if not executable.is_file():
                continue
            data_dir = _expand(data_template)
            found.append(
                BrowserProfile(
                    name=name,
                    executable=executable,
                    user_data_dir=data_dir if data_dir.is_dir() else None,
                )
            )
            break
    if not found:
        for name, names in LINUX_NAMES.items():
            for candidate in names:
                resolved = shutil.which(candidate)
                if resolved:
                    found.append(BrowserProfile(name=name, executable=Path(resolved), user_data_dir=None))
                    break
    return found


def resolve_site(text: str) -> tuple[str, str]:
    """(url, name) for a named site or an address he wrote; ("", "") when neither."""
    raw = " ".join(str(text or "").split()).strip()
    if not raw:
        return "", ""
    lowered = raw.lower()
    for prefix in ("افتح ", "شغل ", "open ", "launch "):
        if lowered.startswith(prefix):
            raw = raw[len(prefix):].strip()
            lowered = raw.lower()
            break
    for suffix in (" في المتصفح", " على المتصفح", " in the browser", " in chrome"):
        if lowered.endswith(suffix):
            raw = raw[: -len(suffix)].strip()
            lowered = raw.lower()
    for name, url in SITES.items():
        if lowered == name:
            return url, name
    for name, url in SITES.items():
        if len(name) >= 4 and name in lowered:
            return url, name
    if URL_SHAPE.match(raw):
        return (raw if raw.lower().startswith(("http://", "https://")) else f"https://{raw}"), raw
    return "", ""


def front_window_title() -> str:
    """The title of the window in front, or "" when it cannot be read here."""
    if platform.system() != "Windows":
        return ""
    try:
        import ctypes

        user32 = ctypes.windll.user32
        handle = user32.GetForegroundWindow()
        if not handle:
            return ""
        length = int(user32.GetWindowTextLengthW(handle))
        if length <= 0:
            return ""
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(handle, buffer, length + 1)
        return buffer.value.strip()
    except Exception:  # noqa: BLE001 - a title is a nicety, never a reason to fail
        return ""


def looks_like_sign_in(title: str) -> bool:
    folded = str(title or "").strip().lower()
    return bool(folded) and any(marker in folded for marker in SIGN_IN_MARKERS)


def launch(profile: BrowserProfile, url: str, *, settle_seconds: float = 1.5) -> dict[str, object]:
    """Start the browser on that page in his profile, then say what opened."""
    command = profile.arguments(url)
    try:
        process = subprocess.Popen(
            command,
            shell=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
    except OSError as exc:
        return {
            "opened": False,
            "browser": profile.name,
            "url": url,
            "reason": f"the browser was found but could not be started ({str(exc)[:120]})",
        }
    if settle_seconds > 0:
        time.sleep(settle_seconds)
    title = front_window_title()
    return {
        "opened": True,
        "browser": profile.name,
        "profile": profile.profile_dir,
        "url": url,
        "process_id": process.pid,
        "window_title": title,
        "sign_in_page": looks_like_sign_in(title),
    }
