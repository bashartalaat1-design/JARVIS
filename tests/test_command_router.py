"""The rule table in front of the model: what it answers, and what it refuses.

Two halves, and the second half matters more.

The positive cases are the commands he actually types, in the spelling he types
them: Egyptian Arabic with and without the article, the pronoun stuck to the verb
("افتحلي"), and the English he mixes in. Each one must come back as one tool with
the right argument, or as the one two-step plan the router is allowed to build.

The negative cases are the reason this module is not a bag of keywords. A
question that happens to start with اكتب, a search that starts with افتح, a
message to a person, a request that needs the model to think - every one of them
must come back None so the model answers it exactly as it did before. A router
that claims a sentence is worse than no router: it turns a question into a
typing request and a topic into an app name.

The last test is the contract with the rest of the app: a routed turn has the
same fields, the same JSON shape and the same type as the turn the model
produces, so main.py can run both through the same dispatcher, tiers, previews
and audit rows.
"""

import unittest

from jarvis.intelligence.assistant import AssistantBrain, AssistantTurn, ToolName
from jarvis.intelligence.router import CommandRouter, route
from typing import get_args

try:
    from fakes import FakeLLM
except ImportError:  # running as tests.<module>
    from tests.fakes import FakeLLM


# (what he says, the tool, the argument, the text, the pattern it matched)
POSITIVE = [
    # -- open an app ------------------------------------------------------
    ("افتح يوتيوب", "open_app", "يوتيوب", "", "open_app"),
    ("افتحلي كروم", "open_app", "كروم", "", "open_app"),
    ("افتح لي نوت باد", "open_app", "نوت باد", "", "open_app"),
    ("ممكن تفتحلي سبوتيفاي", "open_app", "سبوتيفاي", "", "open_app"),
    ("شغل واتساب", "open_app", "واتساب", "", "open_app"),
    ("شغلي تليجرام", "open_app", "تليجرام", "", "open_app"),
    ("افتح جوجل كروم", "open_app", "جوجل كروم", "", "open_app"),
    ("open spotify", "open_app", "spotify", "", "open_app"),
    ("open visual studio code", "open_app", "visual studio code", "", "open_app"),
    ("ممكن تفتحلي يوتيوب؟", "open_app", "يوتيوب", "", "open_app"),
    # -- open a page ------------------------------------------------------
    ("افتح يوتيوب.كوم", "web_open", "يوتيوب.كوم", "", "open_url"),
    ("افتح صفحة youtube.com", "web_open", "youtube.com", "", "open_page"),
    ("افتح لينك https://example.com/x", "web_open", "https://example.com/x", "", "open_page"),
    # -- search and research ----------------------------------------------
    ("افتح موضوع عن الطاقة الشمسية", "web_research", "الطاقة الشمسية", "", "topic_search"),
    ("اعمل بحث عن القهوة", "web_research", "القهوة", "", "topic_search"),
    ("ابحث عن سعر الدولار", "web_research", "سعر الدولار", "", "web_research"),
    ("ابحثلي عن مواعيد القطر", "web_research", "مواعيد القطر", "", "web_research"),
    ("دور على اسعار الذهب", "web_research", "اسعار الذهب", "", "web_research"),
    # -- a file by name ---------------------------------------------------
    ("دور على ملف فاتورة", "file_find", "فاتورة", "", "file_find"),
    ("فين ملف التقرير", "file_find", "التقرير", "", "file_find"),
    ("دور على ملفات الفواتير", "file_find", "الفواتير", "", "file_find"),
    # -- typing -----------------------------------------------------------
    ("اكتب مرحبا بالعالم", "type_text", "", "مرحبا بالعالم", "type_text"),
    ("اكتبلي انا جاي دلوقتي", "type_text", "", "انا جاي دلوقتي", "type_text"),
    ("اكتب hello world", "type_text", "", "hello world", "type_text"),
    ("type the report", "type_text", "", "the report", "type_text"),
    # -- clicking a control by its name -----------------------------------
    ("دوس على حفظ", "screen_click", "حفظ", "", "click_screen_click"),
    ("اضغط على ارسال", "screen_click", "ارسال", "", "click_screen_click"),
    ("دوس على Save", "screen_click", "Save", "", "click_screen_click"),
    ("دوس دبل كليك على الملف", "screen_click", "الملف", "double", "click_screen_click"),
    ("اضغط على حفظ بيمين", "screen_click", "حفظ", "right", "click_screen_click"),
    # -- a point, a hotkey, a scroll, a drag ------------------------------
    ("دوس على 640,360", "click_at", "640,360", "", "click_click_at"),
    ("اضغط ctrl+s", "press_keys", "ctrl+s", "", "click_press_keys"),
    ("اضغط ctrl shift esc", "press_keys", "ctrl+shift+esc", "", "click_press_keys"),
    ("دوس على enter", "press_keys", "enter", "", "click_press_keys"),
    ("انزل 3", "scroll", "-3", "", "scroll"),
    ("طلع 2", "scroll", "2", "", "scroll"),
    ("انزل", "scroll", "-3", "", "scroll"),
    ("scroll down 5", "scroll", "-5", "", "scroll"),
    ("اسحب من 100,200 الى 300,400", "drag", "100,200,300,400", "", "drag"),
    # -- the clipboard ----------------------------------------------------
    ("اقرا اللي نسخته", "clipboard_read", "", "", "clipboard_read"),
    ("اللي نسخته ايه", "clipboard_read", "", "", "clipboard_read"),
    ("اقرا الكليبورد", "clipboard_read", "", "", "clipboard_read"),
    ("اقرا اللي في الكليبورد", "clipboard_read", "", "", "clipboard_read"),
    ("حط في الكليبورد نص تجريبي", "clipboard_write", "", "نص تجريبي", "clipboard_write"),
    ("انسخ نص تجريبي في الكليبورد", "clipboard_write", "", "نص تجريبي", "clipboard_write"),
    # -- a reminder: once for a delay or a clock time, repeating for "كل" ---
    ("فكرني بعد 10 دقايق اشرب مياه", "remind_in", "10 دقايق", "اشرب مياه", "reminder_in"),
    ("فكرني بعد نص ساعة اتصل ببابا", "remind_in", "نص ساعة", "اتصل ببابا", "reminder_in"),
    ("فكرني بعد ساعتين ذاكر", "remind_in", "ساعتين", "ذاكر", "reminder_in"),
    ("فكرني الساعة 8 الصبح افتح واتساب", "remind_at", "08:00", "افتح واتساب", "reminder_at"),
    ("فكرني الساعة 9 مساء افتح يوتيوب", "remind_at", "21:00", "افتح يوتيوب", "reminder_at"),
    ("فكرني كل 30 دقيقة افتح واتساب", "routine_add", "every 30 minutes", "افتح واتساب", "routine_reminder"),
    ("فكرني كل ساعة افتح واتساب", "routine_add", "every 60 minutes", "افتح واتساب", "routine_reminder"),
    # -- what is in front of him ------------------------------------------
    ("مين فاتح", "screen_elements", "", "", "screen_elements"),
    ("ايه اللي قدامي", "screen_elements", "", "", "screen_elements"),
    ("اقرا النافذة", "screen_elements", "", "", "screen_elements"),
]

