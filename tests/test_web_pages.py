import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit, urlunsplit

from fastapi import HTTPException

from jarvis.api import web_pages_api as api
from jarvis.browser.pages import PageReader, describe_page_action, looks_like_login
from jarvis.intelligence.web_research import WebResearchError


def no_dns(url):
    """Validation without the lookup, so a test never depends on a real domain."""
    parsed = urlsplit(url.strip())
    return urlunsplit((parsed.scheme.lower(), parsed.netloc, parsed.path or "/", parsed.query, ""))


class FakeBrowser:
    def __init__(self, error=None):
        self.opened = []
        self.error = error

    def open_url(self, url):
        if self.error is not None:
            raise self.error
        self.opened.append(url)
        return {"opened": True, "browser": "chrome", "method": "chrome_executable", "url": url}


class FakeWeb:
    def __init__(self, page=None, error=None):
        self.page = page or {
            "title": "Example page",
            "url": "https://example.com/article",
            "domain": "example.com",
            "text": "This is the readable text of the page.",
            "truncated": False,
            "links": [],
        }
        self.error = error
        self.read = []

    def read_page(self, url):
        if self.error is not None:
            raise self.error
        self.read.append(url)
        return dict(self.page)


class LoginDetectionTests(unittest.TestCase):
    def test_an_ordinary_page_is_not_a_login(self):
        self.assertEqual(looks_like_login("https://example.com/article"), "")

    def test_a_login_url_is_caught(self):
        self.assertEqual(looks_like_login("https://example.com/login"), "login_page")
        self.assertEqual(looks_like_login("https://accounts.example.com/signin"), "login_page")

    def test_a_bank_or_payment_url_is_caught(self):
        self.assertEqual(looks_like_login("https://mybank.example/onlinebanking"), "bank_page")
        self.assertEqual(looks_like_login("https://shop.example/checkout"), "login_page")

    def test_a_page_that_asks_for_a_password_is_caught_from_its_text(self):
        self.assertEqual(
            looks_like_login("https://example.com/page", "Please enter your password to continue"),
            "login_page",
        )

    def test_an_arabic_login_page_is_caught(self):
        self.assertEqual(looks_like_login("https://example.com/x", "سجل الدخول: كلمة المرور"), "login_page")


class OpenTests(unittest.TestCase):
    def test_a_public_page_is_opened(self):
        browser = FakeBrowser()
        reader = PageReader(browser=browser, web=FakeWeb())
        result = reader.open("example.com")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(browser.opened, ["https://example.com/"])
        self.assertEqual(result["detail"]["browser"], "chrome")

    def test_a_login_page_is_refused_before_the_browser_opens(self):
        browser = FakeBrowser()
        reader = PageReader(browser=browser, web=FakeWeb())
        result = reader.open("https://example.com/login")
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "login_page")
        self.assertEqual(browser.opened, [])

    def test_a_local_address_is_refused(self):
        browser = FakeBrowser()
        reader = PageReader(browser=browser, web=FakeWeb())
        self.assertEqual(reader.open("http://localhost:8000")["status"], "refused")
        self.assertEqual(browser.opened, [])

    def test_an_empty_address_is_refused(self):
        reader = PageReader(browser=FakeBrowser(), web=FakeWeb())
        self.assertEqual(reader.open("  ")["reason"], "invalid_argument")

    def test_a_browser_that_will_not_start_is_reported(self):
        reader = PageReader(browser=FakeBrowser(error=Exception("no chrome")), web=FakeWeb())
        result = reader.open("example.com")
        self.assertEqual(result["status"], "refused")


