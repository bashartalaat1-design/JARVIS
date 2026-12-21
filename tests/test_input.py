import ctypes
import json
import unittest
from unittest.mock import patch

from jarvis.screen import input as input_module
from jarvis.screen.input import (
    ACTION_CLICK,
    ACTION_DRAG,
    ACTION_KEYS,
    ACTION_POINTER,
    ACTION_SCROLL,
    ACTION_TYPE,
    INPUT,
    MAX_TEXT_LENGTH,
    InputController,
    InputUnavailable,
    InvalidInput,
    combo_label,
    describe_input,
    normalize_combo,
    parse_point,
    parse_rect,
    parse_scroll,
)

KEYBOARD = 1
MOUSE = 0


class FakeAudit:
    def __init__(self):
        self.events = []

    def record(self, event_type, details):
        self.events.append((event_type, details))


class FakeUser32:
    """Only the user32 calls the controller makes, recorded instead of executed."""

    def __init__(
        self,
        *,
        bounds=(0, 0, 1920, 1080),
        cursor=(10, 20),
        title="Notepad",
        foreground=1,
        desktop_name="Default",
        input_desktop=1,
        send_limit=None,
        fail_move_after=None,
    ):
        self.bounds = bounds
        self.cursor = cursor
        self.title = title
        self.foreground = foreground
        self.desktop_name = desktop_name
        self.input_desktop = input_desktop
        self.send_limit = send_limit
        self.fail_move_after = fail_move_after
        self.sent = []
        self.moves = []
        self.closed = 0

    def GetSystemMetrics(self, index):
        left, top, width, height = self.bounds
        return {76: left, 77: top, 78: width, 79: height}[index]

    def GetCursorPos(self, reference):
        reference._obj.x, reference._obj.y = self.cursor
        return 1

    def SetCursorPos(self, x, y):
        if self.fail_move_after is not None and len(self.moves) >= self.fail_move_after:
            raise InputUnavailable("Windows did not move the pointer.")
        self.moves.append((x, y))
        self.cursor = (x, y)
        return 1

    def GetForegroundWindow(self):
        return self.foreground

    def GetWindowTextW(self, hwnd, buffer, size):
        buffer.value = self.title
        return len(self.title)

    def OpenInputDesktop(self, flags, inherit, access):
        return self.input_desktop

    def CloseDesktop(self, handle):
        self.closed += 1
        return 1

    def GetUserObjectInformationW(self, handle, index, buffer, size, needed):
        buffer.value = self.desktop_name
        return 1

    def SendInput(self, count, array, size):
        events = [array[index] for index in range(count)]
        self.sent.append(events)
        if self.send_limit is not None:
            return min(count, self.send_limit)
        return count

    def events(self):
        return [event for batch in self.sent for event in batch]


