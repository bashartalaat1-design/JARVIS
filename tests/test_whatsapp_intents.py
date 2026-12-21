import unittest

from jarvis.desktop import intents
from jarvis.desktop.intents import parse_intent


class ArabicIntentTests(unittest.TestCase):
    def test_open_whatsapp(self):
        for text in ("افتح واتساب", "شغل واتس اب", "افتح الواتس", "إفتح واتساب"):
            with self.subTest(text=text):
                self.assertEqual(parse_intent(text).kind, intents.WHATSAPP_OPEN)

    def test_open_chat(self):
        cases = {
            "افتح شات أحمد": "أحمد",
            "افتح محادثة مع منى": "منى",
            "روح لشات سارة": "سارة",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                intent = parse_intent(text)
                self.assertEqual(intent.kind, intents.WHATSAPP_OPEN_CHAT)
                self.assertEqual(intent.chat, expected)

    def test_send_with_colon_keeps_original_spelling(self):
        intent = parse_intent("ابعت لأحمد: أنا جاي الساعة ٧")
        self.assertEqual(intent.kind, intents.WHATSAPP_SEND_MESSAGE)
        self.assertEqual(intent.chat, "أحمد")
        self.assertEqual(intent.message, "أنا جاي الساعة ٧")
        self.assertTrue(intent.confident)

    def test_send_with_ann_separator(self):
        intent = parse_intent("ابعت لمنى ان أنا هتأخر")
        self.assertEqual(intent.kind, intents.WHATSAPP_SEND_MESSAGE)
        self.assertEqual(intent.chat, "منى")
        self.assertEqual(intent.message, "أنا هتأخر")

    def test_send_without_separator_is_flagged_low_confidence(self):
        intent = parse_intent("ابعت لأحمد أنا جاي")
        self.assertEqual(intent.kind, intents.WHATSAPP_SEND_MESSAGE)
        self.assertFalse(intent.confident)

    def test_notifications_question(self):
        for text in ("مين بعتلي؟", "مين كلمني", "في حد بعتلي رسالة", "قولي مين بعتلي"):
            with self.subTest(text=text):
                self.assertEqual(parse_intent(text).kind, intents.NOTIFICATIONS_RECENT)

    def test_read_messages(self):
        for text in ("اقرا آخر الرسايل", "هات اخر رسايل", "وريني آخر رسائل الشات"):
            with self.subTest(text=text):
                self.assertEqual(parse_intent(text).kind, intents.WHATSAPP_READ_MESSAGES)

    def test_confirm_and_cancel_words(self):
        for text in ("أيوه", "ايوه", "تمام", "ماشي", "ابعت", "يلا"):
            with self.subTest(text=text):
                self.assertEqual(parse_intent(text).kind, intents.CONFIRM)
        for text in ("لأ", "لا", "بلاش", "الغاء", "استنى"):
            with self.subTest(text=text):
                self.assertEqual(parse_intent(text).kind, intents.CANCEL)

    def test_diacritics_and_tatweel_are_ignored(self):
        self.assertEqual(parse_intent("إفْتَحْ وَاتْسَاب").kind, intents.WHATSAPP_OPEN)
        self.assertEqual(parse_intent("واتــــساب افتح").kind, intents.NONE)

    def test_capabilities_question(self):
        self.assertEqual(parse_intent("تقدر تعمل ايه؟").kind, intents.CAPABILITIES)

    def test_pronoun_is_not_treated_as_a_chat_name(self):
        for text in ("اكتب لي كود بايثون", "ابعت لي الملف"):
            with self.subTest(text=text):
                self.assertEqual(parse_intent(text).kind, intents.NONE)

    def test_plain_chat_is_not_an_action(self):
        for text in ("إيه أخبار المذاكرة", "hello there", "اشرحلي الفيزياء"):
            with self.subTest(text=text):
                self.assertEqual(parse_intent(text).kind, intents.NONE)


class EnglishIntentTests(unittest.TestCase):
    def test_open_whatsapp(self):
        self.assertEqual(parse_intent("open whatsapp").kind, intents.WHATSAPP_OPEN)
        self.assertEqual(parse_intent("Open WhatsApp Desktop").kind, intents.WHATSAPP_OPEN)

    def test_send_to(self):
        intent = parse_intent("send to Ali: I'll be late")
        self.assertEqual(intent.kind, intents.WHATSAPP_SEND_MESSAGE)
        self.assertEqual(intent.chat, "Ali")
        self.assertEqual(intent.message, "I'll be late")

    def test_who_messaged_me(self):
        self.assertEqual(parse_intent("who messaged me?").kind, intents.NOTIFICATIONS_RECENT)
        self.assertEqual(parse_intent("any new messages").kind, intents.NOTIFICATIONS_RECENT)

    def test_read_last_messages(self):
        self.assertEqual(parse_intent("read the last messages").kind, intents.WHATSAPP_READ_MESSAGES)


class NormalizationTests(unittest.TestCase):
    def test_folding_is_one_way_and_keeps_length(self):
        normalized = intents.Normalized("أحمد")
        self.assertEqual(normalized.text, "احمد")

    def test_slice_maps_back_to_original(self):
        normalized = intents.Normalized("ابعت لأحمد: أهلاً")
        start = normalized.text.index("احمد")
        end = start + len("احمد")
        self.assertEqual(normalized.original_slice(start, end), "أحمد")


if __name__ == "__main__":
    unittest.main()
