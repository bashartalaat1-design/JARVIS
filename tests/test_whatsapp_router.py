import unittest
from unittest import mock

from jarvis.desktop.router import AssistantRouter, human_when
from jarvis.security.permissions import ActionTier, PermissionDecision, decide as real_decide
from jarvis.whatsapp.desktop import WhatsAppError

try:
    from fakes import FakeAudit, FakeNotifications, FakeWhatsApp
except ImportError:  # running as tests.<module>
    from tests.fakes import FakeAudit, FakeNotifications, FakeWhatsApp


def build_router(whatsapp=None, notifications=None, llm=None, audit=None):
    return AssistantRouter(
        whatsapp=whatsapp or FakeWhatsApp(),
        notifications=notifications or FakeNotifications(),
        llm=llm,
        audit=audit,
        memory=None,
    )


class AutoSendTests(unittest.TestCase):
    """A message he asked for goes out, and the reply says what went where."""

    def test_a_send_goes_out_without_asking(self):
        whatsapp = FakeWhatsApp()
        audit = FakeAudit()
        router = build_router(whatsapp, audit=audit)

        result = router.handle("ابعت لأحمد: أنا جاي")

        self.assertTrue(result["executed"])
        self.assertEqual(result["status"], "ok")
        self.assertEqual(whatsapp.sent_messages(), [("send_message", "أحمد", "أنا جاي")])
        self.assertIn("أحمد", result["reply"])
        self.assertIn("أنا جاي", result["reply"])
        self.assertNotIn("أأكد", result["reply"])
        self.assertIsNone(result["confirmation"])
        self.assertFalse(router.has_pending_confirmation)

    def test_the_send_writes_its_own_audit_row(self):
        audit = FakeAudit()
        build_router(audit=audit).handle("ابعت لأحمد: أنا جاي")

        self.assertIn("whatsapp_message_sent", audit.names())
        self.assertNotIn("whatsapp_send_preview", audit.names())
        row = audit.find("whatsapp_message_sent")[0]
        self.assertEqual(row["chat"], "أحمد")
        self.assertEqual(row["chars"], len("أنا جاي"))

    def test_a_yes_after_the_send_does_not_send_it_again(self):
        whatsapp = FakeWhatsApp()
        router = build_router(whatsapp)
        router.handle("ابعت لأحمد: أنا جاي")

        second = router.handle("أيوه")

        self.assertFalse(second["executed"])
        self.assertEqual(len(whatsapp.sent_messages()), 1)

    def test_an_unverified_chat_refuses_and_types_nothing(self):
        """The gate that matters: a chat that cannot be confirmed is a refusal.

        The controller refuses inside ``send_message`` before a character reaches
        the composer, so the only thing the router may report is that nothing was
        sent. This is the test that keeps the auto tier safe.
        """
        whatsapp = FakeWhatsApp(verified=False)
        audit = FakeAudit()
        router = build_router(whatsapp, audit=audit)

        result = router.handle("ابعت لأحمد: أنا جاي")

        self.assertEqual(result["status"], "refused")
        self.assertFalse(result["executed"])
        self.assertEqual(whatsapp.sent_messages(), [])
        self.assertIn("مبعتتش", result["reply"])
        self.assertIn("أحمد", result["reply"])
        self.assertIn("whatsapp_send_refused", audit.names())
        self.assertEqual(audit.find("whatsapp_send_refused")[0]["chat"], "أحمد")

    def test_send_failure_is_reported_as_not_sent(self):
        whatsapp = FakeWhatsApp(error=WhatsAppError("WhatsApp is not the foreground window"))
        router = build_router(whatsapp)

        result = router.handle("ابعت لأحمد: أنا جاي")

        self.assertFalse(result["executed"])
        self.assertEqual(result["status"], "failed")
        self.assertIn("محاولتش", result["reply"])

    def test_a_send_the_controller_cannot_confirm_is_not_reported_as_sent(self):
        whatsapp = FakeWhatsApp(sent=False)
        router = build_router(whatsapp)

        result = router.handle("ابعت لأحمد: أنا جاي")

        self.assertEqual(result["status"], "unverified")
        self.assertFalse(result["executed"])
        self.assertIn("مش متأكد", result["reply"])

    def test_send_without_a_chat_asks_first_and_sends_nothing(self):
        whatsapp = FakeWhatsApp()
        router = build_router(whatsapp)

        result = router.prepare_send("", "أنا جاي")

        self.assertEqual(result["status"], "needs_clarification")
        self.assertEqual(whatsapp.sent_messages(), [])

    def test_send_without_text_asks_first_and_sends_nothing(self):
        whatsapp = FakeWhatsApp()
        router = build_router(whatsapp)

        result = router.prepare_send("أحمد", "   ")

        self.assertEqual(result["status"], "needs_clarification")
        self.assertEqual(whatsapp.sent_messages(), [])

    def test_send_after_opening_a_chat_uses_that_chat(self):
        whatsapp = FakeWhatsApp()
        router = build_router(whatsapp)

        router.handle("افتح شات منى")
        result = router.handle("ابعتله أنا جاي")

        self.assertTrue(result["executed"])
        self.assertEqual(whatsapp.sent_messages(), [("send_message", "منى", "أنا جاي")])


