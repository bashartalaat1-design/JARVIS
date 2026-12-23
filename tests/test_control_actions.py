import unittest
from unittest.mock import patch

from jarvis.screen.control_actions import (
    ACTION_CLICK_CONTROL,
    ACTION_FIND,
    ControlActions,
    describe_control_action,
)
from jarvis.screen.ocr import OcrFallback, match_words


def control(name, *, enabled=True, visible=True, left=100, top=200, right=300, bottom=260,
            control_type="Button", automation_id="save"):
    return {
        "control_type": control_type,
        "name": name,
        "automation_id": automation_id,
        "enabled": enabled,
        "visible": visible,
        "bounds": {"left": left, "top": top, "right": right, "bottom": bottom},
        "quality": "exact",
        "source": "uia",
    }


class FakeInput:
    """The input layer, without a mouse. Records every call."""

    def __init__(self, *, click_status="ok", blocked=None, bounds=None):
        self.calls = []
        self.click_status = click_status
        self.blocked = blocked
        self.bounds = bounds or {"left": 0, "top": 0, "width": 1600, "height": 900,
                                 "right": 1599, "bottom": 899}

    def guard(self, action, needs_focus=False):
        self.calls.append(("guard", action, needs_focus))
        return self.blocked

    def screen_bounds(self):
        return dict(self.bounds)

    def click(self, x, y, button="left", clicks=1):
        self.calls.append(("click", x, y, button, clicks))
        return {
            "status": self.click_status,
            "action": "input.click",
            "window_title": "Word",
            "reason": "" if self.click_status == "ok" else "unavailable",
            "message": "",
            "detail": {"x": x, "y": y, "button": button, "clicks": clicks},
        }

    def clicked(self):
        return [call for call in self.calls if call[0] == "click"]


class FakeAudit:
    def __init__(self):
        self.rows = []

    def record(self, event, details):
        self.rows.append((event, dict(details)))

    def events(self):
        return [event for event, _ in self.rows]


class FakeEngine:
    """A stand-in for Tesseract: fixed words, no image is ever read."""

    def __init__(self, words, error=None):
        self.fixed = words
        self.error = error
        self.calls = 0

    def words(self, image_bytes):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return list(self.fixed)


def finder_returning(*matches, window_title="Word"):
    def _finder(text, limit=8):
        return {
            "status": "ok",
            "source": "uia",
            "query": text,
            "window": {"title": window_title, "bounds": {"left": 0, "top": 0, "right": 1200, "bottom": 800}},
            "window_title": window_title,
            "matches": list(matches),
            "count": len(matches),
            "scanned": 12,
        }
    return _finder


class ClickThroughTheInputLayerTests(unittest.TestCase):
    def test_the_click_lands_in_the_middle_of_the_matched_control(self):
        fake_input = FakeInput()
        actions = ControlActions(fake_input, finder=finder_returning(control("حفظ")))
        result = actions.click("حفظ")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(fake_input.clicked(), [("click", 200, 230, "left", 1)])
        self.assertEqual(result["action"], ACTION_CLICK_CONTROL)
        self.assertEqual(result["detail"]["matched_name"], "حفظ")
        self.assertEqual(result["detail"]["match_quality"], "exact")
        self.assertEqual(result["detail"]["source"], "uia")
        self.assertEqual(result["detail"]["window_title"], "Word")
        self.assertEqual(result["detail"]["bounds"], {"left": 100, "top": 200, "right": 300, "bottom": 260})

    def test_the_button_and_the_count_are_passed_through(self):
        fake_input = FakeInput()
        actions = ControlActions(fake_input, finder=finder_returning(control("Save")))
        actions.click("Save", button="right", clicks=2)
        self.assertEqual(fake_input.clicked(), [("click", 200, 230, "right", 2)])

    def test_a_click_count_is_bounded(self):
        fake_input = FakeInput()
        actions = ControlActions(fake_input, finder=finder_returning(control("Save")))
        actions.click("Save", clicks=99)
        self.assertEqual(fake_input.clicked()[0][4], 3)

    def test_an_unknown_button_is_refused_before_anything_is_read(self):
        fake_input = FakeInput()
        calls = []

        def finder(text, limit=8):
            calls.append(text)
            return finder_returning(control("حفظ"))(text, limit)

        actions = ControlActions(fake_input, finder=finder)
        result = actions.click("حفظ", button="fourth")
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "invalid_argument")
        self.assertEqual(calls, [])
        self.assertEqual(fake_input.clicked(), [])

    def test_a_failed_click_is_reported_as_a_failure(self):
        fake_input = FakeInput(click_status="failed")
        actions = ControlActions(fake_input, finder=finder_returning(control("حفظ")))
        result = actions.click("حفظ")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["detail"]["matched_name"], "حفظ")


