import unittest
from unittest.mock import patch

from jarvis.intelligence.web_research import (
    WebResearchError,
    _PageParser,
    _validate_public_url,
)


class PublicUrlSafetyTests(unittest.TestCase):
    def test_blocks_loopback_ip(self):
        with self.assertRaises(WebResearchError):
            _validate_public_url("http://127.0.0.1/admin")

    def test_blocks_private_ipv4(self):
        with self.assertRaises(WebResearchError):
            _validate_public_url("http://192.168.1.10/")

    def test_blocks_private_ipv6(self):
        with self.assertRaises(WebResearchError):
            _validate_public_url("http://[::1]/")

    def test_blocks_local_hostnames(self):
        for url in ("http://localhost/", "http://router.local/", "http://printer.internal/"):
            with self.subTest(url=url):
                with self.assertRaises(WebResearchError):
                    _validate_public_url(url)

    def test_blocks_non_http_schemes(self):
        for url in ("file:///C:/Windows/win.ini", "ftp://example.com/file"):
            with self.subTest(url=url):
                with self.assertRaises(WebResearchError):
                    _validate_public_url(url)

    def test_blocks_credentials_and_nonstandard_ports(self):
        for url in ("https://user:pass@example.com/", "https://example.com:8443/"):
            with self.subTest(url=url):
                with self.assertRaises(WebResearchError):
                    _validate_public_url(url)

    @patch("jarvis.intelligence.web_research.socket.getaddrinfo")
    def test_blocks_public_hostname_resolving_to_private_ip(self, resolver):
        resolver.return_value = [(2, 1, 6, "", ("10.0.0.5", 443))]
        with self.assertRaises(WebResearchError):
            _validate_public_url("https://example.test/")

    @patch("jarvis.intelligence.web_research.socket.getaddrinfo")
    def test_accepts_public_hostname_and_removes_fragment(self, resolver):
        resolver.return_value = [(2, 1, 6, "", ("1.1.1.1", 443))]
        result = _validate_public_url("https://example.test/docs?q=1#section")
        self.assertEqual(result, "https://example.test/docs?q=1")


class HtmlExtractionTests(unittest.TestCase):
    def test_removes_scripts_navigation_and_forms(self):
        html = """
        <html><head><title>Useful article</title><script>secret script text</script></head>
        <body><nav>navigation noise</nav><main><h1>Article heading</h1>
        <p>Readable content with useful facts.</p>
        <a href="/reference">Official reference</a>
        <form><input value="private form"></form></main><footer>footer noise</footer></body></html>
        """
        parser = _PageParser("https://example.com/story")
        parser.feed(html)
        text = " ".join(parser.text_parts)
        self.assertIn("Readable content", text)
        self.assertNotIn("secret script", text)
        self.assertNotIn("navigation noise", text)
        self.assertNotIn("private form", text)
        self.assertEqual(" ".join(parser.title_parts), "Useful article")
        self.assertEqual(parser.links[0]["url"], "https://example.com/reference")
        self.assertEqual(parser.links[0]["title"], "Official reference")

    def test_does_not_keep_javascript_links(self):
        parser = _PageParser("https://example.com")
        parser.feed('<a href="javascript:alert(1)">bad link</a><a href="https://example.org/a">good link</a>')
        self.assertEqual(len(parser.links), 1)
        self.assertEqual(parser.links[0]["url"], "https://example.org/a")


if __name__ == "__main__":
    unittest.main()