class ControllerTestCase(unittest.TestCase):
    def build(self, fake=None, audit=None, password=None, windows=True):
        fake = fake if fake is not None else FakeUser32()
        audit = audit if audit is not None else FakeAudit()
        patchers = [
            patch.object(input_module, "platform_supported", return_value=windows),
            patch.object(input_module, "_user32", return_value=fake),
            patch.object(input_module, "focused_element_is_password", return_value=password),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        return InputController(audit=audit, key_delay=0, dpi_aware=False), fake, audit


class EventStructureTests(unittest.TestCase):
    def test_input_struct_matches_the_windows_layout(self):
        expected = 28 if ctypes.sizeof(ctypes.c_void_p) == 4 else 40
        self.assertEqual(ctypes.sizeof(INPUT), expected)

    def test_key_event_marks_extended_keys(self):
        plain = InputController._key_event(0x41)
        extended = InputController._key_event(0x26)
        self.assertEqual(plain.type, KEYBOARD)
        self.assertEqual(plain.ki.wVk, 0x41)
        self.assertEqual(plain.ki.dwFlags, 0)
        self.assertTrue(extended.ki.dwFlags & input_module.KEYEVENTF_EXTENDEDKEY)

    def test_key_release_sets_the_keyup_flag(self):
        released = InputController._key_event(0x41, up=True)
        self.assertEqual(released.ki.dwFlags, input_module.KEYEVENTF_KEYUP)

    def test_unicode_event_carries_the_character_as_a_scan_code(self):
        event = InputController._unicode_event(0x0628)
        self.assertEqual(event.ki.wVk, 0)
        self.assertEqual(event.ki.wScan, 0x0628)
        self.assertTrue(event.ki.dwFlags & input_module.KEYEVENTF_UNICODE)

    def test_negative_wheel_data_is_two_s_complement(self):
        event = InputController._mouse_event(input_module.MOUSEEVENTF_WHEEL, (-360) & 0xFFFFFFFF)
        self.assertEqual(event.type, MOUSE)
        self.assertEqual(event.mi.mouseData, 0xFFFFFE98)


class ParserTests(unittest.TestCase):
    def test_point_needs_exactly_two_numbers(self):
        self.assertEqual(parse_point("120,450"), (120, 450))
        self.assertEqual(parse_point("(120, 450)"), (120, 450))
        self.assertEqual(parse_point("x=120 y=450"), (120, 450))
        self.assertIsNone(parse_point("3 clicks at 120,450"))
        self.assertIsNone(parse_point("120"))
        self.assertIsNone(parse_point(""))
        self.assertIsNone(parse_point(None))

    def test_rect_needs_four_numbers(self):
        self.assertEqual(parse_rect("100,200,400,600"), (100, 200, 400, 600))
        self.assertIsNone(parse_rect("100,200,400"))
        self.assertIsNone(parse_rect("1,2"))

    def test_scroll_reads_direction_and_size(self):
        self.assertEqual(parse_scroll("down 3"), -3)
        self.assertEqual(parse_scroll("up 2"), 2)
        self.assertEqual(parse_scroll("-3"), -3)
        self.assertEqual(parse_scroll("3"), 3)
        self.assertEqual(parse_scroll("تحت 5"), -5)
        self.assertEqual(parse_scroll("فوق"), 1)
        self.assertEqual(parse_scroll(""), 1)
        self.assertIsNone(parse_scroll("1,2"))

    def test_scroll_is_capped(self):
        self.assertEqual(parse_scroll("down 900"), -40)

    def test_combo_is_split_into_key_codes(self):
        self.assertEqual(normalize_combo("ctrl+shift+esc"), (0x11, 0x10, 0x1B))
        self.assertEqual(normalize_combo("Ctrl + S"), (0x11, 0x53))
        self.assertEqual(normalize_combo("f5"), (0x74,))

    def test_combo_rejects_unknown_and_empty(self):
        with self.assertRaises(InvalidInput):
            normalize_combo("ctrl+notakey")
        with self.assertRaises(InvalidInput):
            normalize_combo("   ")
        with self.assertRaises(InvalidInput):
            normalize_combo("ctrl+shift+alt+win+d")

    def test_combo_label_is_readable(self):
        self.assertEqual(combo_label(normalize_combo("ctrl+s")), "ctrl+s")
        self.assertEqual(combo_label(normalize_combo("alt+tab")), "alt+tab")
        self.assertEqual(combo_label(normalize_combo("f5")), "f5")


class TypeTextTests(ControllerTestCase):
    def test_types_arabic_as_unicode_events(self):
        controller, fake, _ = self.build()
        result = controller.type_text("مرحبا")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["detail"]["chars"], 5)
        self.assertEqual(result["window_title"], "Notepad")
        events = fake.events()
        self.assertEqual(len(events), 10)
        scans = [event.ki.wScan for event in events]
        self.assertIn(0x0645, scans)
        self.assertTrue(all(event.ki.dwFlags & input_module.KEYEVENTF_UNICODE for event in events))

    def test_newline_is_pressed_as_enter(self):
        controller, fake, _ = self.build()
        controller.type_text("a\nb")
        events = fake.events()
        self.assertEqual(len(events), 6)
        self.assertIn(0x0D, [event.ki.wVk for event in events])

    def test_refuses_empty_text(self):
        controller, fake, _ = self.build()
        result = controller.type_text("   ")
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "invalid_argument")
        self.assertEqual(fake.sent, [])

    def test_refuses_text_over_the_cap(self):
        controller, fake, _ = self.build()
        result = controller.type_text("x" * (MAX_TEXT_LENGTH + 1))
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "too_long")
        self.assertEqual(fake.sent, [])

    def test_audit_never_records_the_typed_text(self):
        audit = FakeAudit()
        controller, _, _ = self.build(audit=audit)
        controller.type_text("my secret password")
        self.assertTrue(audit.events)
        event_type, details = audit.events[0]
        self.assertEqual(event_type, "input_typed")
        self.assertEqual(details["chars"], 18)
        self.assertEqual(details["window_title"], "Notepad")
        self.assertNotIn("secret", json.dumps(details, ensure_ascii=False))

    def test_refuses_a_password_field(self):
        controller, fake, audit = self.build(password=True)
        result = controller.type_text("hunter2")
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "password_field")
        self.assertEqual(fake.sent, [])
        self.assertEqual(audit.events[0][0], "input_refused")
        self.assertNotIn("hunter2", json.dumps(audit.events[0][1], ensure_ascii=False))

    def test_refuses_the_secure_desktop(self):
        controller, fake, _ = self.build(fake=FakeUser32(desktop_name="Winlogon"))
        result = controller.type_text("hello")
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "secure_desktop")
        self.assertEqual(fake.sent, [])

    def test_refuses_when_there_is_no_foreground_window(self):
        controller, fake, _ = self.build(fake=FakeUser32(foreground=0))
        result = controller.type_text("hello")
        self.assertEqual(result["reason"], "secure_desktop")
        self.assertEqual(fake.sent, [])

    def test_refuses_when_the_input_desktop_is_not_ours(self):
        controller, fake, _ = self.build(fake=FakeUser32(input_desktop=0))
        result = controller.type_text("hello")
        self.assertEqual(result["reason"], "secure_desktop")

    def test_refuses_off_windows(self):
        controller, fake, _ = self.build(windows=False)
        result = controller.type_text("hello")
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "not_windows")
        self.assertEqual(fake.sent, [])

    def test_a_short_send_is_a_failure_not_a_success(self):
        controller, _, _ = self.build(fake=FakeUser32(send_limit=1))
        result = controller.type_text("abc")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["reason"], "unavailable")


