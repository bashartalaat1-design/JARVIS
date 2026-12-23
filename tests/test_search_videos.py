"""Videos for the same question, and what happens when that source is down.

The video source is a second request to a second site. These tests pin what it
sends, what it makes of the page, how its results are weighed against the web
results, and - the part that matters most - that a video source which fails leaves
an ordinary search exactly as it was, with no error shown to him.

Every test here is offline: the page fetch is replaced, never performed.
"""
from __future__ import annotations

import atexit
import ctypes
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from jarvis.intelligence import search_query, video_search
from jarvis.intelligence.video_search import (
    VIDEO_FIELDS,
    VideoSearchService,
    VideoUnavailable,
    parse_videos,
    video_result,
    video_url_for,
)
from jarvis.intelligence.web_research import WebResearchError, WebSearchService

_ORIGINAL_WINDLL = getattr(ctypes, "windll", None)
_ROOT = Path(tempfile.mkdtemp(prefix="jarvis-video-search-"))
atexit.register(shutil.rmtree, _ROOT, True)


def _video_renderer(video_id: str, title: str, channel: str, length: str, snippet: str = "") -> dict:
    renderer = {
        "videoId": video_id,
        "title": {"runs": [{"text": title}]},
        "ownerText": {"runs": [{"text": channel}]},
        "lengthText": {"simpleText": length},
        "publishedTimeText": {"simpleText": "3 years ago"},
    }
    if snippet:
        renderer["detailedMetadataSnippets"] = [{"snippetText": {"runs": [{"text": snippet}]}}]
    return renderer


def page(*renderers: dict) -> str:
    """A results page shaped like YouTube's: everything inside ytInitialData."""
    import json

    data = {
        "contents": {
            "twoColumnSearchResultsRenderer": {
                "primaryContents": {
                    "sectionListRenderer": {
                        "contents": [
                            {"itemSectionRenderer": {"contents": [{"videoRenderer": r} for r in renderers]}},
                        ]
                    }
                }
            }
        }
    }
    blob = json.dumps(data, ensure_ascii=False)
    return (
        "<!DOCTYPE html><html><head><title>ماده تنتج الكهرباء - YouTube</title></head><body>"
        f'<script nonce="abc">var ytInitialData = {blob};</script></body></html>'
    )


# The renderers go into a page fixture; the results are what a service hands on.
ELECTRICITY_RENDERER = _video_renderer(
    "plEi-XvqhAs",
    "Electricity Basics Simply - شرح أساسيات الكهرباء ببساطة",
    "Biomedical Tablets",
    "22:30",
    "مادة تنتج الكهرباء: شرح مبسط للكهرباء وطرق توليدها",
)
FOOTBALL_RENDERER = _video_renderer(
    "aaa111bbb22",
    "ملخص مباراة ليفربول ومانشستر سيتي",
    "365scores",
    "10:02",
    "ملخص المباراة كامل",
)
ELECTRICITY = video_result(ELECTRICITY_RENDERER)
FOOTBALL_VIDEO = video_result(FOOTBALL_RENDERER)

MATERIALS = [
    {"title": "مواد تنتج الكهرباء: المواد البيزوكهربائية", "url": "https://example.com/ar/piezo",
     "snippet": "مادة خفيفة تنتج الكهرباء"},
    {"title": "piezoelectric material produces electricity", "url": "https://example.com/piezo-en",
     "snippet": "lightweight piezoelectric material"},
]
FOOTBALL = [
    {"title": "ملخص مباراة ليفربول", "url": "https://365scores.example/lfc", "snippet": "نتيجة المباراة"},
]


class _Response:
    def __init__(self, body: bytes, charset: str = "utf-8"):
        self._body = body
        self.headers = type("H", (), {"get_content_charset": lambda _self: charset})()

    def close(self) -> None:
        return None


class UrlTests(unittest.TestCase):
    def test_the_video_url_carries_the_encoded_query_and_the_video_filter(self):
        url = video_url_for("ماده تنتج الكهرباء")

        self.assertTrue(url.startswith("https://www.youtube.com/results?search_query="))
        self.assertIn("%D9%85", url)
        self.assertIn("sp=EgIQAQ", url)

    def test_spaces_never_reach_the_url_raw(self):
        self.assertIn("lightweight+material", video_url_for("  lightweight   material  "))


