import unittest
from pathlib import Path
from unittest.mock import patch

from jarvis.browser.service import BrowserActionError, BrowserService, format_search_reply, resolve_command


class _StubWeb:
    def __init__(self, results=None, page=None):
        self.results = results if results is not None else []
        self.page = page or {}
        self.searches: list[tuple[str, int]] = []

    def search(self, query: str, limit: int = 8):
        self.searches.append((query, limit))
        return self.results

    def read_page(self, url: str):
        return dict(self.page)


class IntentTests(unittest.TestCase):
    def test_arabic_search(self):
        intent = resolve_command("دور على أسعار الذهب النهاردة")
        self.assertEqual(intent["intent"], "search")
        self.assertEqual(intent["query"], "اسعار الذهب النهارده")

    def test_arabic_search_with_alef_variants(self):
        for text in ("ابحث عن python tutorial", "دور علي أفضل لابتوب", "دور على أفضل لابتوب"):
            intent = resolve_command(text)
            self.assertEqual(intent["intent"], "search", text)
            self.assertTrue(intent["query"])

    def test_search_drops_the_search_engine_tail(self):
        intent = resolve_command("دور على أسعار الذهب في جوجل")
        self.assertEqual(intent["query"], "اسعار الذهب")

    def test_english_search(self):
        intent = resolve_command("search for weather in cairo")
        self.assertEqual(intent["intent"], "search")
        self.assertEqual(intent["query"], "weather in cairo")

    def test_open_a_domain(self):
        intent = resolve_command("افتح example.com")
        self.assertEqual(intent["intent"], "open_url")
        self.assertEqual(intent["url"], "https://example.com")

    def test_open_a_full_url(self):
        intent = resolve_command("افتح https://github.com/bashartalaat1-design/JARVIS")
        self.assertEqual(intent["intent"], "open_url")
        self.assertTrue(intent["url"].startswith("https://github.com/"))

    def test_open_chrome(self):
        for text in ("افتح كروم", "open chrome", "شغل المتصفح"):
            self.assertEqual(resolve_command(text)["intent"], "open_chrome", text)

    def test_ordinary_chat_is_not_a_browser_command(self):
        for text in ("ازيك يا جارفس", "عايز أخلص المشروع النهاردة", "what time is it"):
            self.assertIsNone(resolve_command(text)["intent"], text)


class BrowserServiceTests(unittest.TestCase):
    def test_open_url_uses_chrome_when_it_is_installed(self):
        service = BrowserService(web=_StubWeb())
        with patch("jarvis.browser.service.find_chrome_executable", return_value=Path("/usr/bin/google-chrome")), patch(
            "jarvis.browser.service._validate_public_url", side_effect=lambda url: url
        ), patch("jarvis.browser.service.subprocess.Popen") as popen:
            popen.return_value.pid = 4242
            result = service.open_url("https://example.com")

        self.assertEqual(result["browser"], "chrome")
        self.assertEqual(result["process_id"], 4242)
        self.assertEqual(popen.call_args[0][0][1], "https://example.com")
        self.assertFalse(popen.call_args[1]["shell"])

    def test_open_url_falls_back_to_the_default_browser(self):
        service = BrowserService(web=_StubWeb())
        with patch("jarvis.browser.service.find_chrome_executable", return_value=None), patch(
            "jarvis.browser.service._validate_public_url", side_effect=lambda url: url
        ), patch("jarvis.browser.service.webbrowser.open", return_value=True) as opener:
            result = service.open_url("https://example.com")

        self.assertEqual(result["browser"], "default")
        self.assertIn("Chrome was not found", result["note"])
        opener.assert_called_once()

    def test_open_url_reports_when_no_browser_opens(self):
        service = BrowserService(web=_StubWeb())
        with patch("jarvis.browser.service.find_chrome_executable", return_value=None), patch(
            "jarvis.browser.service._validate_public_url", side_effect=lambda url: url
        ), patch("jarvis.browser.service.webbrowser.open", return_value=False):
            with self.assertRaises(BrowserActionError):
                service.open_url("https://example.com")

    def test_search_returns_links_and_opens_the_search_page(self):
        results = [
            {"title": "Gold price", "url": "https://example.com/gold", "snippet": "today"},
            {"title": "Silver", "url": "https://example.com/silver", "snippet": "now"},
        ]
        web = _StubWeb(results=results)
        service = BrowserService(web=web)
        with patch.object(service, "open_url", return_value={"opened": True, "browser": "chrome"}) as opener:
            result = service.search("gold price", limit=2)

        self.assertEqual(result["count"], 2)
        self.assertEqual(result["results"][0]["url"], "https://example.com/gold")
        self.assertIn("gold+price", result["search_url"])
        self.assertTrue(result["opened"]["opened"])
        opener.assert_called_once()
        self.assertEqual(web.searches, [("gold price", 2)])

    def test_search_still_answers_when_the_browser_cannot_open(self):
        web = _StubWeb(results=[{"title": "a", "url": "https://example.com/a", "snippet": ""}])
        service = BrowserService(web=web)
        with patch.object(service, "open_url", side_effect=BrowserActionError("no browser")):
            result = service.search("anything", limit=1)
        self.assertEqual(result["count"], 1)
        self.assertFalse(result["opened"]["opened"])
        self.assertIn("no browser", result["opened"]["reason"])

    def test_read_uses_the_page_pipeline_and_marks_it_untrusted(self):
        web = _StubWeb(page={"title": "T", "url": "https://example.com", "domain": "example.com", "text": "body"})
        service = BrowserService(web=web)
        result = service.read("https://example.com")
        self.assertEqual(result["text"], "body")
        self.assertTrue(result["read_only"])
        self.assertTrue(result["content_is_untrusted"])

    def test_run_command_searches_for_arabic_text(self):
        web = _StubWeb(results=[{"title": "a", "url": "https://example.com/a", "snippet": ""}])
        service = BrowserService(web=web)
        with patch.object(service, "open_url", return_value={"opened": True, "browser": "chrome"}):
            result = service.run_command("دور على أسعار الذهب", limit=1)
        self.assertTrue(result["handled"])
        self.assertEqual(result["intent"], "search")
        self.assertEqual(web.searches[0][0], "اسعار الذهب")

    def test_run_command_leaves_other_text_alone(self):
        service = BrowserService(web=_StubWeb())
        result = service.run_command("ازيك يا جارفيس")
        self.assertFalse(result["handled"])
        self.assertIsNone(result["intent"])

    def test_run_command_opens_chrome(self):
        service = BrowserService(web=_StubWeb())
        with patch.object(service, "open_chrome", return_value={"opened": True, "browser": "chrome"}) as opener:
            result = service.run_command("افتح كروم")
        self.assertTrue(result["handled"])
        opener.assert_called_once()

    def test_search_reply_lists_links(self):
        reply = format_search_reply(
            {
                "query": "اسعار الذهب",
                "results": [
                    {"title": "Gold", "url": "https://example.com/gold", "snippet": ""},
                    {"title": "Silver", "url": "https://example.com/silver", "snippet": ""},
                ],
                "opened": {"opened": True},
            }
        )
        self.assertIn("https://example.com/gold", reply)
        self.assertIn("https://example.com/silver", reply)
        self.assertIn("كروم", reply)

    def test_search_reply_handles_no_results(self):
        reply = format_search_reply({"query": "x", "results": [], "opened": {"opened": False}})
        self.assertIn("مفيش نتايج", reply)

    def test_search_rejects_an_empty_query(self):
        with self.assertRaises(BrowserActionError):
            BrowserService(web=_StubWeb()).search_url("   ")


if __name__ == "__main__":
    unittest.main()