class ConfirmTierFallbackTests(unittest.TestCase):
    """The token flow is still there for the day the boundary says confirm again.

    The router asks the boundary rather than assuming the tier, so these tests put
    ``whatsapp.send_message`` back to confirm for the length of one test and check
    that the one confirmation, its expiry and its single use all still work.
    """

    def patched(self, **kwargs):
        def fake_decide(action, *, confirmed=False):
            if action == "whatsapp.send_message":
                return PermissionDecision(
                    allowed=bool(confirmed),
                    reason="ask once, show the exact text",
                    tier=ActionTier.CONFIRM,
                )
            return real_decide(action, confirmed=confirmed)

        return mock.patch("jarvis.desktop.router.decide", side_effect=fake_decide, **kwargs)

    def test_an_armed_message_sends_exactly_the_approved_text_once(self):
        whatsapp = FakeWhatsApp()
        router = build_router(whatsapp)
        with self.patched():
            armed = router.handle("ابعت لأحمد: أنا جاي")
            self.assertEqual(armed["status"], "awaiting_confirmation")
            self.assertEqual(whatsapp.sent_messages(), [])
            self.assertIn("أنا جاي", armed["reply"])

            result = router.handle("أيوه")

        self.assertTrue(result["executed"])
        self.assertEqual(whatsapp.sent_messages(), [("send_message", "أحمد", "أنا جاي")])

    def test_the_token_is_single_use(self):
        whatsapp = FakeWhatsApp()
        router = build_router(whatsapp)
        with self.patched():
            router.handle("ابعت لأحمد: أنا جاي")
            router.handle("أيوه")
            second = router.handle("أيوه")

        self.assertFalse(second["executed"])
        self.assertEqual(len(whatsapp.sent_messages()), 1)

    def test_a_cancel_sends_nothing(self):
        whatsapp = FakeWhatsApp()
        router = build_router(whatsapp)
        with self.patched():
            router.handle("ابعت لأحمد: أنا جاي")
            result = router.handle("لأ")
            after = router.handle("أيوه")

        self.assertEqual(result["status"], "cancelled")
        self.assertFalse(after["executed"])
        self.assertEqual(whatsapp.sent_messages(), [])

    def test_an_expired_token_sends_nothing(self):
        whatsapp = FakeWhatsApp()
        router = build_router(whatsapp)
        with self.patched():
            router.PREVIEW_TTL_SECONDS = 0
            router.handle("ابعت لأحمد: أنا جاي")
            result = router.handle("أيوه")

        self.assertFalse(result["executed"])
        self.assertEqual(result["status"], "expired")
        self.assertEqual(whatsapp.sent_messages(), [])

    def test_a_wrong_token_sends_nothing(self):
        whatsapp = FakeWhatsApp()
        router = build_router(whatsapp)
        with self.patched():
            router.handle("ابعت لأحمد: أنا جاي")
            result = router.confirm_send("x" * 24)

        self.assertFalse(result["executed"])
        self.assertEqual(whatsapp.sent_messages(), [])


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