class ParseTests(unittest.TestCase):
    def test_one_page_becomes_the_fields_the_cards_read(self):
        videos = parse_videos(page(ELECTRICITY_RENDERER, FOOTBALL_RENDERER))

        self.assertEqual(len(videos), 2)
        first = videos[0]
        self.assertEqual(first["kind"], "video")
        self.assertEqual(first["source"], "youtube")
        self.assertEqual(first["video_id"], "plEi-XvqhAs")
        self.assertIn("الكهرباء", first["title"])
        self.assertEqual(first["channel"], "Biomedical Tablets")
        self.assertEqual(first["duration"], "22:30")
        self.assertEqual(first["url"], "https://www.youtube.com/watch?v=plEi-XvqhAs")
        self.assertEqual(first["thumbnail"], "https://i.ytimg.com/vi/plEi-XvqhAs/hqdefault.jpg")
        self.assertIn("مادة تنتج الكهرباء", first["snippet"])

    def test_the_shape_is_what_the_cards_read(self):
        for video in parse_videos(page(ELECTRICITY_RENDERER)):
            self.assertTrue(set(VIDEO_FIELDS) <= set(video))
            self.assertEqual(video["kind"], "video")

    def test_a_page_with_no_video_data_gives_nothing_instead_of_raising(self):
        self.assertEqual(parse_videos("<html><body>no script here</body></html>"), [])
        self.assertEqual(parse_videos(""), [])
        self.assertEqual(parse_videos("<script>var ytInitialData = {broken;</script>"), [])

    def test_a_renderer_without_an_id_or_a_title_is_dropped(self):
        videos = parse_videos(page({"title": {"runs": [{"text": "بلا معرف"}]}},
                                   {"videoId": "abc", "title": {"runs": []}},
                                   ELECTRICITY_RENDERER))
        self.assertEqual([video["video_id"] for video in videos], ["plEi-XvqhAs"])

    def test_a_length_that_is_not_a_length_is_left_empty(self):
        videos = parse_videos(page(_video_renderer("xyz", "عنوان", "قناة", "LIVE NOW")))
        self.assertEqual(videos[0]["duration"], "")

    def test_the_same_video_twice_is_returned_once(self):
        videos = parse_videos(page(ELECTRICITY_RENDERER, ELECTRICITY_RENDERER))
        self.assertEqual(len(videos), 1)

    def test_the_limit_is_respected(self):
        self.assertEqual(len(parse_videos(page(ELECTRICITY_RENDERER, FOOTBALL_RENDERER), limit=1)), 1)


class ServiceTests(unittest.TestCase):
    def test_a_good_page_comes_back_as_videos(self):
        service = VideoSearchService()
        # _open_public_url returns (response, payload).
        with patch.object(video_search, "_open_public_url",
                          return_value=(_Response(b""), page(ELECTRICITY_RENDERER).encode())):
            videos = service.search("ماده تنتج الكهرباء", limit=5)

        self.assertEqual(len(videos), 1)
        self.assertIn("search_query=", service.last_url)
        self.assertEqual(service.last_error, "")

    def test_a_failing_source_raises_video_unavailable_and_keeps_the_reason(self):
        service = VideoSearchService()
        with patch.object(video_search, "_open_public_url", side_effect=WebResearchError("offline")):
            with self.assertRaises(VideoUnavailable):
                service.search("ماده تنتج الكهرباء")

        self.assertIn("offline", service.last_error)

    def test_an_empty_query_never_touches_the_network(self):
        service = VideoSearchService()
        with patch.object(video_search, "_open_public_url", side_effect=AssertionError("called")):
            self.assertEqual(service.search("   "), [])


def service_with(web_batches, videos=None, video_error=None):
    """A search service with both sources replaced, so nothing leaves the machine."""
    pending = list(web_batches)
    service = WebSearchService()
    service.search = lambda query, limit=8: list(pending.pop(0)) if pending else []

    class FakeVideo:
        last_error = ""

        def search(self, query, limit=5):
            if video_error is not None:
                raise VideoUnavailable(video_error)
            return list(videos or [])

    service.video = FakeVideo()
    return service