class RefusalTests(unittest.TestCase):
    def test_a_disabled_control_is_refused_and_nothing_is_clicked(self):
        fake_input = FakeInput()
        actions = ControlActions(fake_input, finder=finder_returning(control("حفظ", enabled=False)))
        result = actions.click("حفظ")
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "control_disabled")
        self.assertEqual(fake_input.clicked(), [])

    def test_an_invisible_control_is_refused(self):
        fake_input = FakeInput()
        actions = ControlActions(fake_input, finder=finder_returning(control("حفظ", visible=False)))
        result = actions.click("حفظ")
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "control_not_visible")
        self.assertEqual(fake_input.clicked(), [])

    def test_a_disabled_control_is_preferred_over_a_clickable_other_one(self):
        # Both match; the disabled exact one is the button he meant, so the answer
        # is "it is disabled", not a click on something else.
        fake_input = FakeInput()
        actions = ControlActions(
            fake_input,
            finder=finder_returning(
                {**control("حفظ باسم", left=10, top=10, right=60, bottom=40), "quality": "prefix"},
                control("حفظ", enabled=False),
            ),
        )
        result = actions.click("حفظ")
        self.assertEqual(result["reason"], "control_disabled")
        self.assertEqual(result["detail"]["matched_name"], "حفظ")
        self.assertEqual(fake_input.clicked(), [])

    def test_the_secure_desktop_stops_the_click_before_the_window_is_read(self):
        blocked = {
            "status": "refused",
            "action": "input.click",
            "window_title": "",
            "reason": "secure_desktop",
            "message": "The secure desktop is in front.",
            "detail": {},
        }
        fake_input = FakeInput(blocked=blocked)
        reads = []

        def finder(text, limit=8):
            reads.append(text)
            return finder_returning(control("حفظ"))(text, limit)

        actions = ControlActions(fake_input, finder=finder)
        result = actions.click("حفظ")
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "secure_desktop")
        self.assertEqual(reads, [])
        self.assertEqual(fake_input.clicked(), [])

    def test_a_control_with_no_area_is_refused(self):
        fake_input = FakeInput()
        actions = ControlActions(fake_input, finder=finder_returning(control("حفظ", left=50, top=50, right=50, bottom=50)))
        result = actions.click("حفظ")
        self.assertEqual(result["reason"], "control_has_no_size")
        self.assertEqual(fake_input.clicked(), [])

    def test_an_empty_name_is_refused(self):
        fake_input = FakeInput()
        actions = ControlActions(fake_input, finder=finder_returning())
        result = actions.click("   ")
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "invalid_argument")


