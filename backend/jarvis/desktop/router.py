"""Route one chat message to a tool, a confirmation, or a plain answer.

Order of work, cheapest and safest first:

1. A pending confirmation is settled by "أيوه" or "لأ". No model involved.
2. Deterministic intents ("افتح واتساب", "ابعت لأحمد: ...", "مين بعتلي")
   are resolved in code. A send goes out through the controller's verified-chat
   gate, and the reply says exactly what went to which chat.
3. Anything else goes to the local model once, as a structured tool request,
   and the answer is dispatched through the same permission boundary.

The reply text for tool actions is written here, not by the model: a small
model mangles Arabic, and a reply that misreports what happened is exactly
what the user should not have to catch.
"""
from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from jarvis.desktop import intents as intent_kinds
from jarvis.desktop.capabilities import capability
from jarvis.desktop.intents import parse_intent
from jarvis.intelligence.prompts import build_system_prompt, tool_request_instructions
from jarvis.notifications.service import NotificationsUnavailable
from jarvis.security.permissions import ActionTier, decide
from jarvis.whatsapp.desktop import ChatNotVerified, WhatsAppError, WhatsAppUnavailable


class ToolDecision(BaseModel):
    """Schema-constrained tool request, the same pattern the planner uses."""

    action: Literal[
        "answer",
        "refuse",
        "notifications_recent",
        "whatsapp_open",
        "whatsapp_open_chat",
        "whatsapp_read_messages",
        "whatsapp_send_message",
    ]
    chat: str = Field(default="", max_length=120)
    text: str = Field(default="", max_length=2000)
    reply: str = Field(default="", max_length=900)


@dataclass
class PendingSend:
    token: str
    chat: str
    text: str
    created_at: float
    expires_at: float


