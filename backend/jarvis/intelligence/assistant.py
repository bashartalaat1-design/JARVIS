"""The chat brain: one short reply, optionally one structured tool request.

The model never executes anything. It answers in two or three sentences and, when
the request maps to a real tool, names that tool so the backend can run it through
the same preview/confirm path the panels use.

The tool list covers every feature that is wired to the backend: the app launcher,
the terminal allowlist, web research, approved-folder files, screen inspection, the
WhatsApp desktop controller and Windows notifications. The prompt itself lives in
``jarvis.intelligence.prompts`` so the cloud providers, the desktop router and this
module all send the same text.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from jarvis.intelligence.ollama_provider import OllamaProvider, OllamaUnavailable
from jarvis.intelligence.prompts import build_system_prompt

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
]

TOOLS_NEEDING_ARGUMENT = {"open_app", "terminal_action", "web_search", "web_research", "file_search", "file_read"}
TOOLS_NEEDING_CHAT = {"whatsapp_open_chat", "whatsapp_send_message"}

SYSTEM_PROMPT = build_system_prompt()


class AssistantTurn(BaseModel):
    reply: str = Field(min_length=1, max_length=800)
    tool: ToolName = "none"
    tool_argument: str = Field(default="", max_length=120)
    chat: str = Field(default="", max_length=120)
    text: str = Field(default="", max_length=2000)


class AssistantBrain:
    def __init__(self, provider: OllamaProvider):
        self.provider = provider

    @staticmethod
    def system_prompt() -> str:
        return SYSTEM_PROMPT

    def respond(self, message: str, history: list[dict[str, str]] | None = None) -> dict[str, Any]:
        messages: list[dict[str, str]] = [{"role": "system", "content": SYSTEM_PROMPT}]
        for item in (history or [])[-8:]:
            role = item.get("role")
            content = item.get("content", "")
            if role in {"user", "assistant"} and isinstance(content, str) and content.strip():
                messages.append({"role": role, "content": content[:1200]})
        messages.append({"role": "user", "content": message[:4000]})

        try:
            raw = self.provider.structured_chat(
                messages=messages,
                schema=AssistantTurn.model_json_schema(),
                options={"num_ctx": 4096, "num_predict": 220, "temperature": 0.3},
            )
            turn = AssistantTurn.model_validate(raw)
        except (OllamaUnavailable, ValidationError, ValueError, TypeError) as exc:
            raise ValueError(f"Could not produce a valid reply: {exc}") from exc

        data = turn.model_dump()
        argument = str(data.get("tool_argument") or "").strip()
        chat = str(data.get("chat") or "").strip()
        text = str(data.get("text") or "").strip()

        if data["tool"] == "none":
            argument, chat, text = "", "", ""
        elif data["tool"] in TOOLS_NEEDING_ARGUMENT and not argument:
            # No target means there is nothing to run; fall back to a plain answer.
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