class ClickTests(ControllerTestCase):
    def test_clicks_a_point_and_moves_the_pointer(self):
        controller, fake, _ = self.build()
        result = controller.click(100, 200)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(fake.moves, [(100, 200)])
        flags = [event.mi.dwFlags for event in fake.events()]
        self.assertEqual(flags, [input_module.MOUSEEVENTF_LEFTDOWN, input_module.MOUSEEVENTF_LEFTUP])

    def test_right_click_uses_the_right_flags(self):
        controller, fake, _ = self.build()
        controller.click(10, 10, "right")
        flags = [event.mi.dwFlags for event in fake.events()]
        self.assertEqual(flags, [input_module.MOUSEEVENTF_RIGHTDOWN, input_module.MOUSEEVENTF_RIGHTUP])

    def test_double_click_sends_two_pairs(self):
        controller, fake, _ = self.build()
        result = controller.click(10, 10, "left", 2)
        self.assertEqual(result["detail"]["clicks"], 2)
        self.assertEqual(len(fake.events()), 4)

    def test_refuses_a_point_outside_the_virtual_screen(self):
        controller, fake, _ = self.build()
        result = controller.click(5000, 10)
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "out_of_bounds")
        self.assertEqual(result["detail"]["right"], 1919)
        self.assertEqual(fake.sent, [])
        self.assertEqual(fake.moves, [])

    def test_accepts_a_second_monitor_to_the_left(self):
        controller, fake, _ = self.build(fake=FakeUser32(bounds=(-1920, 0, 3840, 1080)))
        result = controller.click(-1500, 500)
        self.assertEqual(result["status"], "ok")

    def test_refuses_an_unknown_button(self):
        controller, fake, _ = self.build()
        result = controller.click(10, 10, "thumb")
        self.assertEqual(result["reason"], "invalid_argument")

    def test_refuses_a_click_in_a_password_field(self):
        controller, fake, _ = self.build(password=True)
        result = controller.click(10, 10)
        self.assertEqual(result["reason"], "password_field")
        self.assertEqual(fake.sent, [])


class PressKeysTests(ControllerTestCase):
    def test_presses_the_combo_in_order_and_releases_it_in_reverse(self):
        controller, fake, _ = self.build()
        result = controller.press_keys("ctrl+s")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["detail"]["combo"], "ctrl+s")
        sequence = [(event.ki.wVk, bool(event.ki.dwFlags & input_module.KEYEVENTF_KEYUP)) for event in fake.events()]
        self.assertEqual(sequence, [(0x11, False), (0x53, False), (0x53, True), (0x11, True)])

    def test_refuses_an_unparsable_combo(self):
        controller, fake, _ = self.build()
        result = controller.press_keys("ctrl+banana")
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "invalid_argument")
        self.assertEqual(fake.sent, [])

    def test_audit_records_the_combo_and_the_window(self):
        audit = FakeAudit()
        controller, _, _ = self.build(audit=audit)
        controller.press_keys("ctrl+s")
        event_type, details = audit.events[0]
        self.assertEqual(event_type, "input_keys_pressed")
        self.assertEqual(details["combo"], "ctrl+s")
        self.assertEqual(details["window_title"], "Notepad")


