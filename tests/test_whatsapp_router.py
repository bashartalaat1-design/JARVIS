import unittest

from jarvis.desktop.router import AssistantRouter, human_when
from jarvis.whatsapp.desktop import WhatsAppError

try:
    from fakes import FakeNotifications, FakeWhatsApp
except ImportError:  # running as tests.<module>
    from tests.fakes import FakeNotifications, FakeWhatsApp


def build_router(whatsapp=None, notifications=None, llm=None):
    return AssistantRouter(
        whatsapp=whatsapp or FakeWhatsApp(),
        notifications=notifications or FakeNotifications(),
        llm=llm,
        audit=None,
        memory=None,
    )


class SendConfirmationTests(unittest.TestCase):
    def test_preview_does_not_send(self):
        whatsapp = FakeWhatsApp()
        router = build_router(whatsapp)
        result = router.handle("ابعت لأحمد: أنا جاي")
        self.assertEqual(result["status"], "awaiting_confirmation")
        self.assertFalse(result["executed"])
        self.assertEqual(whatsapp.sent_messages(), [])
        self.assertIn("أنا جاي", result["reply"])
        self.assertIn("أحمد", result["reply"])

    def test_confirmation_sends_exactly_the_approved_text_once(self):
        whatsapp = FakeWhatsApp()
        router = build_router(whatsapp)
        router.handle("ابعت لأحمد: أنا جاي")
        result = router.handle("أيوه")
        self.assertTrue(result["executed"])
        self.assertEqual(whatsapp.sent_messages(), [("send_message", "أحمد", "أنا جاي")])

    def test_token_is_single_use(self):
        whatsapp = FakeWhatsApp()
        router = build_router(whatsapp)
        router.handle("ابعت لأحمد: أنا جاي")
        router.handle("أيوه")
        second = router.handle("أيوه")
        self.assertFalse(second["executed"])
        self.assertEqual(len(whatsapp.sent_messages()), 1)

    def test_expired_confirmation_sends_nothing(self):
        whatsapp = FakeWhatsApp()
        router = build_router(whatsapp)
        router.PREVIEW_TTL_SECONDS = 0
        router.handle("ابعت لأحمد: أنا جاي")
        result = router.handle("أيوه")
        self.assertFalse(result["executed"])
        self.assertEqual(result["status"], "expired")
        self.assertEqual(whatsapp.sent_messages(), [])

    def test_wrong_token_sends_nothing(self):
        whatsapp = FakeWhatsApp()
        router = build_router(whatsapp)
        router.handle("ابعت لأحمد: أنا جاي")
        result = router.confirm_send("x" * 24)
        self.assertFalse(result["executed"])
        self.assertEqual(whatsapp.sent_messages(), [])

    def test_cancel_sends_nothing(self):
        whatsapp = FakeWhatsApp()
        router = build_router(whatsapp)
        router.handle("ابعت لأحمد: أنا جاي")
        result = router.handle("لأ")
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(whatsapp.sent_messages(), [])
        self.assertFalse(router.handle("أيوه")["executed"])

    def test_a_new_request_drops_the_armed_message(self):
        whatsapp = FakeWhatsApp()
        router = build_router(whatsapp)
        router.handle("ابعت لأحمد: أنا جاي")
        follow_up = router.handle("افتح واتساب")
        self.assertIn("ولغيت", follow_up["reply"])
        self.assertFalse(router.handle("أيوه")["executed"])
        self.assertEqual(whatsapp.sent_messages(), [])

    def test_send_failure_is_reported_as_not_sent(self):
        whatsapp = FakeWhatsApp(error=WhatsAppError("WhatsApp is not the foreground window"))
        router = build_router(whatsapp)
        router.handle("ابعت لأحمد: أنا جاي")
        result = router.handle("أيوه")
        self.assertFalse(result["executed"])
        self.assertEqual(result["status"], "failed")
        self.assertIn("محاولتش", result["reply"])

    def test_unverified_send_is_not_reported_as_sent(self):
        whatsapp = FakeWhatsApp(sent=False)
        router = build_router(whatsapp)
        router.handle("ابعت لأحمد: أنا جاي")
        result = router.handle("أيوه")
        self.assertEqual(result["status"], "unverified")
        self.assertFalse(result["executed"])
        self.assertIn("مش متأكد", result["reply"])

    def test_send_without_a_chat_asks_first(self):
        whatsapp = FakeWhatsApp()
        router = build_router(whatsapp)
        result = router.prepare_send("", "أنا جاي")
        self.assertEqual(result["status"], "needs_clarification")
        self.assertEqual(whatsapp.sent_messages(), [])

    def test_send_after_opening_a_chat_uses_that_chat(self):
        whatsapp = FakeWhatsApp()
        router = build_router(whatsapp)
        router.handle("افتح شات منى")
        router.handle("ابعتله أنا جاي")
        result = router.handle("أيوه")
        self.assertTrue(result["executed"])
        self.assertEqual(whatsapp.sent_messages(), [("send_message", "منى", "أنا جاي")])


class AutoActionTests(unittest.TestCase):
    def test_opening_whatsapp_does_not_ask(self):
        whatsapp = FakeWhatsApp()
        router = build_router(whatsapp)
        result = router.handle("افتح واتساب")
        self.assertTrue(result["executed"])
        self.assertIn(("ensure_open",), whatsapp.calls)

    def test_reading_messages_does_not_ask(self):
        whatsapp = FakeWhatsApp()
        router = build_router(whatsapp)
        result = router.handle("اقرا آخر الرسايل")
        self.assertTrue(result["executed"])
        self.assertIn("أهلاً", result["reply"])

    def test_notifications_are_summarized_with_sender(self):
        notifications = FakeNotifications(
            items=[
                {"sender": "أحمد", "body": "أنا في الطريق", "received_at": "2026-12-21T15:00:00+00:00"},
                {"sender": "منى", "body": "إزيك", "received_at": "2026-12-21T14:00:00+00:00"},
            ]
        )
        router = build_router(notifications=notifications)
        result = router.handle("مين بعتلي؟")
        self.assertIn("أحمد", result["reply"])
        self.assertIn("أنا في الطريق", result["reply"])
        self.assertIn("منى", result["reply"])

    def test_empty_notifications_explain_the_windows_permission(self):
        notifications = FakeNotifications(items=[], access="denied")
        router = build_router(notifications=notifications)
        result = router.handle("مين بعتلي؟")
        self.assertIn("الإشعارات", result["reply"])
        self.assertIn("الخصوصية", result["reply"])


class HumanWhenTests(unittest.TestCase):
    def test_relative_time_in_egyptian_arabic(self):
        from datetime import datetime, timezone

        now = datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc)
        self.assertEqual(human_when("2026-12-21T17:59:30+00:00", now=now), "دلوقتي")
        self.assertEqual(human_when("2026-12-21T17:58:00+00:00", now=now), "من دقيقتين")
        self.assertEqual(human_when("2026-12-21T15:00:00+00:00", now=now), "من 3 ساعات")


if __name__ == "__main__":
    unittest.main()
