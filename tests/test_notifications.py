import tempfile
import unittest
from pathlib import Path

from jarvis.notifications.parse import is_whatsapp, parse_toast, summarize
from jarvis.notifications.store import NotificationStore


class ToastParsingTests(unittest.TestCase):
    def test_direct_message_keeps_sender_and_body(self):
        parsed = parse_toast(["أحمد", "أنا في الطريق"])
        self.assertEqual(parsed["sender"], "أحمد")
        self.assertEqual(parsed["body"], "أنا في الطريق")
        self.assertEqual(parsed["kind"], "direct")

    def test_group_message_keeps_the_group_as_sender(self):
        parsed = parse_toast(["شلة الكلية", "سارة: ميعادنا بكرة"])
        self.assertEqual(parsed["sender"], "شلة الكلية")
        self.assertIn("سارة", parsed["body"])

    def test_single_text_element_has_no_sender(self):
        parsed = parse_toast(["رسالة من غير عنوان"])
        self.assertEqual(parsed["sender"], "")
        self.assertEqual(parsed["body"], "رسالة من غير عنوان")

    def test_unread_counter_and_time_are_dropped(self):
        parsed = parse_toast(["3 new messages", "منى", "تمام"])
        self.assertEqual(parsed["sender"], "منى")
        self.assertEqual(parsed["body"], "تمام")

    def test_empty_toast(self):
        self.assertEqual(parse_toast([])["kind"], "empty")

    def test_whatsapp_detection(self):
        self.assertTrue(is_whatsapp("WhatsApp"))
        self.assertTrue(is_whatsapp("WhatsApp Beta", "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App"))
        self.assertFalse(is_whatsapp("Slack", "com.slack.Slack"))

    def test_summarize_removes_repeats_and_bounds(self):
        items = [
            {"sender": "أحمد", "body": "أهلاً"},
            {"sender": "أحمد", "body": "أهلاً"},
            {"sender": "منى", "body": "إزيك"},
        ]
        self.assertEqual(len(summarize(items)), 2)


class NotificationStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = NotificationStore(Path(self.temp.name) / "jarvis.sqlite3")

    def tearDown(self):
        self.temp.cleanup()

    def test_same_notification_is_stored_once(self):
        first = self.store.add(
            app="WhatsApp", notification_id="42", sender="أحمد", body="أهلاً", received_at="2026-12-21T10:00:00+00:00"
        )
        second = self.store.add(
            app="WhatsApp", notification_id="42", sender="أحمد", body="أهلاً", received_at="2026-12-21T10:00:00+00:00"
        )
        self.assertTrue(first)
        self.assertFalse(second)
        self.assertEqual(self.store.count(), 1)

    def test_recent_is_newest_first(self):
        self.store.add(app="WhatsApp", notification_id="1", sender="أحمد", body="قديمة", received_at="2026-12-21T09:00:00+00:00")
        self.store.add(app="WhatsApp", notification_id="2", sender="منى", body="حديثة", received_at="2026-12-21T11:00:00+00:00")
        rows = self.store.recent(5)
        self.assertEqual(rows[0]["body"], "حديثة")
        self.assertEqual(rows[1]["body"], "قديمة")

    def test_store_is_bounded(self):
        self.store.MAX_ROWS = 5
        for index in range(12):
            self.store.add(
                app="WhatsApp",
                notification_id=str(index),
                sender="أحمد",
                body=f"رسالة {index}",
                received_at=f"2026-12-21T10:{index:02d}:00+00:00",
            )
        self.assertLessEqual(self.store.count(), 5)
        bodies = [row["body"] for row in self.store.recent(10)]
        self.assertIn("رسالة 11", bodies)
        self.assertNotIn("رسالة 0", bodies)

    def test_long_body_is_truncated(self):
        self.store.add(
            app="WhatsApp", notification_id="9", sender="أحمد", body="ا" * 5000, received_at="2026-12-21T10:00:00+00:00"
        )
        self.assertLessEqual(len(self.store.recent(1)[0]["body"]), NotificationStore.MAX_BODY_CHARS)

    def test_missing_notification_id_is_ignored(self):
        self.assertFalse(
            self.store.add(app="WhatsApp", notification_id="", sender="أحمد", body="x", received_at="")
        )
        self.assertEqual(self.store.count(), 0)


if __name__ == "__main__":
    unittest.main()