class WeighingTests(unittest.TestCase):
    CONCEPT = "ماده تنتج الكهرباء وخفيفه"
    PRICE = "سعر الدولار النهاردة"

    def test_a_concept_question_puts_videos_first_marked_as_videos(self):
        service = service_with([MATERIALS], videos=[ELECTRICITY, FOOTBALL_VIDEO])

        plan, results = service.search_plan(self.CONCEPT)

        kinds = [result["kind"] for result in results]
        self.assertEqual(kinds[0], "video")
        self.assertIn("page", kinds)
        self.assertLessEqual(kinds.count("video"), 3)
        self.assertEqual(results[0]["video_id"], "plEi-XvqhAs")

    def test_a_price_question_puts_pages_first_and_caps_the_videos(self):
        price_pages = [
            {"title": "سعر الدولار النهاردة في البنوك", "url": "https://example.com/usd",
             "snippet": "سعر الدولار"},
        ]
        price_videos = [
            video_result(_video_renderer("usd00000001", "سعر الدولار النهاردة", "قناة الاقتصاد", "5:10")),
            video_result(_video_renderer("usd00000002", "الدولار بكام النهاردة", "قناة تانية", "3:00")),
        ]
        service = service_with([price_pages], videos=price_videos)

        plan, results = service.search_plan(self.PRICE)

        self.assertEqual(results[0]["kind"], "page")
        self.assertLessEqual([r["kind"] for r in results].count("video"), 2)
        self.assertEqual(results[-1]["kind"], "video")

    def test_an_off_topic_video_is_dropped_before_it_reaches_him(self):
        service = service_with([MATERIALS], videos=[FOOTBALL_VIDEO])

        plan, results = service.search_plan(self.CONCEPT)

        self.assertTrue(all(result.get("video_id") != "aaa111bbb22" for result in results))

    def test_a_dead_video_source_leaves_the_web_results_intact(self):
        service = service_with([MATERIALS], video_error="the video page carried no readable results")

        plan, results = service.search_plan(self.CONCEPT)

        self.assertTrue(results)
        self.assertTrue(all(result["kind"] == "page" for result in results))
        self.assertIn("no readable results", service.last_video_error)
        self.assertEqual(service.last_video_count, 0)

    def test_web_results_that_fail_still_raise_even_when_videos_work(self):
        service = service_with([])

        def boom(query, limit=8):
            raise WebResearchError("search unreachable")

        service.search = boom
        with self.assertRaises(WebResearchError):
            service.search_plan(self.CONCEPT)

    def test_research_reads_pages_only_and_never_a_watch_page(self):
        service = service_with([MATERIALS], videos=[ELECTRICITY])
        read: list[str] = []

        def read_page(url):
            read.append(url)
            return {"title": "مواد", "url": url, "domain": "example.com", "text": "نص"}

        service.read_page = read_page
        provider = type("P", (), {"chat": lambda self, prompt, max_tokens=220: "إجابة [1]."})()

        result = service.research(self.CONCEPT, provider)

        self.assertTrue(read)
        self.assertTrue(all("youtube.com" not in url for url in read))
        self.assertTrue(all("youtube.com" not in source["url"] for source in result["sources"]))
        self.assertEqual(len(result["videos"]), 1)

    def test_the_video_result_survives_the_plan_as_the_same_object_shape(self):
        service = service_with([MATERIALS], videos=[ELECTRICITY])

        plan, results = service.search_plan(self.CONCEPT)

        video = next(result for result in results if result["kind"] == "video")
        # Every field the cards read is still there after the relevance pass.
        self.assertTrue(set(VIDEO_FIELDS) <= set(video))
        self.assertEqual(video["video_id"], "plEi-XvqhAs")


# --------------------------------------------------------------------- replies
MAIN = None


def _stub_windows_modules():
    class _AnyCall:
        def __call__(self, *args, **kwargs):
            return 0

        def __getattr__(self, name):
            return _AnyCall()

    ctypes.windll = types.SimpleNamespace(user32=_AnyCall(), kernel32=_AnyCall(), shcore=_AnyCall())
    pythoncom = types.ModuleType("pythoncom")
    pythoncom.CoInitialize = lambda *args, **kwargs: None
    pythoncom.CoUninitialize = lambda *args, **kwargs: None
    pywinauto = types.ModuleType("pywinauto")
    pywinauto.Desktop = object
    uia_defines = types.ModuleType("pywinauto.uia_defines")
    uia_defines.IUIA = object
    sys.modules.setdefault("pythoncom", pythoncom)
    sys.modules.setdefault("pywinauto", pywinauto)
    sys.modules.setdefault("pywinauto.uia_defines", uia_defines)