class ScrollTests(ControllerTestCase):
    def test_scrolls_down_with_negative_wheel_data(self):
        controller, fake, _ = self.build()
        result = controller.scroll(-3)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["detail"]["notches"], -3)
        self.assertEqual(fake.events()[0].mi.mouseData, (-360) & 0xFFFFFFFF)

    def test_scrolls_up(self):
        controller, fake, _ = self.build()
        controller.scroll(2)
        self.assertEqual(fake.events()[0].mi.mouseData, 240)

    def test_zero_does_nothing(self):
        controller, fake, _ = self.build()
        result = controller.scroll(0)
        self.assertEqual(result["reason"], "invalid_argument")
        self.assertEqual(fake.sent, [])

    def test_amount_is_capped(self):
        controller, fake, _ = self.build()
        result = controller.scroll(-900)
        self.assertEqual(result["detail"]["notches"], -40)


class DragTests(ControllerTestCase):
    def test_drags_between_two_points(self):
        controller, fake, _ = self.build()
        result = controller.drag(100, 200, 400, 600)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(fake.moves[0], (100, 200))
        self.assertEqual(fake.moves[-1], (400, 600))
        flags = [event.mi.dwFlags for event in fake.events()]
        self.assertEqual(flags[0], input_module.MOUSEEVENTF_LEFTDOWN)
        self.assertEqual(flags[-1], input_module.MOUSEEVENTF_LEFTUP)

    def test_refuses_a_drag_that_leaves_the_screen(self):
        controller, fake, _ = self.build()
        result = controller.drag(100, 200, 100, 5000)
        self.assertEqual(result["reason"], "out_of_bounds")
        self.assertEqual(fake.sent, [])

    def test_releases_the_button_when_a_move_fails(self):
        controller, fake, _ = self.build(fake=FakeUser32(fail_move_after=1))
        result = controller.drag(100, 200, 400, 600)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(fake.events()[-1].mi.dwFlags, input_module.MOUSEEVENTF_LEFTUP)


class DpiAwarenessTests(ControllerTestCase):
    def test_the_process_is_made_dpi_aware_once_before_input(self):
        calls = []
        patcher = patch.object(input_module, "_ensure_dpi_awareness", lambda: calls.append(1))
        patcher.start()
        self.addCleanup(patcher.stop)
        controller, _, _ = self.build()
        controller.dpi_aware = True
        controller.press_keys("ctrl+s")
        self.assertEqual(calls, [1])


class PointerTests(ControllerTestCase):
    def test_reports_position_bounds_and_limits(self):
        controller, _, _ = self.build()
        result = controller.pointer()
        self.assertEqual(result["status"], "ok")
        self.assertEqual((result["detail"]["x"], result["detail"]["y"]), (10, 20))
        self.assertEqual(result["detail"]["width"], 1920)
        self.assertEqual(result["detail"]["limits"]["max_text_length"], MAX_TEXT_LENGTH)


class RunToolTests(ControllerTestCase):
    def test_type_text_uses_the_text_field(self):
        controller, fake, _ = self.build()
        result = controller.run_tool("type_text", "", "hello there")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["detail"]["chars"], 11)

    def test_click_at_parses_the_argument(self):
        controller, fake, _ = self.build()
        result = controller.run_tool("click_at", "120,450")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(fake.moves, [(120, 450)])

    def test_click_at_without_a_clear_point_is_refused(self):
        controller, fake, _ = self.build()
        result = controller.run_tool("click_at", "the blue button")
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "invalid_argument")
        self.assertEqual(fake.sent, [])

    def test_click_at_can_ask_for_the_right_button(self):
        controller, fake, _ = self.build()
        result = controller.run_tool("click_at", "right 800,200")
        self.assertEqual(result["detail"]["button"], "right")
        flags = [event.mi.dwFlags for event in fake.events()]
        self.assertEqual(flags, [input_module.MOUSEEVENTF_RIGHTDOWN, input_module.MOUSEEVENTF_RIGHTUP])

    def test_click_at_can_ask_for_a_double_click(self):
        controller, fake, _ = self.build()
        result = controller.run_tool("click_at", "double 10,20")
        self.assertEqual(result["detail"]["clicks"], 2)
        self.assertEqual(len(fake.events()), 4)

    def test_click_at_defaults_to_one_left_click(self):
        controller, fake, _ = self.build()
        result = controller.run_tool("click_at", "10,20")
        self.assertEqual(result["detail"]["button"], "left")
        self.assertEqual(result["detail"]["clicks"], 1)

    def test_scroll_parses_words(self):
        controller, fake, _ = self.build()
        result = controller.run_tool("scroll", "down 2")
        self.assertEqual(result["detail"]["notches"], -2)

    def test_drag_parses_four_numbers(self):
        controller, fake, _ = self.build()
        result = controller.run_tool("drag", "1,2,300,400")
        self.assertEqual(result["status"], "ok")

    def test_cursor_position_needs_no_argument(self):
        controller, _, _ = self.build()
        result = controller.run_tool("cursor_position")
        self.assertEqual(result["action"], ACTION_POINTER)

    def test_unknown_tool_is_refused(self):
        controller, fake, _ = self.build()
        result = controller.run_tool("format_disk")
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "unknown_tool")