def _clip(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def human_when(iso_timestamp: str, now: datetime | None = None) -> str:
    """Short Egyptian Arabic relative time, falling back to a clock time."""
    try:
        moment = datetime.fromisoformat(iso_timestamp)
    except (TypeError, ValueError):
        return ""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    current = now or datetime.now(timezone.utc)
    seconds = max(0, int((current - moment.astimezone(timezone.utc)).total_seconds()))

    if seconds < 60:
        return "دلوقتي"
    minutes = seconds // 60
    if minutes < 60:
        if minutes == 1:
            return "من دقيقة"
        if minutes == 2:
            return "من دقيقتين"
        return f"من {minutes} دقيقة"
    hours = minutes // 60
    if hours < 24:
        if hours == 1:
            return "من ساعة"
        if hours == 2:
            return "من ساعتين"
        return f"من {hours} ساعات"
    local = moment.astimezone()
    days = hours // 24
    prefix = "امبارح" if days == 1 else f"من {days} أيام"
    return f"{prefix} {local.strftime('%H:%M')}"


class AssistantRouter:
    PREVIEW_TTL_SECONDS = 120

    def __init__(
        self,
        *,
        whatsapp: Any,
        notifications: Any,
        llm: Any = None,
        audit: Any = None,
        memory: Any = None,
    ):
        self.whatsapp = whatsapp
        self.notifications = notifications
        self.llm = llm
        self.audit = audit
        self.memory = memory
        self._pending: PendingSend | None = None
        self._lock = threading.Lock()
        self._last_chat = ""
        self._expired_notice = False

    # -- entry point ------------------------------------------------------
    def handle(self, message: str, conversation_id: str = "default") -> dict[str, Any]:
        text = (message or "").strip()
        if not text:
            return self._result("اكتب طلبك.", action="answer")

        pending = self._current_pending()
        if pending is not None:
            if intent_kinds.is_confirmation(text):
                return self._confirm(pending)
            if intent_kinds.is_cancellation(text):
                return self._cancel(pending)
            # He moved on to something else. Drop the armed message rather than
            # leave it waiting for a "yes" he may say about a different request.
            with self._lock:
                self._pending = None
            result = self._dispatch(text, conversation_id)
            if result.get("status") != "awaiting_confirmation":
                result["reply"] = str(result.get("reply", "")) + "\n(ولغيت الرسالة اللي كانت مستنية تأكيد.)"
            return result

        return self._dispatch(text, conversation_id)

    def _dispatch(self, text: str, conversation_id: str) -> dict[str, Any]:

        parsed = parse_intent(text)
        if parsed.kind == intent_kinds.WHATSAPP_OPEN:
            return self._open_whatsapp()
        if parsed.kind == intent_kinds.WHATSAPP_OPEN_CHAT:
            return self._open_chat(parsed.chat)
        if parsed.kind == intent_kinds.WHATSAPP_READ_MESSAGES:
            return self._read_messages(10)
        if parsed.kind == intent_kinds.NOTIFICATIONS_RECENT:
            return self._recent_notifications(5)
        if parsed.kind == intent_kinds.WHATSAPP_SEND_MESSAGE:
            return self._prepare_send(parsed.chat or self._last_chat, parsed.message)
        if parsed.kind == intent_kinds.CAPABILITIES:
            return self._capabilities()
        if parsed.kind == intent_kinds.CONFIRM:
            if self._expired_notice:
                self._expired_notice = False
                return self._result(
                    "التأكيد ده انتهى قبل ما ترد. اطلب الرسالة تاني وأنا أوريك النص.",
                    action="whatsapp.send_message",
                    status="expired",
                )
            return self._result("مفيش حاجة مستنية تأكيد.", action="answer")
        if parsed.kind == intent_kinds.CANCEL:
            return self._result("تمام، ملغيت.", action="answer")

        return self._model_turn(text, conversation_id)

    # -- model turn -------------------------------------------------------
    def _model_turn(self, message: str, conversation_id: str) -> dict[str, Any]:
        if self.llm is None:
            return self._result(
                "الموديل المحلي مش متاح دلوقتي، فمش هقدر أرد على السؤال ده. "
                "أوامر واتساب والجهاز شغالة عادي من غير الموديل.",
                action="answer",
                status="model_unavailable",
            )

        history = self.memory.recent(conversation_id, limit=8) if self.memory else []
        # The endpoint stores the user's message before routing, so drop the copy
        # that is already about to be sent as USER MESSAGE.
        if history and history[-1].get("content", "").strip() == message.strip():
            history = history[:-1]
        messages = [{"role": "system", "content": build_system_prompt()}]
        for item in history[-8:]:
            role = item.get("role")
            content = item.get("content", "")
            if role in {"user", "assistant"} and isinstance(content, str) and content.strip():
                messages.append({"role": role, "content": content[:1200]})
        messages.append(
            {
                "role": "user",
                "content": tool_request_instructions() + "\nUSER MESSAGE:\n" + message[:2000],
            }
        )

        try:
            raw = self.llm.structured_chat(
                messages=messages,
                schema=ToolDecision.model_json_schema(),
                options={"num_ctx": 4096, "num_predict": 320, "temperature": 0.1},
            )
            decision = ToolDecision.model_validate(raw)
        except ValidationError:
            return self._result(
                "مفهمتش الطلب ده كويس. قوله بطريقة تانية وأنا أنفذه.",
                action="answer",
                status="needs_clarification",
            )

        if decision.action == "answer":
            reply = decision.reply.strip() or "مفهمتش الطلب ده كويس. قوله بطريقة تانية."
            return self._result(reply, action="answer")

        if decision.action == "refuse":
            reply = decision.reply.strip() or "ده مش من ضمن اللي أقدر أعمله."
            return self._result(reply, action="refuse", status="refused")

        spec = capability(decision.action)
        if spec is None:
            return self._result("الأداة دي مش موجودة عندي.", action=decision.action, status="refused")

        tier = spec.tier
        if tier is ActionTier.NEVER:
            return self._result(
                "ده مش هعمله: الحذف والدفع وتغيير إعدادات الجهاز وتثبيت البرامج ممنوعة عندي.",
                action=spec.action,
                status="refused",
            )

        if tier is ActionTier.CONFIRM:
            if decision.action == "whatsapp_send_message":
                return self._prepare_send(decision.chat or self._last_chat, decision.text)
            return self._result(
                "الإجراء ده محتاج تأكيدك قبل التنفيذ.",
                action=spec.action,
                status="needs_confirmation",
            )

        return self._run_tool(decision.action, decision)

    def _run_tool(self, tool: str, decision: ToolDecision) -> dict[str, Any]:
        if tool == "notifications_recent":
            return self._recent_notifications(5)
        if tool == "whatsapp_open":
            return self._open_whatsapp()
        if tool == "whatsapp_open_chat":
            return self._open_chat(decision.chat)
        if tool == "whatsapp_read_messages":
            return self._read_messages(10)
        if tool == "whatsapp_send_message":
            return self._prepare_send(decision.chat or self._last_chat, decision.text)
        return self._result("مش عارف أنفذ الطلب ده.", action=tool, status="refused")

    # -- notifications ----------------------------------------------------
    def _recent_notifications(self, limit: int) -> dict[str, Any]:
        decision = decide("notifications.read")
        if not decision.allowed:
            return self._result(decision.reason, action="notifications.read", status="refused")
        try:
            items = self.notifications.recent(limit)
        except Exception as exc:
            return self._result(
                f"مش عارف أقرا الإشعارات دلوقتي: {exc}",
                action="notifications.read",
                status="failed",
            )

        if not items:
            status = self.notifications.status() if hasattr(self.notifications, "status") else {}
            hint = ""
            if status.get("access") in {"denied", "not_granted"}:
                hint = (
                    "\nلازم تسمح بالوصول: الإعدادات > الخصوصية والأمان > الإشعارات > "
                    "«اسمح للتطبيقات بالوصول لإشعاراتك»، وبعدين شغّل الباك إند تاني."
                )
            elif status.get("last_error"):
                hint = f"\nآخر خطأ: {_clip(status['last_error'], 160)}"
            return self._result(
                "مفيش إشعارات واتساب متسجلة لحد دلوقتي." + hint,
                action="notifications.read",
            )

        lines = [f"آخر {len(items)} إشعارات:"]
        for item in items:
            sender = item.get("sender") or "حد"
            body = _clip(item.get("body", ""), 140)
            when = human_when(item.get("received_at", ""))
            lines.append(f"- {sender}: {body}" + (f" ({when})" if when else ""))
        return self._result("\n".join(lines), action="notifications.read", detail={"count": len(items)})

    # -- whatsapp ---------------------------------------------------------
    def _open_whatsapp(self) -> dict[str, Any]:
        decision = decide("whatsapp.open")
        if not decision.allowed:
            return self._result(decision.reason, action="whatsapp.open", status="refused")
        try:
            self.whatsapp.ensure_open()
        except WhatsAppUnavailable as exc:
            return self._result(f"مش عارف أفتح واتساب: {_clip(str(exc), 240)}", action="whatsapp.open", status="failed")
        except WhatsAppError as exc:
            return self._result(f"واتساب مفتوح بس فيه مشكلة: {_clip(str(exc), 240)}", action="whatsapp.open", status="failed")
        return self._result("واتساب مفتوح.", action="whatsapp.open", executed=True)

    def _open_chat(self, chat: str) -> dict[str, Any]:
        chat = (chat or "").strip()
        if not chat:
            return self._result("لأي شات؟ قولي الاسم.", action="whatsapp.open_chat", status="needs_clarification")
        decision = decide("whatsapp.open_chat")
        if not decision.allowed:
            return self._result(decision.reason, action="whatsapp.open_chat", status="refused")
        try:
            result = self.whatsapp.open_chat(chat)
        except (WhatsAppUnavailable, WhatsAppError) as exc:
            return self._result(
                f"مش عارف أفتح شات {chat}: {_clip(str(exc), 240)}",
                action="whatsapp.open_chat",
                status="failed",
            )
        self._last_chat = chat
        if result.get("verified"):
            return self._result(
                f"فتحت شات {result.get('header') or chat}.",
                action="whatsapp.open_chat",
                executed=True,
                detail=result,
            )
        return self._result(
            f"كتبت «{chat}» في البحث وضغطت Enter، بس مش متأكد إن الشات نفسه اللي فتح"
            + (f" (اللي ظاهر: {result.get('header')})" if result.get("header") else "")
            + ". بص على الشاشة وقولي لو غلط.",
            action="whatsapp.open_chat",
            executed=True,
            status="unverified",
            detail=result,
        )

    def _read_messages(self, limit: int) -> dict[str, Any]:
        decision = decide("whatsapp.read_messages")
        if not decision.allowed:
            return self._result(decision.reason, action="whatsapp.read_messages", status="refused")
        try:
            result = self.whatsapp.read_messages(limit)
        except (WhatsAppUnavailable, WhatsAppError) as exc:
            return self._result(
                f"مش عارف أقرا الرسايل: {_clip(str(exc), 240)}",
                action="whatsapp.read_messages",
                status="failed",
            )
        messages = result.get("messages") or []
        if not messages:
            return self._result(
                "الشات مفتوح بس مش لاقي رسايل أقراها. "
                + _clip(result.get("note", ""), 200),
                action="whatsapp.read_messages",
                status="empty",
                detail=result,
            )
        header = result.get("chat") or ""
        lines = [f"آخر {len(messages)} في {header}:" if header else f"آخر {len(messages)} رسايل:"]
        for item in messages:
            lines.append(f"- {_clip(item.get('text', ''), 200)}")
        if result.get("source") == "ocr":
            lines.append("(مقروءة من صورة الشاشة، فممكن يكون فيها أخطاء.)")
        return self._result("\n".join(lines), action="whatsapp.read_messages", executed=True, detail=result)

    # -- sending -----------------------------------------------------------
    def _prepare_send(self, chat: str, text: str) -> dict[str, Any]:
        """Send the message now, or arm one token when the boundary says confirm.

        Sending is auto tier: he already named the chat and said the words, so a
        second question is only a thing to click through. What keeps it safe is
        inside the controller, not in front of it: ``send_message`` opens the chat,
        refuses unless the header matches the name he gave, and types nothing when
        it does not. The token flow below is still here and still tested, because
        the router obeys the tier instead of restating it: put the tier back to
        confirm and the one confirmation comes back with it.
        """
        chat = (chat or "").strip()
        text = (text or "").strip()

        if not text:
            return self._result(
                "إيه نص الرسالة اللي أبعتها؟",
                action="whatsapp.send_message",
                status="needs_clarification",
            )
        if not chat:
            return self._result(
                "لأي شات أبعتها؟ افتح الشات الأول أو قولي الاسم.",
                action="whatsapp.send_message",
                status="needs_clarification",
            )

        decision = decide("whatsapp.send_message", confirmed=False)
        if not decision.allowed and decision.tier is ActionTier.NEVER:
            return self._result(decision.reason, action="whatsapp.send_message", status="refused")
        if decision.tier is not ActionTier.CONFIRM:
            return self._send_now(chat, text)

        token = secrets.token_urlsafe(24)
        now = time.monotonic()
        with self._lock:
            self._pending = PendingSend(
                token=token,
                chat=chat,
                text=text,
                created_at=now,
                expires_at=now + self.PREVIEW_TTL_SECONDS,
            )
        if self.audit is not None:
            self.audit.record(
                "whatsapp_send_preview", {"chat": chat[:80], "chars": len(text), "token_suffix": token[-6:]}
            )
        return self._result(
            f"هبعت لـ {chat}:\n«{text}»\nأأكد؟ قول «أيوه».",
            action="whatsapp.send_message",
            status="awaiting_confirmation",
            confirmation={
                "token": token,
                "chat": chat,
                "text": text,
                "expires_in_seconds": self.PREVIEW_TTL_SECONDS,
            },
        )

    def _current_pending(self) -> PendingSend | None:
        with self._lock:
            pending = self._pending
            if pending is None:
                return None
            if pending.expires_at <= time.monotonic():
                self._pending = None
                self._expired_notice = True
                return None
            return pending

    def _confirm(self, pending: PendingSend) -> dict[str, Any]:
        with self._lock:
            current = self._pending
            self._pending = None
        if current is None or current.token != pending.token:
            return self._result(
                "التأكيد ده انتهى أو اتستخدم. اطلب الرسالة تاني.",
                action="whatsapp.send_message",
                status="expired",
            )
        if current.expires_at <= time.monotonic():
            return self._result(
                "التأكيد ده انتهى (دقيقتين). اطلب الرسالة تاني.",
                action="whatsapp.send_message",
                status="expired",
            )

        decision = decide("whatsapp.send_message", confirmed=True)
        if not decision.allowed:
            return self._result(decision.reason, action="whatsapp.send_message", status="refused")

        return self._send(current.chat, current.text)

    def _send_now(self, chat: str, text: str) -> dict[str, Any]:
        """Auto tier: send it, and say afterwards exactly what went to which chat."""
        return self._send(chat, text)

    def _send(self, chat: str, text: str) -> dict[str, Any]:
        """The one place a message leaves the machine, whichever tier allowed it.

        The verified-chat gate is the controller's, and it raises before a
        character is typed. So a chat that cannot be confirmed is a refusal with
        nothing sent, not a send that might have reached the wrong person.
        """
        try:
            result = self.whatsapp.send_message(text, chat)
        except ChatNotVerified as exc:
            self._audit("whatsapp_send_refused", {"chat": chat[:80], "reason": _clip(str(exc), 200)})
            return self._result(
                f"مبعتتش حاجة: مش عارف أتأكد إن شات {chat} هو اللي فتح، "
                "والرسالة ما اتكتبتش أصلاً. افتح الشات بنفسك أو قولي اسمه بالظبط وأنا أجرب تاني.",
                action="whatsapp.send_message",
                status="refused",
                detail={"chat": chat, "reason": "chat_not_verified"},
            )
        except (WhatsAppUnavailable, WhatsAppError) as exc:
            self._audit("whatsapp_send_failed", {"chat": chat[:80], "reason": _clip(str(exc), 200)})
            return self._result(
                f"محاولتش أبعت: {_clip(str(exc), 240)}",
                action="whatsapp.send_message",
                status="failed",
            )

        sent = bool(result.get("sent"))
        self._audit(
            "whatsapp_message_sent" if sent else "whatsapp_message_unverified",
            {
                "chat": chat[:80],
                "chars": len(text),
                "verified_by": str(result.get("verified_by") or ""),
            },
        )
        if sent:
            self._last_chat = chat
            return self._result(
                f"اتبعتت لـ {chat}: «{_clip(text, 120)}».",
                action="whatsapp.send_message",
                executed=True,
                detail={"chat": chat, "chars": len(text)},
            )
        return self._result(
            f"ضغطت Enter بس مش متأكد إن الرسالة اتبعتت لـ {chat}. بص على الشات.",
            action="whatsapp.send_message",
            status="unverified",
            detail=result,
        )

    def _audit(self, event: str, detail: dict[str, Any]) -> None:
        """One audit row. A log that is down never stops a send being reported."""
        if self.audit is None:
            return
        try:
            self.audit.record(event, detail)
        except Exception:
            pass

    def _cancel(self, pending: PendingSend) -> dict[str, Any]:
        with self._lock:
            self._pending = None
        if self.audit is not None:
            self.audit.record("whatsapp_send_cancelled", {"chat": pending.chat[:80]})
        return self._result("تمام، ملغيت. مبعتتش حاجة.", action="whatsapp.send_message", status="cancelled")

    # -- public confirmation API (used by the HTTP routes) ----------------
    def open_chat(self, name: str) -> dict[str, Any]:
        return self._open_chat(name)

    def read_messages(self, limit: int = 10) -> dict[str, Any]:
        return self._read_messages(limit)

    def prepare_send(self, chat: str, text: str) -> dict[str, Any]:
        return self._prepare_send(chat, text)

    def confirm_send(self, token: str | None = None) -> dict[str, Any]:
        pending = self._current_pending()
        if pending is None:
            return self._result(
                "مفيش رسالة مستنية تأكيد. اطلب الرسالة الأول.",
                action="whatsapp.send_message",
                status="expired",
            )
        if token and token != pending.token:
            return self._result(
                "التأكيد ده مش بتاع الرسالة المستنية، فمبعتتش حاجة.",
                action="whatsapp.send_message",
                status="expired",
            )
        return self._confirm(pending)

    def cancel_send(self) -> dict[str, Any]:
        pending = self._current_pending()
        if pending is None:
            return self._result("مفيش حاجة مستنية تأكيد.", action="whatsapp.send_message", status="cancelled")
        return self._cancel(pending)

    # -- small surface for the merged chat route --------------------------
    @property
    def has_pending_confirmation(self) -> bool:
        """True while an approved-but-unsent message is waiting for its yes."""
        return self._current_pending() is not None

    def drop_pending(self) -> bool:
        """Forget an armed message without sending it, when another confirmation took its place."""
        with self._lock:
            had_one = self._pending is not None
            self._pending = None
        return had_one

    def open_whatsapp(self) -> dict[str, Any]:
        return self._open_whatsapp()

    def recent_notifications(self, limit: int = 5) -> dict[str, Any]:
        return self._recent_notifications(limit)

    # -- misc -------------------------------------------------------------
    def _capabilities(self) -> dict[str, Any]:
        return self._result(
            "أعرف أفتح واتساب، وأفتح شات باسم، وأقرا آخر الرسايل، وأقولك مين بعتلك "
            "من إشعارات ويندوز. وببعت الرسالة على طول وأقولك بعتت إيه لمين. "
            "الحذف والدفع وتغيير إعدادات الجهاز وتثبيت البرامج مش بعملها.",
            action="answer",
        )

    @staticmethod
    def _result(
        reply: str,
        *,
        action: str,
        status: str = "ok",
        executed: bool = False,
        confirmation: dict[str, Any] | None = None,
        detail: Any = None,
    ) -> dict[str, Any]:
        return {
            "reply": reply,
            "action": action,
            "status": status,
            "executed": executed,
            "confirmation": confirmation,
            "detail": detail,
        }