class ReadTests(unittest.TestCase):
    def test_a_page_is_read_as_text(self):
        web = FakeWeb()
        reader = PageReader(web=web, browser=FakeBrowser())
        result = reader.read("example.com/article")
        self.assertEqual(result["status"], "ok")
        self.assertIn("readable text", result["detail"]["text"])
        self.assertFalse(result["detail"]["cookies_sent"])
        self.assertEqual(web.read, ["https://example.com/article"])

    def test_the_allowlist_limits_which_sites_are_read(self):
        web = FakeWeb()
        reader = PageReader(web=web, browser=FakeBrowser(), allowed_domains="wikipedia.org, example.com")
        patcher = patch("jarvis.browser.pages._validate_public_url", side_effect=no_dns)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.assertEqual(reader.read("example.com/article")["status"], "ok")
        refused = reader.read("https://other.example.org/page")
        self.assertEqual(refused["status"], "refused")
        self.assertEqual(refused["reason"], "domain_not_allowed")
        self.assertEqual(web.read, ["https://example.com/article"])

    def test_a_subdomain_of_an_allowed_site_is_allowed(self):
        reader = PageReader(web=FakeWeb(), browser=FakeBrowser(), allowed_domains="example.com")
        patcher = patch("jarvis.browser.pages._validate_public_url", side_effect=no_dns)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.assertEqual(reader.read("https://news.example.com/page")["status"], "ok")

    def test_a_login_page_is_refused(self):
        web = FakeWeb()
        reader = PageReader(web=web, browser=FakeBrowser())
        result = reader.read("https://example.com/login")
        self.assertEqual(result["reason"], "login_page")
        self.assertEqual(web.read, [])

    def test_a_page_that_turns_out_to_ask_for_a_password_is_refused(self):
        web = FakeWeb(page={"title": "Sign in", "url": "https://example.com/x", "domain": "example.com",
                            "text": "Enter your password", "truncated": False, "links": []})
        reader = PageReader(web=web, browser=FakeBrowser())
        result = reader.read("https://example.com/x")
        self.assertEqual(result["status"], "refused")
        self.assertIn(result["reason"], {"login_page", "bank_page"})

    def test_a_page_that_cannot_be_fetched_is_refused(self):
        reader = PageReader(web=FakeWeb(error=WebResearchError("blocked")), browser=FakeBrowser())
        self.assertEqual(reader.read("example.com")["status"], "refused")


class ToolTests(unittest.TestCase):
    def test_the_chat_tool_names_map_to_open_and_read(self):
        browser = FakeBrowser()
        web = FakeWeb()
        reader = PageReader(web=web, browser=browser)
        self.assertEqual(reader.run_tool("web_open", "example.com")["action"], "web.open")
        self.assertEqual(reader.run_tool("web_page_read", "example.com")["action"], "web.read")
        self.assertEqual(len(browser.opened), 1)
        self.assertEqual(len(web.read), 1)

    def test_an_unknown_tool_is_refused(self):
        reader = PageReader(web=FakeWeb(), browser=FakeBrowser())
        self.assertEqual(reader.run_tool("web_click", "example.com")["reason"], "unknown_tool")


class ReplyTests(unittest.TestCase):
    def test_the_open_reply_names_the_site(self):
        result = {"status": "ok", "action": "web.open", "detail": {"url": "https://example.com/", "domain": "example.com"}}
        self.assertEqual(describe_page_action(result, arabic=True), "فتحت example.com في المتصفح.")

    def test_the_read_reply_quotes_the_page(self):
        result = {"status": "ok", "action": "web.read",
                  "detail": {"title": "مقال", "text": "نص المقال", "chars": 9, "domain": "example.com"}}
        self.assertIn("نص المقال", describe_page_action(result, arabic=True))

    def test_a_login_refusal_is_explained(self):
        result = {"status": "refused", "action": "web.read", "reason": "login_page", "detail": {}}
        self.assertIn("دخول", describe_page_action(result, arabic=True))


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.web = FakeWeb()
        self.original = api.pages
        api.pages = PageReader(web=self.web, browser=FakeBrowser())
        self.addCleanup(setattr, api, "pages", self.original)

    def test_the_routes_exist(self):
        paths = {route.path for route in api.router.routes}
        self.assertEqual(paths, {"/api/web/open", "/api/web/page/read"})

    def test_the_read_route_returns_the_text(self):
        payload = api.web_page_read(api.PageRequest(url="example.com"))
        self.assertEqual(payload["status"], "ok")
        self.assertIn("readable text", payload["detail"]["text"])

    def test_a_refusal_is_a_403(self):
        with self.assertRaises(HTTPException) as caught:
            api.web_page_read(api.PageRequest(url="https://example.com/login"))
        self.assertEqual(caught.exception.status_code, 403)


class MainWiringTests(unittest.TestCase):
    def test_main_builds_the_reader_and_routes_the_tools(self):
        source = (Path(__file__).resolve().parents[1] / "backend" / "jarvis" / "main.py").read_text(encoding="utf-8-sig")
        self.assertIn("pages = PageReader(allowed_domains=settings.web_allowed_domains, audit=audit)", source)
        self.assertIn("from jarvis.api.web_pages_api import router as web_pages_router", source)
        self.assertIn('"web_open": "pages"', source)
        self.assertIn('"web_page_read": "pages"', source)


if __name__ == "__main__":
    unittest.main()
