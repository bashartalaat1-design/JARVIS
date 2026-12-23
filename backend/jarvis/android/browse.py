"""Search and open a page on the phone, then show it, without typing a word.

«افتح البحث واكتب بلانت سيل وهات صوره» used to end at a screenshot: nothing was
typed, so there was nothing to show. Typing Arabic into a search box over `input text`
is fragile in both directions - the device keyboard, RTL ordering, and whatever the app
decided to do with the caret. A search is a URL, so this module builds the URL and
opens it with VIEW. Deterministic, no keyboard, works in Arabic.

Every answer names the URL that was opened and the app that opened it, so he can see
what JARVIS actually did instead of trusting a sentence.
"""

from __future__ import annotations

import struct
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import quote_plus, urlparse

SEARCH_KINDS = ("web", "images", "youtube", "maps", "play")
DEFAULT_WAIT_SECONDS = 2.5
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_URL_LENGTH = 1800


def search_url(query: str, kind: str = "web") -> str:
    """The URL a search means. One builder, so no search box is ever typed into."""
    text = (query or "").strip()
    if not text:
        raise ValueError("مفيش كلمة أدور بيها.")
    if kind not in SEARCH_KINDS:
        raise ValueError(f"نوع البحث لازم يكون واحد من {SEARCH_KINDS}.")
    encoded = quote_plus(text)
    if kind == "images":
        return f"https://www.google.com/search?q={encoded}&tbm=isch"
    if kind == "youtube":
        return f"https://www.youtube.com/results?search_query={encoded}"
    if kind == "maps":
        return f"https://www.google.com/maps/search/?api=1&query={encoded}"
    if kind == "play":
        return f"https://play.google.com/store/search?q={encoded}&c=apps"
    return f"https://www.google.com/search?q={encoded}"


def is_openable(url: str) -> bool:
    """Only a web page. A file:// or an intent:// from a model is not a search."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.netloc) and len(url) <= MAX_URL_LENGTH


def _device_quote(value: str) -> str:
    """Quote for the phone's own shell: `&` in a search URL must not background the
    command on the device."""
    return "'" + value.replace("'", "'\\''") + "'"


@dataclass(frozen=True)
class Opened:
    ok: bool
    url: str = ""
    handler: str = ""  # the app that opened it, from am's cmp=
    reason: str = ""
    detail: str = ""

    def public(self) -> dict[str, object]:
        return {"ok": self.ok, "url": self.url, "handler": self.handler, "reason": self.reason}


def open_url(adb, serial: str, url: str) -> Opened:
    """VIEW the URL. Reports which app took it, because that is what happened."""
    if not is_openable(url):
        return Opened(ok=False, url=url, reason="bad_url", detail="الرابط مش صفحة ويب.")
    result = adb.shell(
        serial,
        "am",
        "start",
        "-a",
        "android.intent.action.VIEW",
        "-d",
        _device_quote(url),
    )
    output = f"{result.stdout}\n{result.stderr}"
    if not result.ok or "Error" in output or "Exception" in output:
        return Opened(
            ok=False, url=url, reason=result.reason or "open_failed", detail=output.strip()[:300]
        )
    handler = ""
    for token in output.split():
        if token.startswith("cmp="):
            handler = token.split("=", 1)[1].split("/")[0]
    return Opened(ok=True, url=url, handler=handler)


# ------------------------------------------------------------------ screenshots


def png_size(data: bytes) -> tuple[int, int] | None:
    """Width and height from the IHDR chunk, or None when this is not a PNG."""
    if len(data) < 24 or not data.startswith(PNG_SIGNATURE) or data[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", data[16:24])
    return width, height


@dataclass(frozen=True)
class Shot:
    ok: bool
    path: str = ""
    width: int = 0
    height: int = 0
    reason: str = ""
    detail: str = ""

    def public(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "path": self.path,
            "width": self.width,
            "height": self.height,
            "reason": self.reason,
        }


def screenshot(adb, serial: str, folder: Path | str, name: str | None = None) -> Shot:
    """One PNG off the screen, checked before it is handed back as an image."""
    data, result = adb.exec_out(serial, "screencap", "-p")
    if not result.ok or not data:
        return Shot(ok=False, reason=result.reason or "screencap_failed", detail=result.detail)
    size = png_size(data)
    if size is None:
        return Shot(
            ok=False,
            reason="not_png",
            detail=(data[:120].decode("utf-8", "replace") if data else "رد فاضي").strip(),
        )
    target = Path(folder) / (name or f"phone-{uuid.uuid4().hex[:8]}.png")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return Shot(ok=True, path=str(target), width=size[0], height=size[1])


# ---------------------------------------------------------------------- search


@dataclass(frozen=True)
class SearchReport:
    query: str
    kind: str
    url: str
    opened: Opened
    shot: Shot | None = None

    @property
    def ok(self) -> bool:
        return self.opened.ok

    def public(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "query": self.query,
            "kind": self.kind,
            "url": self.url,
            "handler": self.opened.handler,
            "screenshot": self.shot.public() if self.shot else None,
        }


def search_and_show(
    adb,
    serial: str,
    query: str,
    kind: str = "web",
    folder: Path | str = ".",
    wait_seconds: float = DEFAULT_WAIT_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
) -> SearchReport:
    """Build the URL, open it, wait for the page, then take the picture."""
    url = search_url(query, kind)
    opened = open_url(adb, serial, url)
    if not opened.ok:
        return SearchReport(query=query, kind=kind, url=url, opened=opened)
    sleep(wait_seconds)
    shot = screenshot(adb, serial, folder, name=f"phone-search-{uuid.uuid4().hex[:8]}.png")
    return SearchReport(query=query, kind=kind, url=url, opened=opened, shot=shot)


_KIND_AR = {
    "web": "البحث",
    "images": "صور",
    "youtube": "يوتيوب",
    "maps": "الخرايط",
    "play": "بلاي ستور",
}


def describe(report: SearchReport) -> str:
    """Name the URL that was opened, the app that opened it, and the picture."""
    if not report.opened.ok:
        return f"الرابط مااتفتحش ({report.url}): {report.opened.detail or report.opened.reason}"
    where = f" في {report.opened.handler}" if report.opened.handler else ""
    head = f"فتحت {_KIND_AR.get(report.kind, 'البحث')} عن «{report.query}»{where}: {report.url}"
    if report.shot is None:
        return head
    if not report.shot.ok:
        return f"{head}. بس الصورة ماجتش: {report.shot.detail or report.shot.reason}"
    return f"{head}. والصورة {report.shot.width}×{report.shot.height} على {report.shot.path}"
