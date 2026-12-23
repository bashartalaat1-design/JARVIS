import unittest
from pathlib import Path

from fastapi import HTTPException
from pydantic import ValidationError

from jarvis.api import clipboard_api as api
from jarvis.clipboard.service import (
    MAX_CLIPBOARD_CHARS,
    ClipboardService,
    ClipboardUnavailable,
    describe_clipboard,
)


class FakeClipboard:
    """A clipboard in memory: no test ever touches the real one."""

    def __init__(self, text="", error=None):
        self.text = text
        self.error = error
        self.writes = []

    def read(self):
        if self.error is not None:
            raise self.error
        return self.text

    def write(self, text):
        if self.error is not None:
            raise self.error
        self.writes.append(text)
        self.text = text


class FakeAudit:
    def __init__(self):
        self.rows = []

    def record(self, event, details):
        self.rows.append((event, dict(details)))


class ClipboardServiceTests(unittest.TestCase):
    def test_reading_returns_the_text_and_its_length(self):
        service = ClipboardService(backend=FakeClipboard("مرحبا بالعالم"))
        result = service.read()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["detail"]["text"], "مرحبا بالعالم")
        self.assertEqual(result["detail"]["chars"], 13)
        self.assertFalse(result["detail"]["truncated"])

    def test_an_empty_clipboard_is_an_answer_not_an_error(self):
        result = ClipboardService(backend=FakeClipboard("")).read()
        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["detail"]["empty"])

    def test_reading_is_capped_and_says_it_was_cut(self):
        service = ClipboardService(backend=FakeClipboard("x" * (MAX_CLIPBOARD_CHARS + 50)))
        result = service.read()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(result["detail"]["text"]), MAX_CLIPBOARD_CHARS)
        self.assertTrue(result["detail"]["truncated"])
        self.assertEqual(result["detail"]["chars"], MAX_CLIPBOARD_CHARS + 50)

    def test_writing_puts_the_text_on_the_clipboard(self):
        backend = FakeClipboard("")
        result = ClipboardService(backend=backend).write("نص جديد")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(backend.writes, ["نص جديد"])
        self.assertEqual(result["detail"]["chars"], 7)

    def test_writing_over_the_cap_is_refused_and_changes_nothing(self):
        backend = FakeClipboard("old")
        result = ClipboardService(backend=backend).write("x" * (MAX_CLIPBOARD_CHARS + 1))
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "too_long")
        self.assertEqual(backend.writes, [])

    def test_empty_text_is_not_written(self):
        backend = FakeClipboard("old")
        result = ClipboardService(backend=backend).write("   ")
        self.assertEqual(result["status"], "refused")
        self.assertEqual(backend.writes, [])

    def test_a_clipboard_that_will_not_open_is_refused(self):
        service = ClipboardService(backend=FakeClipboard(error=ClipboardUnavailable("busy")))
        self.assertEqual(service.read()["status"], "refused")
        self.assertEqual(service.write("x")["status"], "refused")

    def test_the_audit_row_carries_the_length_and_never_the_text(self):
        audit = FakeAudit()
        service = ClipboardService(audit=audit, backend=FakeClipboard("كلمة سر سرية"))
        service.read()
        service.write("نص تاني")
        events = [event for event, _ in audit.rows]
        self.assertEqual(events, ["clipboard_read", "clipboard_written"])
        for _, row in audit.rows:
            self.assertNotIn("text", row)
            self.assertNotIn("content", row)
            self.assertIn("chars", row)
            joined = " ".join(str(value) for value in row.values())
            self.assertNotIn("سرية", joined)
            self.assertNotIn("تاني", joined)


class ClipboardToolTests(unittest.TestCase):
    def test_the_chat_tool_names_map_to_the_two_actions(self):
        service = ClipboardService(backend=FakeClipboard("hi"))
        self.assertEqual(service.run_tool("clipboard_read")["action"], "clipboard.read")
        self.assertEqual(service.run_tool("clipboard_write", text="نص")["action"], "clipboard.write")

    def test_an_unknown_tool_is_refused(self):
        service = ClipboardService(backend=FakeClipboard("hi"))
        self.assertEqual(service.run_tool("clipboard_paste")["reason"], "unknown_tool")


class ClipboardReplyTests(unittest.TestCase):
    def test_the_arabic_reply_shows_the_text(self):
        result = {"status": "ok", "action": "clipboard.read", "detail": {"text": "أهلاً", "chars": 5}}
        self.assertIn("أهلاً", describe_clipboard(result, arabic=True))

    def test_an_empty_clipboard_says_it_is_empty(self):
        result = {"status": "ok", "action": "clipboard.read", "detail": {"empty": True}}
        self.assertEqual(describe_clipboard(result, arabic=True), "الكليبورد فاضي دلوقتي.")

    def test_a_write_reply_counts_the_characters(self):
        result = {"status": "ok", "action": "clipboard.write", "detail": {"chars": 12}}
        self.assertEqual(describe_clipboard(result, arabic=True), "نسخت 12 حرف على الكليبورد.")


class ClipboardRouteTests(unittest.TestCase):
    def setUp(self):
        self.backend = FakeClipboard("من الكليبورد")
        self.original = api.clipboard
        api.clipboard = ClipboardService(backend=self.backend)
        self.addCleanup(setattr, api, "clipboard", self.original)

    def test_the_routes_exist(self):
        paths = {route.path for route in api.router.routes}
        self.assertEqual(paths, {"/api/clipboard"})

    def test_get_returns_the_text(self):
        payload = api.clipboard_read()
        self.assertEqual(payload["detail"]["text"], "من الكليبورد")

    def test_post_writes_the_text(self):
        api.clipboard_write(api.ClipboardWriteRequest(text="جديد"))
        self.assertEqual(self.backend.writes, ["جديد"])

    def test_a_body_over_the_cap_is_rejected_before_anything_runs(self):
        with self.assertRaises(ValidationError):
            api.ClipboardWriteRequest(text="x" * (MAX_CLIPBOARD_CHARS + 1))
        self.assertEqual(self.backend.writes, [])

    def test_a_refusal_is_a_403(self):
        api.clipboard = ClipboardService(backend=FakeClipboard(error=ClipboardUnavailable("busy")))
        with self.assertRaises(HTTPException) as caught:
            api.clipboard_read()
        self.assertEqual(caught.exception.status_code, 403)


class MainWiringTests(unittest.TestCase):
    def test_main_builds_the_clipboard_and_routes_the_chat_tools(self):
        source = (Path(__file__).resolve().parents[1] / "backend" / "jarvis" / "main.py").read_text(encoding="utf-8-sig")
        self.assertIn("clipboard = ClipboardService(audit=audit)", source)
        self.assertIn("from jarvis.api.clipboard_api import router as clipboard_router", source)
        self.assertIn("app.include_router(clipboard_router)", source)
        self.assertIn('"clipboard_read": "clipboard"', source)


if __name__ == "__main__":
    unittest.main()