# Two actions in one breath: the only plan the router builds.
TWO_STEPS = [
    ("افتح وورد واكتب التقرير", "وورد", "التقرير"),
    ("افتح نوت باد واكتب hello", "نوت باد", "hello"),
    ("open chrome and type hello", "chrome", "hello"),
    ("شغل يوتيوب واكتب اغنية", "يوتيوب", "اغنية"),
]

# Nothing here is a command, and claiming one would be worse than asking the model.
NEGATIVE = [
    # a question that happens to start with a command word
    "لو سمحت اكتب ايه الفرق بين الحرارة والضغط",
    "اكتب ايه الفرق بين الحرارة والضغط",
    "اكتب ايه رايك في القهوة",
    # a search or a topic, not an app
    "ازاي افتح ملف PDF",
    "افتح شات سارة",
    "مين فاتح واتساب",
    "افتح الملف",
    "افتح الصفحة",
    "افتح صفحة الطاقة الشمسية",
    "افتح يوتيوب واكتب ايه الاخبار",
    # "اكتب التقرير" could be either; the model decides
    "اكتب التقرير",
    # a message to someone, not typing
    "اكتب لأحمد: انا جاي",
    "اكتب رسالة لأحمد",
    "اكتب ايميل للمدرس",
    # a reminder with nothing to remind him about
    "فكرني بعد ساعة",
    # a close: the backend has no tool that closes an app, so this is the model's
    "اقفل واتساب",
    "وقف كروم",
    # a verb with nothing after it
    "ابحث",
    "افتح",
    "اكتب",
    "حط في الكليبورد",
    # a sentence about several things, not the name of one control
    "دوس على حفظ وبعدين اقفل",
    "دوس على الرابط اللي في الرسالة",
    # ordinary conversation
    "إيه أخبار المذاكرة",
    "عامل ايه النهاردة",
    "ممكن تقولي ايه اخبار المذاكرة",
    "اسحب الملف",
    "طلع الملف من الفولدر",
    "دوس على ايه",
    "",
    "   ",
]


