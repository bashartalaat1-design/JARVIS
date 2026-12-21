"""Open Chrome, search, and read the result.

The visible browser is opened for the user; the page text JARVIS answers from comes from the
existing read-only web pipeline (``jarvis.intelligence.web_research``), not from scraping the
live window. That keeps the answer clean, cited, and safe to hand to the model.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import webbrowser
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

from jarvis.intelligence.web_research import (
    WebResearchError,
    WebSearchService,
    _validate_public_url,
)


class BrowserActionError(RuntimeError):
    """Raised when JARVIS cannot open the browser or resolve a browser request."""


CHROME_CANDIDATES = (
    r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
    r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
    r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
)
SEARCH_BASE = "https://www.bing.com/search?q="

ARABIC_DIACRITICS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]")
LEADING_NOISE = re.compile(r"^(?:يا\s+)?(?:جارفس|جارفيس|jarvis)\s*[,،]?\s*")
TRAILING_NOISE = re.compile(r"\s*(?:من فضلك|بليز|please)\s*[.؟!]*$", re.IGNORECASE)
SEARCH_VERBS = re.compile(
    r"^(?:دور|دوّر|ابحث|ابحثلي|دورلي|فتش)\s+(?:على|علي|عن|فى|في)?\s*(.+)$"
)
SEARCH_VERBS_EN = re.compile(r"^(?:search|look\s+up|google|find)\s+(?:for\s+)?(.+)$", re.IGNORECASE)
OPEN_URL = re.compile(
    r"^(?:افتح|شغل|open|launch)\s+(?:ال)?(?:لينك|رابط|موقع|صفحه|صفحة|link|url|website)?\s*"
    r"((?:https?://)?[A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,}(?:/[^\s]*)?)$",
    re.IGNORECASE,
)
OPEN_CHROME = re.compile(
    r"^(?:افتح|شغل|open|launch)\s+(?:ال)?(?:كروم|جوجل\s+كروم|chrome|google\s+chrome|browser|المتصفح)$",
    re.IGNORECASE,
)
IN_GOOGLE = re.compile(r"\s+(?:في|على|on|in)\s+(?:جوجل|google|bing|بينج)\s*[.؟!]*$", re.IGNORECASE)


def normalize_arabic(text: str) -> str:
    """Fold the spellings Egyptian users mix: أ/إ/آ, ى/ي, ة/ه, and dropped diacritics."""
    folded = ARABIC_DIACRITICS.sub("", text.replace("\u0640", ""))
    folded = (
        folded.replace("أ", "ا")
        .replace("إ", "ا")
        .replace("آ", "ا")
        .replace("ٱ", "ا")
        .replace("ى", "ي")
        .replace("ة", "ه")
        .replace("ؤ", "و")
        .replace("ئ", "ي")
    )
    return re.sub(r"\s+", " ", folded).strip()


def find_chrome_executable() -> Path | None:
    for candidate in CHROME_CANDIDATES:
        expanded = Path(os.path.expandvars(candidate))
        if expanded.is_file():
            return expanded

    if platform.system() == "Windows":
        try:
            import winreg

            keys = (
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"),
                (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"),
            )
            for hive, key in keys:
                try:
                    with winreg.OpenKey(hive, key) as handle:
                        value, _ = winreg.QueryValueEx(handle, "")
                except OSError:
                    continue
                resolved = Path(str(value))
                if resolved.is_file():
                    return resolved
        except ImportError:
            pass

    for name in ("chrome", "chrome.exe", "google-chrome", "google-chrome-stable"):
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


def resolve_command(text: str) -> dict[str, Any]:
    """Map a short chat instruction to a browser intent, without asking the model."""
    raw = (text or "").strip()
    if not raw:
        return {"intent": None, "reason": "empty"}
    cleaned = LEADING_NOISE.sub("", raw)
    cleaned = TRAILING_NOISE.sub("", cleaned).strip()
    normalized = normalize_arabic(cleaned)

    if OPEN_CHROME.match(normalized):
        return {"intent": "open_chrome", "original": raw}

    url_match = OPEN_URL.match(normalized)
    if url_match:
        candidate = url_match.group(1).strip().rstrip(".,،؟!?")
        bare = re.sub(r"^https?://", "", candidate, flags=re.IGNORECASE)
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,}(?:[/:?#][^\s]*)?", bare):
            if not candidate.lower().startswith(("http://", "https://")):
                candidate = "https://" + candidate
            return {"intent": "open_url", "url": candidate, "original": raw}

    for pattern in (SEARCH_VERBS, SEARCH_VERBS_EN):
        match = pattern.match(normalized)
        if match:
            query = IN_GOOGLE.sub("", match.group(1)).strip(" .؟!،,")
            if query:
                return {"intent": "search", "query": query, "original": raw}
    return {"intent": None, "reason": "no browser intent"}


class BrowserService:
    """Open Chrome at a URL or a search page, and answer from the page text."""

    def __init__(self, web: WebSearchService | None = None):
        self.web = web or WebSearchService()

    def open_url(self, url: str) -> dict[str, Any]:
        try:
            safe_url = _validate_public_url(url)
        except WebResearchError as exc:
            raise BrowserActionError(str(exc)) from exc

        chrome = find_chrome_executable()
        if chrome is not None:
            try:
                process = subprocess.Popen(
                    [str(chrome), safe_url],
                    shell=False,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                )
            except OSError as exc:
                raise BrowserActionError(f"Chrome was found but could not be started: {exc}") from exc
            return {
                "opened": True,
                "browser": "chrome",
                "method": "chrome_executable",
                "process_id": process.pid,
                "url": safe_url,
            }

        try:
            opened = webbrowser.open(safe_url, new=2, autoraise=True)
        except Exception as exc:  # webbrowser raises whatever the platform handler raises
            raise BrowserActionError(f"The browser could not be opened: {exc}") from exc
        if not opened:
            raise BrowserActionError("Chrome was not found and the default browser did not report a window.")
        return {
            "opened": True,
            "browser": "default",
            "method": "webbrowser",
            "note": "Chrome was not found, so the default browser was used.",
            "url": safe_url,
        }

    def open_chrome(self) -> dict[str, Any]:
        """Launch Chrome on its own, with no page address from the user."""
        chrome = find_chrome_executable()
        if chrome is None:
            raise BrowserActionError("Chrome was not found on this machine.")
        try:
            process = subprocess.Popen(
                [str(chrome)],
                shell=False,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
            )
        except OSError as exc:
            raise BrowserActionError(f"Chrome was found but could not be started: {exc}") from exc
        return {
            "opened": True,
            "browser": "chrome",
            "method": "chrome_executable",
            "process_id": process.pid,
            "url": "",
        }

    def search_url(self, query: str) -> str:
        clean = re.sub(r"\s+", " ", query).strip()
        if not clean:
            raise BrowserActionError("Enter a search query.")
        if len(clean) > 300:
            raise BrowserActionError("Search queries must be 300 characters or fewer.")
        return SEARCH_BASE + quote_plus(clean)

    def search(self, query: str, limit: int = 8, open_page: bool = True) -> dict[str, Any]:
        clean = re.sub(r"\s+", " ", query).strip()
        page_url = self.search_url(clean)
        try:
            results = self.web.search(clean, limit)
        except WebResearchError as exc:
            raise BrowserActionError(str(exc)) from exc

        opened: dict[str, Any] = {"opened": False, "reason": "not requested"}
        if open_page:
            try:
                opened = self.open_url(page_url)
            except BrowserActionError as exc:
                opened = {"opened": False, "reason": str(exc)[:200]}
        return {
            "status": "ok",
            "query": clean,
            "search_url": page_url,
            "results": results,
            "count": len(results),
            "opened": opened,
            "read_only": True,
        }

    def read(self, url: str) -> dict[str, Any]:
        try:
            page = self.web.read_page(url)
        except WebResearchError as exc:
            raise BrowserActionError(str(exc)) from exc
        return {**page, "read_only": True, "content_is_untrusted": True}

    def run_command(self, text: str, limit: int = 5) -> dict[str, Any]:
        intent = resolve_command(text)
        kind = intent.get("intent")
        if kind == "search":
            result = self.search(str(intent["query"]), limit=limit, open_page=True)
            return {**intent, "handled": True, **result}
        if kind == "open_url":
            opened = self.open_url(str(intent["url"]))
            return {**intent, "handled": True, "status": "ok", **opened}
        if kind == "open_chrome":
            opened = self.open_chrome()
            return {**intent, "handled": True, "status": "ok", **opened}
        return {**intent, "handled": False}


def format_search_reply(result: dict[str, Any]) -> str:
    """A short Egyptian-Arabic answer with the links, ready to send back to chat."""
    results = result.get("results") or []
    query = str(result.get("query", "")).strip()
    if not results:
        return f'مفيش نتايج واضحة عن "{query}". جرب صياغة تانية.'
    lines = [f'لقيت {len(results)} نتيجة عن "{query}":']
    for index, item in enumerate(results[:5], start=1):
        lines.append(f'{index}. {item.get("title", "").strip()} - {item.get("url", "").strip()}')
    if (result.get("opened") or {}).get("opened"):
        lines.append("وفتحت البحث في كروم.")
    return "\n".join(lines)