class OcrFallbackTests(unittest.TestCase):
    def build(self, words, *, window_bounds=None, fake_input=None):
        fake_input = fake_input or FakeInput()
        engine = FakeEngine(words)
        ocr = OcrFallback(capture=lambda: (b"fake-png", {"width": 800, "height": 450}), engine=engine)
        with patch("jarvis.screen.ocr.ocr_engine_status", return_value={"available": True, "reason": ""}):
            actions = ControlActions(fake_input, finder=finder_returning(), ocr=ocr)
            result = actions.click("حفظ")
        return result, fake_input, engine

    def test_the_words_on_screen_are_clicked_when_uia_has_nothing(self):
        words = [
            {"text": "ملف", "left": 10, "top": 10, "width": 40, "height": 20, "confidence": 90},
            {"text": "حفظ", "left": 200, "top": 100, "width": 60, "height": 24, "confidence": 88},
        ]
        result, fake_input, engine = self.build(words)
        self.assertEqual(engine.calls, 1)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["detail"]["source"], "ocr")
        self.assertEqual(result["detail"]["matched_name"], "حفظ")
        # The picture is half the width of the screen here, so every pixel doubles.
        self.assertEqual(fake_input.clicked(), [("click", 460, 224, "left", 1)])

    def test_a_missing_engine_is_a_clear_status_not_an_exception(self):
        fake_input = FakeInput()
        ocr = OcrFallback(capture=lambda: (b"png", {"width": 800, "height": 450}), engine=FakeEngine([]))
        with patch(
            "jarvis.screen.ocr.ocr_engine_status",
            return_value={"available": False, "reason": "tesseract_binary_missing", "detail": {"hint": "install"}},
        ):
            actions = ControlActions(fake_input, finder=finder_returning(), ocr=ocr)
            result = actions.click("حفظ")
        self.assertEqual(result["status"], "ocr_unavailable")
        self.assertEqual(result["reason"], "tesseract_binary_missing")
        self.assertIn("tesseract_binary_missing", result["detail"]["ocr"]["reason"])
        self.assertEqual(fake_input.clicked(), [])

    def test_an_engine_that_breaks_is_a_failure_not_a_crash(self):
        from jarvis.screen.ocr import OcrUnavailable

        fake_input = FakeInput()
        ocr = OcrFallback(
            capture=lambda: (b"png", {"width": 800, "height": 450}),
            engine=FakeEngine([], error=OcrUnavailable("tesseract_binary_missing", "no binary")),
        )
        with patch("jarvis.screen.ocr.ocr_engine_status", return_value={"available": True, "reason": ""}):
            actions = ControlActions(fake_input, finder=finder_returning(), ocr=ocr)
            result = actions.click("حفظ")
        self.assertEqual(result["status"], "ocr_unavailable")
        self.assertEqual(fake_input.clicked(), [])

    def test_words_outside_the_window_in_front_are_ignored(self):
        words = [{"text": "حفظ", "left": 700, "top": 400, "width": 60, "height": 24, "confidence": 90}]
        fake_input = FakeInput()
        engine = FakeEngine(words)
        ocr = OcrFallback(capture=lambda: (b"png", {"width": 800, "height": 450}), engine=engine)
        with patch("jarvis.screen.ocr.ocr_engine_status", return_value={"available": True, "reason": ""}):
            actions = ControlActions(fake_input, finder=finder_returning(), ocr=ocr)
            result = actions.click("حفظ")
        # The window ends at y=800 in screen pixels; this word is at 800 already, so
        # its centre (824) is outside it and the click is refused rather than sent.
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "not_found")
        self.assertEqual(fake_input.clicked(), [])


class WordMatchingTests(unittest.TestCase):
    def test_a_two_word_label_is_matched_as_one_box(self):
        words = [
            {"text": "حفظ", "left": 10, "top": 10, "width": 40, "height": 20, "confidence": 90},
            {"text": "باسم", "left": 55, "top": 10, "width": 45, "height": 20, "confidence": 90},
        ]
        matches = match_words(words, "حفظ باسم")
        self.assertTrue(matches)
        self.assertEqual(matches[0]["name"], "حفظ باسم")
        self.assertEqual(matches[0]["bounds"], {"left": 10, "top": 10, "right": 100, "bottom": 30})

    def test_an_empty_query_matches_nothing(self):
        self.assertEqual(match_words([{"text": "حفظ", "left": 0, "top": 0, "width": 1, "height": 1}], "  "), [])


