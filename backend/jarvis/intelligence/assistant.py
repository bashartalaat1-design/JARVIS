"""The chat brain: one short reply, and the tools that answer it needs.

The model never executes anything. It answers in two or three sentences and, when
the request maps to a real tool, names that tool so the backend can run it through
the same preview/confirm path the panels use. A request that needs more than one
action ("افتح وورد واكتب ...") comes back as a short ``steps`` plan instead, which
``jarvis.intelligence.steps`` runs in order under the same boundary. The single
``tool`` fields stay exactly as they were for a one-action request, so nothing
that read this turn before has to change.

The tool list covers every feature that is wired to the backend: the app launcher,
the terminal allowlist, web research, approved-folder files, screen inspection, the
WhatsApp desktop controller, Windows notifications, and the keyboard and mouse
(``jarvis.screen.input``), which is what lets JARVIS actually operate the PC. The
prompt itself lives in ``jarvis.intelligence.prompts`` so the cloud providers, the
desktop router and this module all send the same text.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from jarvis.intelligence.ollama_provider import (
    OllamaProvider,
    OllamaUnavailable,
    bounded_history,
)
from jarvis.intelligence.prompts import build_system_prompt
from jarvis.intelligence.steps import MAX_STEPS

ToolName = Literal[
    "none",
    "open_app",
    "list_apps",
    "terminal_action",
    "web_search",
    "web_research",
    "file_search",
    "file_read",
    "screen_capture",
    "screen_analyze",
    "screen_elements",
    "notifications_recent",
    "whatsapp_open",
    "whatsapp_open_chat",
    "whatsapp_read_messages",
    "whatsapp_send_message",
    # Real keyboard and mouse control: these run immediately, no confirmation.
    "type_text",
    "press_keys",
    "click_at",
    "scroll",
    "drag",
    "cursor_position",
    # Reading the window in front and clicking a control by the name on it.
    "screen_find",
    "screen_click",
    # The clipboard, plain text only.
    "clipboard_read",
    "clipboard_write",
    # A name search over the folders he approved.
    "file_find",
    # Saved routines: one command, run at a time he chose.
    "routine_add",
    "routine_list",
    "routine_delete",
    # One-shot reminders: a note to himself with a time on it, said once.
    "remind_in",
    "remind_at",
    "remind_list",
    "remind_cancel",
    # Opening a page, and reading one as text.
    "web_open",
    "web_page_read",
    # Saving one of his standing instructions, in his own words.
    "remember_preference",
    # The three files he asks for. Each one is a real file on disk, built from his
    # instruction, so a request for a deck never comes back as "I cannot do Word".
    "create_presentation",
    "create_document",
    "create_spreadsheet",
    # The machine: readings, the sound and light and radios, power, a process.
    "system_status",
    "system_set",
    "system_power",
    "system_kill",
    "email_inbox",
    "email_search",
    "email_read",
    "email_status",
    "email_send",
    "email_reply",
    "browser_session",
    "history_search",
    "create_3d_scene",
    "ui_control",
    # The television on his own network: the same nine things the remote does,
    # plus the one that pairs it (and that only the TV's own prompt can approve).
    "tv_status",
    "tv_power",
    "tv_volume",
    "tv_channel",
    "tv_app",
    "tv_input",
    "tv_key",
    "tv_browse",
    "tv_pair",
    "tv_check",
    # The phone over ADB, on a cable or a wireless pairing he made himself.
    "android_status",
    "android_pair",
    "android_connect",
    "android_connect",
    "android_app",
    "android_input",
    "android_screenshot",
    "android_read",
    "android_app_manage",
    "android_settings",
    "android_browser",
    "android_dial",
    "android_whatsapp",
    "android_files",
    "android_record",
    "android_clipboard",
    "android_stay_awake",
    "android_doze_whitelist",
    "android_screen_timeout",
    "android_search",
    "android_open_url",
]

TOOLS_NEEDING_ARGUMENT = {
    "open_app",
    "terminal_action",
    "web_search",
    "web_research",
    "file_search",
    "file_read",
    "press_keys",
    "click_at",
    "scroll",
    "drag",
    # The control name, the file fragment, the routine schedule or id, the URL.
    "screen_find",
    "screen_click",
    "file_find",
    "routine_add",
    "routine_delete",
    # The delay or the clock time is the argument; the reminder's words are the text.
    "remind_in",
    "remind_at",
    "remind_cancel",
    "web_open",
    "web_page_read",
    # Every system tool takes a name from a fixed list, so none of them is a call
    # with nothing in it.
    "system_status",
    "system_set",
    "system_power",
    "system_kill",
    # The TV and the phone: the thing to open, the channel, the key, the gesture,
    # the pairing code - all of it is a name, so a call with nothing in it is not
    # one of these.
    "tv_power",
    "tv_volume",
    "tv_channel",
    "tv_app",
    "tv_input",
    "tv_key",
    "tv_browse",
    "android_app",
    "android_input",
    "android_read",
    "android_app_manage",
    "android_settings",
    "android_browser",
    "android_dial",
    "android_whatsapp",
    "android_files",
    "android_record",
    "android_clipboard",
    "android_screen_timeout",
    "android_search",
    "android_open_url",
}
TOOLS_NEEDING_CHAT = {"whatsapp_open_chat", "whatsapp_send_message"}
# A URL can be longer than the 120 character "tool_argument", so for these two the
# address may arrive in "text" instead and still count as a target.
TOOLS_ARGUMENT_OR_TEXT = {"web_open", "web_page_read"}
# The text to type (or to copy, or the command a routine saves) goes in "text"
# (up to 2000 characters), not in the 120 character "tool_argument"; either one
# counts as a target.
TOOLS_NEEDING_TEXT = {"type_text", "clipboard_write", "routine_add", "remind_in", "remind_at",
                     "remember_preference",
                     # The instruction a document is built from is longer than the
                     # 120 character tool_argument, so it arrives in "text".
                     "create_presentation", "create_document", "create_spreadsheet"}

SYSTEM_PROMPT = build_system_prompt()


class PlanStep(BaseModel):
    """One step of a plan: the same fields a single tool request carries."""

    tool: ToolName = "none"
    tool_argument: str = Field(default="", max_length=120)
    chat: str = Field(default="", max_length=120)
    text: str = Field(default="", max_length=2000)


class AssistantTurn(BaseModel):
    reply: str = Field(min_length=1, max_length=800)
    tool: ToolName = "none"
    tool_argument: str = Field(default="", max_length=120)
    chat: str = Field(default="", max_length=120)
    text: str = Field(default="", max_length=2000)
    # A short plan for a request that needs more than one action. Empty for the
    # ordinary one-tool turn, which keeps working exactly as it did.
    steps: list[PlanStep] = Field(default_factory=list)


def clean_steps(steps: list[PlanStep]) -> list[dict[str, Any]]:
    """The steps that can actually run, in order, capped at ``MAX_STEPS``.

    A step with no tool, or a tool with nothing to act on, is dropped rather than
    failing the whole turn: the model fumbling one step should not cost him the
    ones that were fine. An empty result means the turn is a single-tool turn.
    """
    kept: list[dict[str, Any]] = []
    for step in steps:
        tool = str(step.tool or "none")
        argument = str(step.tool_argument or "").strip()
        chat = str(step.chat or "").strip()
        text = str(step.text or "").strip()
        if tool == "none":
            continue
        if tool in TOOLS_NEEDING_ARGUMENT and not argument and not (tool in TOOLS_ARGUMENT_OR_TEXT and text):
            continue
        if tool in TOOLS_NEEDING_TEXT and not (text or argument):
            continue
        if tool in TOOLS_NEEDING_CHAT and not chat:
            continue
        if tool == "whatsapp_send_message" and not text:
            continue
        kept.append(
            {
                "tool": tool,
                "tool_argument": argument[:120],
                "chat": chat[:120],
                "text": text[:2000],
            }
        )
        if len(kept) >= MAX_STEPS:
            break
    return kept


class AssistantBrain:
    def __init__(self, provider: OllamaProvider, preferences: Any = None):
        self.provider = provider
        # His saved standing instructions. Built into the prompt on every turn, so
        # one he saved a minute ago is in the next one; None keeps the prompt
        # exactly as it was before this feature existed.
        self.preferences = preferences

    @classmethod
    def system_prompt(cls, preferences: Any = None) -> str:
        """The prompt for this turn, with his saved preferences in it."""
        lines = preferences.prompt_lines() if preferences is not None else None
        return build_system_prompt(lines)

    def respond(
        self,
        message: str,
        history: list[dict[str, str]] | None = None,
        *,
        heavy: bool = False,
    ) -> dict[str, Any]:
        """One structured turn. ``heavy`` means a small local model must not do it.

        The chat route decides from the message (a file to build, research to read)
        before the model is asked, because the decision has to hold when the cloud
        provider fails halfway through.
        """
        messages: list[dict[str, str]] = [{"role": "system", "content": self.system_prompt(self.preferences)}]
        # Only the newest turns that fit the history budget: the prompt and the
        # tool schema are fixed, and a long conversation used to push the request
        # past what the provider allows in a minute.
        messages.extend(bounded_history(history))
        messages.append({"role": "user", "content": message[:4000]})

        try:
            raw = self.provider.structured_chat(
                messages=messages,
                schema=AssistantTurn.model_json_schema(),
                # A plan of up to four steps needs a little more room than one
                # tool request; a plain answer still stops at two or three lines.
                # 6,144 rather than 4,096: the prompt plus up to 15 saved preferences and a
                # short history has to fit, and a context that overflows drops the tool
                # list first, which is the one part the model cannot do without.
                options={"num_ctx": 6144, "num_predict": 420, "temperature": 0.3},
                heavy=heavy,
            )
            turn = AssistantTurn.model_validate(raw)
        except (OllamaUnavailable, ValidationError, ValueError, TypeError) as exc:
            raise ValueError(f"Could not produce a valid reply: {exc}") from exc

        data = turn.model_dump()
        data["steps"] = clean_steps(turn.steps)
        argument = str(data.get("tool_argument") or "").strip()
        chat = str(data.get("chat") or "").strip()
        text = str(data.get("text") or "").strip()

        if data["tool"] == "none":
            argument, chat, text = "", "", ""
        elif (
            data["tool"] in TOOLS_NEEDING_ARGUMENT
            and not argument
            and not (data["tool"] in TOOLS_ARGUMENT_OR_TEXT and text)
        ):
            # No target means there is nothing to run; fall back to a plain answer.
            data["tool"] = "none"
            chat, text = "", ""
        elif data["tool"] in TOOLS_NEEDING_TEXT and not (text or argument):
            # Nothing to type is nothing to run; fall back to a plain answer.
            data["tool"] = "none"
            chat, text = "", ""
        elif data["tool"] in TOOLS_NEEDING_CHAT and not chat:
            data["tool"] = "none"
            argument, chat, text = "", "", ""
        elif data["tool"] == "whatsapp_send_message" and not text:
            # Sending needs the exact words; without them there is nothing to confirm.
            data["tool"] = "none"
            argument, chat, text = "", "", ""

        data["tool_argument"] = argument[:120]
        data["chat"] = chat[:120]
        data["text"] = text[:2000]
        return data


def is_arabic(text: str) -> bool:
    return any("\u0600" <= character <= "\u06ff" for character in str(text or ""))


YES_WORDS = {
    "ايوه",
    "ايوة",
    "ايوا",
    "ايوه يا جارفيس",
    "نعم",
    "تمام",
    "ماشي",
    "يلا",
    "اكد",
    "افتحه",
    "افتحها",
    "اه",
    "اها",
    "yes",
    "yeah",
    "yep",
    "yup",
    "ok",
    "okay",
    "sure",
    "confirm",
    "go ahead",
    "do it",
    "open it",
}

NO_WORDS = {
    "لا",
    "لأ",
    "لاء",
    "مش دلوقتي",
    "بلاش",
    "الغاء",
    "الغي",
    "no",
    "nope",
    "cancel",
    "stop",
    "never mind",
    "nevermind",
    "dont",
    "don t",
}


APP_INTENT_WORDS = {"افتح", "افتحلي", "افتحلى", "شغل", "شغلي", "فتح", "open", "launch", "start"}


def app_name_from_request(message: str) -> str | None:
    """The app name in a plain "open X" request, without asking the model.

    Only a leading intent word followed by a name counts, so ordinary sentences are
    left to the model. Returns None when the message is not shaped like a request.
    """
    from jarvis.apps.catalog import normalize

    tokens = normalize(message).split()
    if len(tokens) < 2 or tokens[0] not in APP_INTENT_WORDS:
        return None
    name = " ".join(tokens[1:]).strip()
    if not name or len(name) > 60:
        return None
    return name


def _answer_key(text: str) -> str:
    from jarvis.apps.catalog import normalize

    return normalize(text)


def is_confirmation(text: str) -> bool:
    """True when the message is a bare yes (Arabic or English), not a new request."""
    key = _answer_key(text)
    if not key or len(key.split()) > 3:
        return False
    return key in YES_WORDS or key.startswith("ايوه") or key.startswith("تمام")


def is_cancellation(text: str) -> bool:
    """True when the message is a bare no (Arabic or English)."""
    key = _answer_key(text)
    if not key or len(key.split()) > 3:
        return False
    return key in NO_WORDS


def describe_action(action: dict[str, Any], message: str) -> str:
    """The sentence JARVIS says after a tool request. Written by code, not the model."""
    arabic = is_arabic(message)
    status = action.get("status")
    app = (action.get("app") or {}).get("name") or action.get("query") or ""

    if status == "confirmation_required":
        if arabic:
            return f"محتاج تأكيدك قبل ما أفتح {app}."
        return f"I need your confirmation before I open {app}."

    if status == "ambiguous":
        names = [candidate.get("name", "") for candidate in action.get("candidates", [])[:4]]
        joined = "، ".join(name for name in names if name) if arabic else ", ".join(name for name in names if name)
        if arabic:
            return f"في أكتر من برنامج بالاسم ده: {joined}. أنهي واحد؟"
        return f"More than one app matches: {joined}. Which one?"

    if status == "not_found":
        if arabic:
            return f"مش لاقي برنامج اسمه «{app}» في Start Menu."
        return f"I could not find an app called \"{app}\" in the Start Menu."

    if status == "completed" and action.get("tool") == "list_apps":
        count = int(action.get("count") or 0)
        if arabic:
            return f"عندي {count} برنامج أقدر أفتحهم."
        return f"I can open {count} apps."

    if status == "launched":
        if arabic:
            return f"بفتح {app} دلوقتي."
        return f"Opening {app} now."

    if status == "cancelled":
        if arabic:
            return "تمام، مش هفتحه."
        return "Okay, not opening it."

    if status == "expired":
        if arabic:
            return "التأكيد ده انتهى. قولي تاني عايز تفتح إيه."
        return "That confirmation expired. Tell me again which app you want."

    if status == "failed":
        if arabic:
            return f"حاولت أفتح {app} بس ويندوز ما فتحهاش."
        return f"I tried to open {app}, but Windows did not open it."

    if arabic:
        return "الأداة دي موجودة في البانل تحت، ولسه مش موصولة بالشات."
    return "That tool lives in the panel below; it is not wired to chat yet."