class TypingIntentTests(unittest.TestCase):
    """"اكتب" must reach the keyboard, not the WhatsApp sender."""

    def test_arabic_writing_a_text_is_not_a_whatsapp_message(self):
        from jarvis.desktop import intents
        from jarvis.desktop.intents import parse_intent

        for message in ("اكتب hello world", "اكتب في النافذة: hello", "اكتب hello في النوتة"):
            with self.subTest(message=message):
                self.assertEqual(parse_intent(message).kind, intents.NONE)

    def test_writing_to_a_named_person_is_still_a_message(self):
        from jarvis.desktop import intents
        from jarvis.desktop.intents import parse_intent

        for message in ("اكتب لأحمد: أنا جاي", "ابعت لأحمد أنا جاي"):
            with self.subTest(message=message):
                intent = parse_intent(message)
                self.assertEqual(intent.kind, intents.WHATSAPP_SEND_MESSAGE)
                self.assertEqual(intent.chat, "أحمد")


class DescribeTests(unittest.TestCase):
    def test_arabic_success_sentences(self):
        typed = {"status": "ok", "action": ACTION_TYPE, "detail": {"chars": 12}, "window_title": "Notepad"}
        self.assertIn("12", describe_input(typed, arabic=True))
        self.assertIn("Notepad", describe_input(typed, arabic=True))
        keys = {"status": "ok", "action": ACTION_KEYS, "detail": {"combo": "ctrl+s"}}
        self.assertIn("ctrl+s", describe_input(keys, arabic=True))
        click = {
            "status": "ok",
            "action": ACTION_CLICK,
            "detail": {"x": 5, "y": 6, "button": "left", "clicks": 1},
        }
        self.assertIn("(5, 6)", describe_input(click, arabic=True))
        scroll = {"status": "ok", "action": ACTION_SCROLL, "detail": {"notches": -3}}
        self.assertIn("3", describe_input(scroll, arabic=True))
        drag = {"status": "ok", "action": ACTION_DRAG, "detail": {"x1": 1, "y1": 2, "x2": 3, "y2": 4}}
        self.assertIn("(3, 4)", describe_input(drag, arabic=True))

    def test_english_success_sentences(self):
        typed = {"status": "ok", "action": ACTION_TYPE, "detail": {"chars": 4}, "window_title": "Word"}
        self.assertIn("Typed 4 characters", describe_input(typed, arabic=False))
        self.assertIn("Word", describe_input(typed, arabic=False))

    def test_refusals_say_what_to_do_instead(self):
        secure = {"status": "refused", "action": ACTION_TYPE, "reason": "secure_desktop", "detail": {}}
        self.assertIn("UAC", describe_input(secure, arabic=True))
        self.assertIn("secure desktop", describe_input(secure, arabic=False))
        password = {"status": "refused", "action": ACTION_TYPE, "reason": "password_field", "detail": {}}
        self.assertIn("كلمة سر", describe_input(password, arabic=True))
        self.assertIn("password field", describe_input(password, arabic=False))

    def test_out_of_bounds_names_the_screen(self):
        result = {
            "status": "refused",
            "action": ACTION_CLICK,
            "reason": "out_of_bounds",
            "detail": {"left": 0, "top": 0, "right": 1919, "bottom": 1079},
        }
        text = describe_input(result, arabic=False)
        self.assertIn("1919", text)
        self.assertIn("1079", text)

    def test_failure_never_claims_success(self):
        result = {"status": "failed", "action": ACTION_TYPE, "reason": "unavailable", "detail": {"error": 5}}
        text = describe_input(result, arabic=False)
        self.assertIn("did not accept", text)
        self.assertIn("5", text)


if __name__ == "__main__":
    unittest.main()