class PositiveTests(unittest.TestCase):
    def test_every_command_is_placed_with_its_arguments(self):
        for message, tool, argument, text, pattern in POSITIVE:
            with self.subTest(message=message):
                routed = route(message)
                self.assertIsNotNone(routed, f"{message!r} should be a command")
                self.assertEqual(routed.tool, tool)
                self.assertEqual(routed.tool_argument, argument)
                self.assertEqual(routed.text, text)
                self.assertEqual(routed.pattern, pattern)
                self.assertEqual(routed.steps, ())

    def test_he_gets_at_least_forty_phrasings(self):
        self.assertGreaterEqual(len(POSITIVE), 40)

    def test_two_actions_become_one_two_step_plan(self):
        for message, app, words in TWO_STEPS:
            with self.subTest(message=message):
                routed = route(message)
                self.assertIsNotNone(routed)
                self.assertEqual(routed.tools, ["open_app", "type_text"])
                turn = routed.turn()
                self.assertEqual(turn["tool"], "none")
                self.assertEqual(turn["steps"][0]["tool_argument"], app)
                self.assertEqual(turn["steps"][1]["text"], words)

    def test_a_plan_never_has_more_than_two_steps(self):
        for message, _, _ in TWO_STEPS:
            self.assertLessEqual(len(route(message).steps), 2)


# A file he asked for is placed by the code, not by the model: the model answered
# "اعمل باور بوينت" with "I cannot make Word", because nothing in the tree could
# make a file. These are the phrasings that now reach the tool that builds it.
DOCUMENT_COMMANDS = [
    ("اعمل باور بوينت عن الطاقة المتجددة", "create_presentation"),
    ("اعمل لي بريزنتيشن عن الطاقة", "create_presentation"),
    ("اكتبلي بريزنتيشن عن الطاقة", "create_presentation"),
    ("اعمل عرض تقديمي عن مشروع التخرج", "create_presentation"),
    ("اعمل وورد عن التقرير الشهري", "create_document"),
    ("اكتب تقرير عن الماء", "create_document"),
    ("اعمل مستند فيه ملاحظات الاجتماع", "create_document"),
    ("اعمل اكسل عن مصاريف الشهر", "create_spreadsheet"),
    ("اعمل لي شيت للمصاريف", "create_spreadsheet"),
]


