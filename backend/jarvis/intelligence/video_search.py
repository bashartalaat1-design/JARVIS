"""Videos for the same query, without an API key.

YouTube's own results page carries its whole result set in one JSON blob
(``ytInitialData``) inside the HTML. Reading it is the one way to get videos with a
title, a channel, a duration and an id without a key, a quota or a paid API, so that
is what this module does: one request, one parse, structured results.

Nothing here decides whether a video belongs in the answer - that is the relevance
filter's job, the same one the web results go through. This module only turns the
page into facts: id, title, channel, duration, thumbnail, canonical URL.
"""
from __future__ import annotations

import json
import re
from typing import Any, Iterable
from urllib.parse import quote_plus

from jarvis.intelligence.web_research import WebResearchError, _open_public_url

SEARCH_BASE = "https://www.youtube.com/results?search_query="
# The "video only" filter YouTube itself uses, so a search does not come back as
# channels and playlists.
VIDEO_FILTER = "&sp=EgIQAQ%253D%253D"
THUMBNAIL = "https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
WATCH = "https://www.youtube.com/watch?v={video_id}"
# The results page is about 1.3 MB; the cap is headroom, not the expected size.
MAX_VIDEO_BYTES = 6_000_000
DEFAULT_LIMIT = 5

# The fields every video result carries. The frontend builds its cards from these,
# so the shape is a contract: do not rename one without renaming it there too.
VIDEO_FIELDS = (
    "kind", "source", "video_id", "title", "url", "channel", "duration",
    "thumbnail", "snippet", "published",
)

_INITIAL_DATA = re.compile(r"ytInitialData\s*=\s*")
_DURATION = re.compile(r"^\d{1,2}(?::\d{2}){1,2}$")


class VideoUnavailable(RuntimeError):
    """The video source could not be read. The search itself carries on without it."""


def video_url_for(query: str) -> str:
    """The exact URL a query becomes, so a test can prove what was sent."""
    encoded = quote_plus(" ".join(str(query or "").split()))
    return f"{SEARCH_BASE}{encoded}{VIDEO_FILTER}"


def _initial_data(html: str) -> dict[str, Any] | None:
    """The JSON blob YouTube embeds in the results page."""
    match = _INITIAL_DATA.search(html)
    if match is None:
        return None
    start = html.find("{", match.end())
    if start < 0:
        return None
    try:
        data, _end = json.JSONDecoder().raw_decode(html[start:])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _walk(node: Any) -> Iterable[dict[str, Any]]:
    """Every dict in the tree, depth first."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk(item)


def _text(node: Any) -> str:
    """The words inside a YouTube text node: runs, simpleText, or a plain string."""
    if isinstance(node, str):
        return node
    if not isinstance(node, dict):
        return ""
    if isinstance(node.get("simpleText"), str):
        return node["simpleText"]
    runs = node.get("runs")
    if isinstance(runs, list):
        return "".join(str(run.get("text") or "") for run in runs if isinstance(run, dict))
    return ""


def _snippet(renderer: dict[str, Any]) -> str:
    snippets = renderer.get("detailedMetadataSnippets")
    if isinstance(snippets, list) and snippets:
        first = snippets[0]
        if isinstance(first, dict):
            text = _text(first.get("snippetText"))
            if text:
                return " ".join(text.split())[:300]
    description = renderer.get("descriptionSnippet")
    if description is not None:
        return " ".join(_text(description).split())[:300]
    return ""


def video_result(renderer: dict[str, Any]) -> dict[str, Any] | None:
    """One videoRenderer as the shape the cards are built from."""
    video_id = str(renderer.get("videoId") or "").strip()
    title = " ".join(_text(renderer.get("title")).split())
    if not video_id or not title:
        return None
    duration = " ".join(_text(renderer.get("lengthText")).split())
    if duration and not _DURATION.match(duration):
        duration = ""
    channel = " ".join(_text(renderer.get("ownerText") or renderer.get("longBylineText")).split())
    return {
        "kind": "video",
        "source": "youtube",
        "video_id": video_id,
        "title": title[:200],
        "url": WATCH.format(video_id=video_id),
        "channel": channel[:120],
        "duration": duration,
        "thumbnail": THUMBNAIL.format(video_id=video_id),
        "snippet": _snippet(renderer),
        "published": " ".join(_text(renderer.get("publishedTimeText")).split())[:60],
    }


def parse_videos(html: str, limit: int = DEFAULT_LIMIT) -> list[dict[str, Any]]:
    """Every video on the page, in the order YouTube ranked them, without repeats."""
    data = _initial_data(html)
    if data is None:
        return []
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for node in _walk(data):
        renderer = node.get("videoRenderer")
        if not isinstance(renderer, dict):
            continue
        result = video_result(renderer)
        if result is None or result["video_id"] in seen:
            continue
        seen.add(result["video_id"])
        found.append(result)
        if len(found) >= max(1, limit):
            break
    return found


class VideoSearchService:
    """YouTube search, read from the results page. No key, no quota, no account."""

    timeout: int = 12

    def __init__(self) -> None:
        self.last_url = ""
        self.last_error = ""

    def search(self, query: str, limit: int = DEFAULT_LIMIT) -> list[dict[str, Any]]:
        clean = " ".join(str(query or "").split())
        if not clean:
            return []
        url = video_url_for(clean)
        self.last_url = url
        self.last_error = ""
        try:
            response, payload = _open_public_url(url, timeout=self.timeout, max_bytes=MAX_VIDEO_BYTES)
            try:
                charset = response.headers.get_content_charset() or "utf-8"
            finally:
                response.close()
        except WebResearchError as exc:
            self.last_error = str(exc)[:200]
            raise VideoUnavailable(self.last_error) from exc
        html = payload.decode(charset, "replace")
        videos = parse_videos(html, limit)
        if not videos:
            # The page loaded and there was nothing in it we could read: a consent
            # wall, a changed layout, or genuinely no results. Not an error he needs
            # to see, but it is recorded so the next fix has something to go on.
            self.last_error = "the video page carried no readable results"
        return videos