def setUpModule():
    global MAIN
    _stub_windows_modules()
    if "jarvis.main" in sys.modules:
        MAIN = sys.modules["jarvis.main"]
        return
    for key, folder in (("DATA_DIR", "data"), ("WORKSPACE_DIR", "workspace"), ("LOGS_DIR", "logs")):
        os.environ[key] = str(_ROOT / folder)
    from jarvis.core import config

    config.settings.data_dir = _ROOT / "data"
    config.settings.workspace_dir = _ROOT / "workspace"
    config.settings.logs_dir = _ROOT / "logs"
    for folder in (_ROOT / "data", _ROOT / "workspace", _ROOT / "logs"):
        folder.mkdir(parents=True, exist_ok=True)
    import jarvis.main as main_module

    MAIN = main_module


def tearDownModule():
    if _ORIGINAL_WINDLL is None:
        try:
            del ctypes.windll
        except AttributeError:
            pass
    else:
        ctypes.windll = _ORIGINAL_WINDLL


MIXED = [
    {"kind": "video", "source": "youtube", "video_id": "plEi-XvqhAs",
     "title": "شرح أساسيات الكهرباء", "url": "https://www.youtube.com/watch?v=plEi-XvqhAs",
     "channel": "Biomedical Tablets", "duration": "22:30",
     "thumbnail": "https://i.ytimg.com/vi/plEi-XvqhAs/hqdefault.jpg", "snippet": "", "published": ""},
    {"kind": "page", "title": "المواد البيزوكهربائية", "url": "https://example.com/ar/piezo",
     "snippet": "مادة خفيفة تنتج الكهرباء"},
]


class _FakeSearch:
    def __init__(self, results, video_error=""):
        self.results = results
        self.last_video_error = video_error

    def search_plan(self, query, limit=5, videos=True):
        plan = search_query.build(query)
        return plan, list(self.results)


class SearchActionTests(unittest.TestCase):
    def run_action(self, results, video_error=""):
        rows: list[tuple[str, dict]] = []
        original = MAIN.audit.record

        def record(event, detail=None):
            rows.append((event, dict(detail or {})))
            return original(event, detail)

        fake = _FakeSearch(results, video_error)
        with patch.object(MAIN, "web_research", fake), patch.object(MAIN.audit, "record", side_effect=record):
            result = MAIN.web_search_action({"tool_argument": "ماده تنتج الكهرباء"})
        return result, rows

    def test_the_detail_carries_the_videos_for_the_cards(self):
        result, _rows = self.run_action(MIXED)

        detail = result["detail"]
        self.assertEqual(len(detail["videos"]), 1)
        self.assertEqual(detail["videos"][0]["video_id"], "plEi-XvqhAs")
        self.assertEqual(detail["count"], 2)

    def test_the_reply_shows_a_video_with_its_channel_and_length(self):
        result, _rows = self.run_action(MIXED)

        reply = MAIN.describe_web_search(result, arabic=True)

        self.assertIn("▶", reply)
        self.assertIn("شرح أساسيات الكهرباء", reply)
        self.assertIn("Biomedical Tablets", reply)
        self.assertIn("22:30", reply)
        self.assertIn("https://www.youtube.com/watch?v=plEi-XvqhAs", reply)
        self.assertIn("1 فيديو", reply)

    def test_a_dead_video_source_shows_no_error_and_is_recorded(self):
        result, rows = self.run_action(
            [MIXED[1]], video_error="The web resource exceeded the allowed download size."
        )

        self.assertEqual(result["status"], "ok")
        reply = MAIN.describe_web_search(result, arabic=True)
        self.assertNotIn("exceeded", reply)
        self.assertNotIn("فيديو", reply)
        row = next(detail for event, detail in rows if event == "web_search")
        self.assertEqual(row["video_count"], 0)
        self.assertIn("exceeded", row["video_error"])


if __name__ == "__main__":
    unittest.main()
