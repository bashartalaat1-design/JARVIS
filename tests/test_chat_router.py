import unittest

from jarvis.desktop.router import AssistantRouter
from jarvis.intelligence.ollama_provider import OllamaUnavailable
try:
    from fakes import FakeLLM, FakeNotifications, FakeWhatsApp
except ImportError:  # running as tests.<module>
    from tests.fakes import FakeLLM, FakeNotifications, FakeWhatsApp


def build(llm, whatsapp=None):
    return AssistantRouter(
        whatsapp=whatsapp or FakeWhatsApp(),
        notifications=FakeNotifications(),
        llm=llm,
        audit=None,
        memory=None,
    )


class ModelTurnTests(unittest.TestCase):
    def test_plain_question_uses_the_model_answer(self):
        llm = FakeLLM({"action": "answer", "reply": "المذاكرة محتاجة تقسيم وقت.", "chat": "", "text": ""})
        result = build(llm).handle("إيه أخبار المذاكرة")
        self.assertEqual(result["action"], "answer")
        self.assertIn("تقسيم", result["reply"])
        self.assertEqual(llm.calls, 1)

    def test_model_tool_request_opens_a_chat_without_asking(self):
        whatsapp = FakeWhatsApp()
        llm = FakeLLM({"action": "whatsapp_open_chat", "chat": "سارة", "text": "", "reply": "فتحت شات سارة."})
        result = build(llm, whatsapp).handle("ممكن تفتحلي محادثة سارة")
        self.assertEqual(result["action"], "whatsapp.open_chat")
        self.assertIn(("open_chat", "سارة"), whatsapp.calls)
        self.assertTrue(result["executed"])

    def test_model_tool_request_to_send_still_needs_confirmation(self):
        whatsapp = FakeWhatsApp()
        llm = FakeLLM(
            {"action": "whatsapp_send_message", "chat": "سارة", "text": "هتأخر نص ساعة", "reply": "هبعتلها."}
        )
        router = build(llm, whatsapp)
        result = router.handle("ممكن تقول لسارة إني هتأخر نص ساعة")
        self.assertEqual(result["status"], "awaiting_confirmation")
        self.assertEqual(whatsapp.sent_messages(), [])
        self.assertIn("هتأخر نص ساعة", result["reply"])

        confirmed = router.handle("تمام")
        self.assertTrue(confirmed["executed"])
        self.assertEqual(whatsapp.sent_messages(), [("send_message", "سارة", "هتأخر نص ساعة")])

    def test_model_refusal_is_passed_through(self):
        llm = FakeLLM({"action": "refuse", "reply": "الحذف مش من ضمن اللي بعمله.", "chat": "", "text": ""})
        result = build(llm).handle("امسح كل الرسايل")
        self.assertEqual(result["status"], "refused")
        self.assertFalse(result["executed"])

    def test_unregistered_tool_name_is_a_clarification_not_an_action(self):
        llm = FakeLLM({"action": "format_hard_drive", "reply": "", "chat": "", "text": ""})
        result = build(llm).handle("سؤال غريب")
        self.assertEqual(result["status"], "needs_clarification")

    def test_model_outage_is_not_hidden(self):
        llm = FakeLLM(error=OllamaUnavailable("no ollama"))
        with self.assertRaises(OllamaUnavailable):
            build(llm).handle("سؤال محتاج الموديل")

    def test_device_commands_work_without_any_model(self):
        whatsapp = FakeWhatsApp()
        router = AssistantRouter(
            whatsapp=whatsapp,
            notifications=FakeNotifications(),
            llm=None,
            audit=None,
            memory=None,
        )
        self.assertTrue(router.handle("افتح واتساب")["executed"])
        self.assertEqual(
            router.handle("سؤال للموديل")["status"],
            "model_unavailable",
        )

    def test_prompt_states_the_capabilities_and_the_tiers(self):
        llm = FakeLLM({"action": "answer", "reply": "تمام", "chat": "", "text": ""})
        build(llm).handle("سؤال")
        system_prompt = llm.last_messages[0]["content"]
        self.assertIn("whatsapp_send_message", system_prompt)
        self.assertIn("confirm", system_prompt)
        self.assertIn("never", system_prompt)
        self.assertNotIn("no model-callable", system_prompt)


if __name__ == "__main__":
    unittest.main()