class DocumentRouteTests(unittest.TestCase):
    """The file type is read in code, so "باور بوينت" and "وورد" cannot be confused."""

    def test_each_document_request_reaches_the_tool_that_builds_it(self):
        for message, tool in DOCUMENT_COMMANDS:
            with self.subTest(message=message):
                command = route(message)
                self.assertIsNotNone(command, f"{message!r} must be placed in code")
                self.assertEqual(command.tool, tool)
                self.assertEqual(command.text, " ".join(message.split()))

    def test_a_question_about_a_file_type_is_still_the_model(self):
        for message in ("ايه هو الباور بوينت؟", "ازاي اعمل باور بوينت", "ايه الفرق بين وورد واكسل"):
            with self.subTest(message=message):
                self.assertIsNone(route(message))

    def test_opening_word_and_typing_is_still_the_two_step_plan(self):
        command = route("افتح وورد واكتب التقرير")

        self.assertIsNotNone(command)
        self.assertEqual([step["tool"] for step in command.turn()["steps"]], ["open_app", "type_text"])

    def test_the_routed_document_turn_validates_as_the_model_schema(self):
        for message, _ in DOCUMENT_COMMANDS:
            with self.subTest(message=message):
                AssistantTurn.model_validate(route(message).turn())


class NegativeTests(unittest.TestCase):
    def test_nothing_here_is_claimed(self):
        for message in NEGATIVE:
            with self.subTest(message=message):
                self.assertIsNone(route(message), f"{message!r} must be left to the model")

    def test_a_long_message_is_a_conversation(self):
        self.assertIsNone(route("اكتب " + "كلمة " * 200))

    def test_the_router_answers_the_same_thing_twice(self):
        self.assertEqual(route("افتح يوتيوب"), route("افتح يوتيوب"))


class ShapeTests(unittest.TestCase):
    """The routed turn and the model's turn are the same thing to the caller."""

    def model_turn(self, message: str, turn: dict) -> dict:
        brain = AssistantBrain(FakeLLM(turn))
        return brain.respond(message)

    def test_a_routed_turn_validates_as_the_model_schema(self):
        for message, *_ in POSITIVE:
            with self.subTest(message=message):
                AssistantTurn.model_validate(route(message).turn())

    def test_a_routed_plan_validates_as_the_model_schema(self):
        for message, _, _ in TWO_STEPS:
            with self.subTest(message=message):
                AssistantTurn.model_validate(route(message).turn())

    def test_the_routed_turn_has_the_same_fields_as_the_model_turn(self):
        model = self.model_turn("دور على سعر الدولار", {
            "reply": "بدور.", "tool": "web_research", "tool_argument": "سعر الدولار",
            "chat": "", "text": "",
        })
        routed = route("ابحث عن سعر الدولار").turn()
        self.assertEqual(set(routed), set(model))
        for field in ("reply", "tool", "tool_argument", "chat", "text"):
            with self.subTest(field=field):
                self.assertIs(type(routed[field]), type(model[field]))
        self.assertIsInstance(routed["steps"], list)
        self.assertEqual(routed["steps"], [])

    def test_the_routed_plan_has_the_same_step_fields_as_the_model_plan(self):
        model = self.model_turn("افتح وورد واكتب التقرير", {
            "reply": "بفتح وبكتب.", "tool": "none", "tool_argument": "", "chat": "", "text": "",
            "steps": [
                {"tool": "open_app", "tool_argument": "ورد", "chat": "", "text": ""},
                {"tool": "type_text", "tool_argument": "", "chat": "", "text": "التقرير"},
            ],
        })
        routed = route("افتح وورد واكتب التقرير").turn()
        self.assertEqual(set(routed), set(model))
        self.assertEqual(len(routed["steps"]), len(model["steps"]))
        for ours, theirs in zip(routed["steps"], model["steps"]):
            self.assertEqual(set(ours), set(theirs))

    def test_every_routed_tool_is_a_tool_the_model_can_name(self):
        advertised = set(get_args(ToolName)) - {"none"}
        for message, tool, *_ in POSITIVE:
            with self.subTest(tool=tool):
                self.assertIn(tool, advertised)

    def test_every_routed_tool_has_a_permission_tier(self):
        from jarvis.intelligence.steps import permission_action
        from jarvis.security.permissions import ACTION_TIERS

        for message, tool, *_ in POSITIVE:
            with self.subTest(tool=tool):
                self.assertIn(permission_action(tool), ACTION_TIERS)

    def test_the_router_object_and_the_function_agree(self):
        self.assertEqual(CommandRouter().route("افتح يوتيوب"), route("افتح يوتيوب"))


if __name__ == "__main__":
    unittest.main()