class AuditTests(unittest.TestCase):
    def test_the_click_is_audited_with_the_name_and_never_the_screen_text(self):
        audit = FakeAudit()
        fake_input = FakeInput()
        actions = ControlActions(fake_input, audit=audit, finder=finder_returning(control("حفظ")))
        actions.click("حفظ")
        self.assertIn("screen_control_clicked", audit.events())
        row = next(details for event, details in audit.rows if event == "screen_control_clicked")
        self.assertEqual(row["window_title"], "Word")
        self.assertEqual(row["matched_name"], "حفظ")
        self.assertEqual(row["match_quality"], "exact")
        self.assertNotIn("text", row)
        self.assertNotIn("screen_text", row)

    def test_a_refusal_is_audited(self):
        audit = FakeAudit()
        actions = ControlActions(FakeInput(), audit=audit, finder=finder_returning(control("حفظ", enabled=False)))
        actions.click("حفظ")
        self.assertIn("screen_control_refused", audit.events())


class FindTests(unittest.TestCase):
    def test_find_lists_the_matches_and_does_not_click(self):
        fake_input = FakeInput()
        actions = ControlActions(fake_input, finder=finder_returning(control("حفظ"), control("حفظ باسم")))
        result = actions.find("حفظ")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["action"], ACTION_FIND)
        self.assertEqual(result["detail"]["count"], 2)
        self.assertEqual(fake_input.clicked(), [])
        self.assertEqual(fake_input.calls, [])

    def test_find_falls_back_to_the_words_on_screen(self):
        words = [{"text": "إرسال", "left": 10, "top": 10, "width": 60, "height": 20, "confidence": 80}]
        ocr = OcrFallback(capture=lambda: (b"png", {"width": 800, "height": 450}), engine=FakeEngine(words))
        with patch("jarvis.screen.ocr.ocr_engine_status", return_value={"available": True, "reason": ""}):
            actions = ControlActions(FakeInput(), finder=finder_returning(), ocr=ocr)
            result = actions.find("إرسال")
        self.assertEqual(result["detail"]["source"], "ocr")
        self.assertEqual(result["detail"]["count"], 1)


class ReplyTests(unittest.TestCase):
    def test_the_arabic_reply_names_the_control_and_the_window(self):
        result = {
            "status": "ok",
            "action": ACTION_CLICK_CONTROL,
            "window_title": "Word",
            "detail": {"matched_name": "حفظ", "button": "left", "clicks": 1, "source": "uia"},
        }
        self.assertEqual(describe_control_action(result, arabic=True), "دوست على «حفظ» في Word.")

    def test_the_english_reply_says_what_it_clicked(self):
        result = {
            "status": "ok",
            "action": ACTION_CLICK_CONTROL,
            "window_title": "Word",
            "detail": {"matched_name": "Save", "button": "left", "clicks": 1, "source": "uia"},
        }
        self.assertEqual(describe_control_action(result, arabic=False), 'Clicked "Save" in "Word".')

    def test_a_missing_control_says_so(self):
        result = {
            "status": "refused",
            "action": ACTION_CLICK_CONTROL,
            "window_title": "Word",
            "reason": "not_found",
            "detail": {"query": "إرسال"},
        }
        self.assertIn("إرسال", describe_control_action(result, arabic=True))

    def test_ocr_unavailable_names_the_missing_piece(self):
        result = {
            "status": "ocr_unavailable",
            "action": ACTION_CLICK_CONTROL,
            "reason": "tesseract_binary_missing",
            "detail": {"ocr": {"reason": "tesseract_binary_missing"}},
        }
        text = describe_control_action(result, arabic=True)
        self.assertIn("Tesseract", text)


if __name__ == "__main__":
    unittest.main()
