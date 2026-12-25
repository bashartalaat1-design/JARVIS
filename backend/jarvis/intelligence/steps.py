"""Run one chat request as a short plan of steps, in order, under the same boundary.

One request can need more than one action: "افتح وورد واكتب التقرير" opens Word and
then types into it, and "دلوقتي اكتب" only makes sense as the second half of that.
Until now the model could name exactly one tool, so the second half either never
ran or ran into whatever window had the focus (the browser he typed the request
in). This module runs a small plan instead: up to ``MAX_STEPS`` steps, in the
order the model gave them.

Three rules hold for every step, in this order:

* ``decide()`` from ``jarvis.security.permissions`` is asked before anything runs.
  A never-tier step refuses the whole turn before the first step runs, a
  confirm-tier step stops the loop and shows the exact text it would send, and an
  auto-tier step runs.
* A step that stops (a confirmation, a failure) ends the loop there. The steps
  after it do not run, and the reply says so.
* The reply is written here, from the step results. The model never describes
  what happened, because it does not know.

Nothing in this module touches Windows or the model: the loop takes the parsed
turn and one dispatcher callable, so it is tested without a desktop. ``main.py``
passes a dispatcher that calls exactly the helpers a single tool goes through
today (``open_app_action``, ``run_desktop_tool``, ``run_input_tool``), which is
what keeps the permission tiers, the preview/confirm tokens and the audit rows
identical for a step and for a lone tool.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Sequence

from jarvis.security.permissions import ActionTier, PermissionDecision, decide

# A plan is short on purpose. A small model plans badly past a few steps, and
# every step is another thing that can go wrong on his screen.
MAX_STEPS = 4

# Chat tool name -> the action name the permission boundary knows it by. A tool
# missing from this table is passed to decide() under an unregistered name, and
# decide() refuses what it does not know: default deny, the same rule the
# boundary applies everywhere else, rather than a second list of permissions.
TOOL_PERMISSION: dict[str, str] = {
    "open_app": "apps.open",
    "list_apps": "apps.list",
    "terminal_action": "terminal.diagnostic",
    "web_search": "web.search",
    "web_research": "web.read",
    "file_search": "files.search",
    "file_read": "files.read",
    "screen_capture": "screen.capture",
    "screen_analyze": "screen.inspect",
    "screen_elements": "screen.inspect",
    "notifications_recent": "notifications.read",
    "whatsapp_open": "whatsapp.open",
    "whatsapp_open_chat": "whatsapp.open_chat",
    "whatsapp_read_messages": "whatsapp.read_messages",
    "whatsapp_send_message": "whatsapp.send_message",
    "type_text": "input.type",
    "press_keys": "input.keys",
    "click_at": "input.click",
    "scroll": "input.scroll",
    "drag": "input.drag",
    "cursor_position": "input.pointer",
    "screen_find": "screen.find",
    "screen_click": "screen.click",
    "clipboard_read": "clipboard.read",
    "clipboard_write": "clipboard.write",
    "file_find": "files.find",
    "routine_add": "routines.add",
    "routine_list": "routines.list",
    "routine_delete": "routines.delete",
    # A reminder is his own note with a time on it: auto tier, so a plan can set
    # one and carry on to the next step without stopping to ask him.
    "remind_in": "reminders.add",
    "remind_at": "reminders.add",
    "remind_list": "reminders.list",
    "remind_cancel": "reminders.delete",
    "web_open": "web.open",
    "web_page_read": "web.read",
    # Mail: reading his own mail is auto tier; sending and replying are confirm
    # tier, so a send stops the plan here and waits for his yes.
    "email_inbox": "mail.inbox",
    "email_search": "mail.search",
    "email_read": "mail.read",
    "email_status": "mail.status",
    "email_send": "mail.send",
    "email_reply": "mail.reply",
    "browser_session": "browser.session",
    "history_search": "memory.search",
    "create_3d_scene": "models.create",
    "ui_control": "ui.control",
    # One line in a local JSON file, and the route that removes it again.
    "remember_preference": "preferences.remember",
    # A new file in JARVIS's own documents folder, never an overwrite, so it is the
    # same auto tier as the preference line: it runs and reports the path.
    "create_presentation": "documents.create",
    "create_document": "documents.create",
    "create_spreadsheet": "documents.create",
    # Reading and setting the machine are auto tier; power and a kill are confirm,
    # which is what makes the plan loop stop and ask once for those two.
    "system_status": "system.status",
    "system_set": "system.set",
    "system_power": "system.power",
    "system_kill": "system.kill",
    # The television and the phone: auto tier, so a plan can turn the TV down and
    # open an app on the phone in the same request, each one still checked here.
    "tv_status": "tv.status",
    "tv_power": "tv.power",
    "tv_volume": "tv.volume",
    "tv_channel": "tv.channel",
    "tv_app": "tv.app",
    "tv_input": "tv.input",
    "tv_key": "tv.key",
    "tv_browse": "tv.browse",
    "tv_pair": "tv.pair",
    "tv_check": "tv.check",
    "android_status": "android.status",
    "android_pair": "android.pair",
    "android_connect": "android.connect",
    "android_app": "android.app",
    "android_input": "android.input",
    "android_screenshot": "android.screenshot",
    "android_read": "android.read",
    "android_app_manage": "android.app_manage",
    "android_settings": "android.settings",
    "android_browser": "android.browser",
    "android_dial": "android.dial",
    "android_whatsapp": "android.whatsapp",
    "android_files": "android.files",
    "android_record": "android.record",
    "android_clipboard": "android.clipboard",
    "android_stay_awake": "android.stay_awake",
    "android_doze_whitelist": "android.doze_whitelist",
    "android_screen_timeout": "android.screen_timeout",
    "android_search": "android.search",
    "android_open_url": "android.open_url",
}

# Dispatcher statuses that mean the step really happened on the machine. An
# "unverified" step ran but its result is not confirmed (a chat opened on a
# search hit, say), so the loop continues and the reply says it is unsure.
STEP_RAN = frozenset({"launched", "completed", "ok", "sent", "opened", "unverified"})
# Dispatcher statuses that mean the step is waiting for his yes.
STEP_PAUSED = frozenset({"awaiting_confirmation", "confirmation_required"})


def permission_action(tool: str) -> str:
    """The action name ``decide()`` knows this chat tool by."""
    name = str(tool or "").strip()
    return TOOL_PERMISSION.get(name) or f"chat.tool.{name}"


# --------------------------------------------------------------------------- plan


@dataclass(frozen=True)
class Step:
    """One action in a plan, with the fields a single tool request carries."""

    index: int
    tool: str
    tool_argument: str = ""
    chat: str = ""
    text: str = ""
    window: str = ""

    def payload(self, *, confirmed: bool = False) -> dict[str, Any]:
        """The dict the dispatcher receives: the same keys a lone turn has."""
        return {
            "index": self.index,
            "tool": self.tool,
            "tool_argument": self.tool_argument,
            "chat": self.chat,
            "text": self.text,
            "window": self.window,
            "confirmed": bool(confirmed),
        }


def steps_from_turn(turn: Mapping[str, Any] | None) -> list[Step]:
    """The plan in one parsed turn: its steps, or its single tool.

    A turn without ``steps`` yields exactly one step built from the single-tool
    fields, which is what keeps older callers and single-action requests working
    as they did. Steps whose tool is ``none`` are dropped and the rest renumbered,
    so the index in the reply and in the audit trail is always 1..n.
    """
    data = dict(turn or {})
    steps: list[Step] = []
    raw = data.get("steps")
    if isinstance(raw, (list, tuple)):
        for item in raw:
            if not isinstance(item, Mapping):
                continue
            tool = str(item.get("tool") or "none").strip()
            if tool in {"", "none"}:
                continue
            steps.append(
                Step(
                    index=len(steps) + 1,
                    tool=tool,
                    tool_argument=str(item.get("tool_argument") or "").strip()[:120],
                    chat=str(item.get("chat") or "").strip()[:120],
                    text=str(item.get("text") or "")[:2000],
                    window=str(item.get("window") or "").strip()[:120],
                )
            )
            if len(steps) >= MAX_STEPS:
                break
    if steps:
        return steps

    tool = str(data.get("tool") or "none").strip()
    if tool in {"", "none"}:
        return []
    return [
        Step(
            index=1,
            tool=tool,
            tool_argument=str(data.get("tool_argument") or "").strip()[:120],
            chat=str(data.get("chat") or "").strip()[:120],
            text=str(data.get("text") or "")[:2000],
            window=str(data.get("window") or "").strip()[:120],
        )
    ]


@dataclass
class StepRecord:
    """What happened to one step: the row the audit log and the API both use."""

    index: int
    tool: str
    status: str  # executed | awaiting_confirmation | failed | refused | skipped
    executed: bool
    detail: dict[str, Any] = field(default_factory=dict)
    step: Step | None = None

    def public(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "tool": self.tool,
            "status": self.status,
            "executed": self.executed,
        }


@dataclass
class PausedPlan:
    """A plan that stopped for his yes: the steps still to run, and what ran."""

    steps: list[Step]  # the paused step first, then what is left
    done: list[StepRecord] = field(default_factory=list)
    total: int = 0
    conversation_id: str = ""


@dataclass
class StepRun:
    """The outcome of one pass through the loop."""

    status: str  # completed | awaiting_confirmation | refused | failed | empty
    records: list[StepRecord] = field(default_factory=list)
    reply: str = ""
    paused: PausedPlan | None = None

    @property
    def executed(self) -> bool:
        return any(record.executed for record in self.records)

    def public(self) -> list[dict[str, Any]]:
        return [record.public() for record in self.records]


# --------------------------------------------------------------------------- loop


def run_steps(
    steps: Sequence[Step],
    dispatch: Callable[[dict[str, Any]], dict[str, Any]],
    *,
    arabic: bool = False,
    audit: Callable[[str, dict[str, Any]], None] | None = None,
    confirmed: Iterable[int] = (),
    done: Sequence[StepRecord] = (),
    total: int | None = None,
) -> StepRun:
    """Run a plan in order, through ``dispatch``, under the permission boundary.

    ``confirmed`` holds the indexes of steps he has already said yes to (a resumed
    plan), and ``done`` carries the records of the steps that ran before a pause so
    the final summary covers the whole request.
    """
    plan = list(steps)
    records = list(done)
    allowed_by_him = {int(index) for index in confirmed}
    total = int(total or (len(records) + len(plan)))
    if not plan:
        return StepRun(status="empty", records=records, reply="")

    # A never-tier step anywhere in the plan refuses the whole turn before the first
    # step runs. Half a plan he was told no to is worse than none of it: opening Word
    # and then refusing to type leaves him with a window he did not ask for.
    for step in plan:
        decision = decide(permission_action(step.tool))
        if decision.tier is ActionTier.NEVER:
            return _refuse_plan(step, plan, records, decision, arabic, audit, total)

    for position, step in enumerate(plan):
        rest = plan[position + 1:]
        decision = decide(permission_action(step.tool))

        if decision.tier is ActionTier.NEVER:  # the pre-pass already refused; never skip decide()
            return _refuse_plan(step, plan, records, decision, arabic, audit, total)

        if decision.tier is ActionTier.CONFIRM and step.index not in allowed_by_him:
            return _pause(step, rest, records, arabic, audit, total)

        result = _call(dispatch, step, confirmed=step.index in allowed_by_him)
        status = str(result.get("status") or "").strip()

        if status in STEP_PAUSED:
            # The dispatcher itself asked for a confirmation (an app preview, a
            # message token). The loop treats it as its own pause, so the steps
            # after it wait for the same yes.
            return _pause(step, rest, records, arabic, audit, total, detail=result)

        ran = status in STEP_RAN
        record = StepRecord(
            index=step.index,
            tool=step.tool,
            status="executed" if ran else "failed",
            executed=ran,
            detail=result,
            step=step,
        )
        records.append(record)
        _write_audit(audit, record, decision, total)
        if not ran:
            return StepRun(
                status="failed",
                records=[*records, *_skipped(rest)],
                reply=_fail_reply(records, step, rest, arabic),
            )

    return StepRun(status="completed", records=records, reply=_done_reply(records, arabic))


def _call(
    dispatch: Callable[[dict[str, Any]], dict[str, Any]], step: Step, *, confirmed: bool
) -> dict[str, Any]:
    """One dispatcher call. A step that raises fails that step, not the whole turn."""
    try:
        result = dispatch(step.payload(confirmed=confirmed))
    except Exception as exc:  # noqa: BLE001 - reported as this step's failure
        return {
            "status": "failed",
            "tool": step.tool,
            "error": f"{type(exc).__name__}: {exc}"[:200],
        }
    return dict(result or {})


def _refuse_plan(
    offending: Step,
    plan: Sequence[Step],
    records: Sequence[StepRecord],
    decision: PermissionDecision,
    arabic: bool,
    audit: Callable[[str, dict[str, Any]], None] | None,
    total: int,
) -> StepRun:
    """Refuse the whole plan: the offending step is refused, every other one skipped."""
    record = StepRecord(
        index=offending.index,
        tool=offending.tool,
        status="refused",
        executed=False,
        detail={"status": "refused", "reason": decision.reason},
        step=offending,
    )
    _write_audit(audit, record, decision, total)
    rows = [
        record
        if step is offending
        else StepRecord(index=step.index, tool=step.tool, status="skipped", executed=False, step=step)
        for step in plan
    ]
    return StepRun(status="refused", records=[*records, *rows], reply=_refuse_reply(offending, arabic))


def _pause(
    step: Step,
    rest: Sequence[Step],
    records: Sequence[StepRecord],
    arabic: bool,
    audit: Callable[[str, dict[str, Any]], None] | None,
    total: int,
    detail: dict[str, Any] | None = None,
) -> StepRun:
    record = StepRecord(
        index=step.index,
        tool=step.tool,
        status="awaiting_confirmation",
        executed=False,
        detail=dict(detail or {}),
        step=step,
    )
    _write_audit(audit, record, decide(permission_action(step.tool)), total)
    return StepRun(
        status="awaiting_confirmation",
        records=[*records, record, *_skipped(rest)],
        reply=_pause_reply(records, step, rest, arabic, total, detail=detail),
        paused=PausedPlan(steps=[step, *rest], done=list(records), total=total),
    )


def _skipped(rest: Sequence[Step]) -> list[StepRecord]:
    return [
        StepRecord(index=step.index, tool=step.tool, status="skipped", executed=False, step=step)
        for step in rest
    ]


def _write_audit(
    audit: Callable[[str, dict[str, Any]], None] | None,
    record: StepRecord,
    decision: PermissionDecision,
    total: int,
) -> None:
    """One audit row per step, with its index and its result."""
    if audit is None:
        return
    audit(
        "chat_step",
        {
            "index": record.index,
            "of": total,
            "tool": record.tool,
            "action": permission_action(record.tool),
            "tier": decision.tier.value,
            "status": record.status,
            "executed": record.executed,
        },
    )


# --------------------------------------------------------------------------- replies
# Written here from the step results, never by the model: a small model mangles
# Arabic and invents what it did not see.


def _count_ar(count: int) -> str:
    if count == 1:
        return "خطوة واحدة"
    if count == 2:
        return "خطوتين"
    if 3 <= count <= 10:
        return f"{count} خطوات"
    return f"{count} خطوة"


def _phrase(step: Step, result: Mapping[str, Any], arabic: bool) -> str:
    """One short phrase for one step that ran, built from its result."""
    detail = result.get("detail") if isinstance(result.get("detail"), dict) else {}
    detail = dict(detail or {})
    tool = step.tool
    app = str((result.get("app") or {}).get("name") or step.tool_argument or "").strip()
    title = str(result.get("window_title") or "").strip()
    unsure = str(result.get("status") or "") == "unverified"

    if tool == "open_app":
        phrase = f"فتحت {app}" if arabic else f"opened {app}"
    elif tool == "list_apps":
        count = int(result.get("count") or 0)
        phrase = f"عرضت {count} برنامج" if arabic else f"listed {count} apps"
    elif tool == "type_text":
        chars = int(detail.get("chars") or len(step.text or step.tool_argument or ""))
        if arabic:
            phrase = f"كتبت {chars} حرف" + (f" في «{title}»" if title else "")
        else:
            phrase = f"typed {chars} characters" + (f' in "{title}"' if title else "")
    elif tool == "press_keys":
        combo = str(detail.get("combo") or step.tool_argument or "")
        phrase = f"دست {combo}" if arabic else f"pressed {combo}"
    elif tool == "click_at":
        point = f"({detail.get('x')}, {detail.get('y')})"
        phrase = f"دوست على {point}" if arabic else f"clicked at {point}"
    elif tool == "scroll":
        notches = int(detail.get("notches") or 0)
        direction = ("لفوق" if notches > 0 else "لتحت") if arabic else ("up" if notches > 0 else "down")
        phrase = (
            f"عملت سكرول {abs(notches)} نوتش {direction}"
            if arabic
            else f"scrolled {abs(notches)} notches {direction}"
        )
    elif tool == "drag":
        phrase = "سحبت على الشاشة" if arabic else "dragged on the screen"
    elif tool == "cursor_position":
        phrase = "قرأت مكان المؤشر" if arabic else "read the pointer position"
    elif tool == "screen_click":
        name = str(detail.get("matched_name") or step.tool_argument or "").strip()
        phrase = (
            f"دوست على «{name}»" + (f" في «{title}»" if title else "")
            if arabic
            else f'clicked "{name}"' + (f' in "{title}"' if title else "")
        )
    elif tool == "screen_find":
        count = int(detail.get("count") or 0)
        phrase = f"لقيت {count} عنصر بالاسم ده" if arabic else f"found {count} matching controls"
    elif tool == "clipboard_read":
        chars = int(detail.get("chars") or 0)
        phrase = f"قريت {chars} حرف من الكليبورد" if arabic else f"read {chars} characters from the clipboard"
    elif tool == "clipboard_write":
        chars = int(detail.get("chars") or 0)
        phrase = f"نسخت {chars} حرف على الكليبورد" if arabic else f"copied {chars} characters to the clipboard"
    elif tool == "file_find":
        count = int(detail.get("count") or 0)
        phrase = f"لقيت {count} ملف بالاسم ده" if arabic else f"found {count} files by name"
    elif tool == "routine_add":
        phrase = f"حفظت روتين «{detail.get('title') or step.text}»" if arabic else f"saved the routine {detail.get('title') or step.text}"
    elif tool == "routine_list":
        count = int(detail.get("count") or 0)
        phrase = f"عرضت {count} روتين" if arabic else f"listed {count} routines"
    elif tool == "routine_delete":
        phrase = f"مسحت الروتين «{detail.get('title', '')}»" if arabic else f"deleted the routine {detail.get('title', '')}"
    elif tool == "web_open":
        phrase = "فتحت الصفحة" if arabic else "opened the page"
    elif tool == "web_page_read":
        chars = int(detail.get("chars") or 0)
        phrase = f"قريت صفحة فيها {chars} حرف" if arabic else f"read a page of {chars} characters"
    elif tool == "web_search":
        count = int(detail.get("count") or 0)
        query = str(detail.get("query") or step.tool_argument or "")
        phrase = (
            f"دورت على «{query}» ولقيت {count} نتيجة"
            if arabic
            else f'searched the web for "{query}" and found {count} hits'
        )
    elif tool == "web_research":
        count = int(detail.get("count") or 0)
        phrase = (
            f"بحثت وجبت إجابة من {count} مصدر"
            if arabic
            else f"researched the web and answered from {count} sources"
        )
    elif tool == "file_search":
        count = int(detail.get("count") or 0)
        phrase = f"لقيت {count} ملف" if arabic else f"found {count} files"
    elif tool == "file_read":
        name = str(detail.get("name") or step.tool_argument or "")
        phrase = f"قريت «{name}»" if arabic else f'read "{name}"'
    elif tool == "screen_capture":
        phrase = "خدت سكرين شوت" if arabic else "took a screenshot"
    elif tool == "screen_analyze":
        phrase = "وصفت الشاشة" if arabic else "described the screen"
    elif tool == "screen_elements":
        count = int(detail.get("count") or 0)
        phrase = (
            f"قريت {count} عنصر من النافذة"
            if arabic
            else f"read {count} controls from the window in front"
        )
    elif tool == "terminal_action":
        name = str(detail.get("action") or step.tool_argument or "")
        output = " ".join(str(detail.get("stdout") or "").split())[:120]
        if arabic:
            phrase = f"شغلت {name}" + (f": {output}" if output else "")
        else:
            phrase = f"ran {name}" + (f": {output}" if output else "")
    elif tool == "whatsapp_open":
        phrase = "فتحت واتساب" if arabic else "opened WhatsApp"
    elif tool == "whatsapp_open_chat":
        chat = str(step.chat or result.get("chat") or "").strip()
        phrase = f"فتحت شات {chat}" if arabic else f"opened the chat with {chat}"
    elif tool == "whatsapp_read_messages":
        phrase = "قريت آخر الرسايل" if arabic else "read the last messages"
    elif tool == "whatsapp_send_message":
        chat = str(step.chat or "").strip()
        phrase = f"بعتت لـ {chat}" if arabic else f"sent to {chat}"
    elif tool == "notifications_recent":
        phrase = "قريت الإشعارات" if arabic else "read the notifications"
    else:
        phrase = f"نفذت {tool}" if arabic else f"ran {tool}"

    if unsure:
        phrase += " (مش متأكد)" if arabic else " (unconfirmed)"
    return phrase


def _done_reply(records: Sequence[StepRecord], arabic: bool) -> str:
    """The summary of what actually ran, from the records."""
    ran = [record for record in records if record.executed]
    if not ran:
        return ""
    if len(ran) == 1:
        record = ran[0]
        return _phrase(record.step, record.detail, arabic) + "." if record.step else ""
    if arabic:
        joined = "، ".join(f"{record.index}) {_phrase(record.step, record.detail, arabic)}" for record in ran if record.step)
        return f"خلصت {_count_ar(len(ran))}: {joined}."
    joined = "; ".join(f"{record.index}) {_phrase(record.step, record.detail, arabic)}" for record in ran if record.step)
    return f"Ran {len(ran)} steps: {joined}."


def _preview(step: Step, arabic: bool) -> str:
    """The exact text a confirm-tier step would send, for him to approve."""
    text = " ".join((step.text or "").split())
    if len(text) > 300:
        text = text[:299].rstrip() + "…"
    chat = step.chat.strip()
    if step.tool == "whatsapp_send_message":
        return f"هبعت لـ {chat}: «{text}»" if arabic else f'send to {chat}: "{text}"'
    if step.tool in {"email.send", "message.send"}:
        target = f" لـ {chat}" if chat else ""
        return f"هبعت{target}: «{text}»" if arabic else f'send{(" to " + chat) if chat else ""}: "{text}"'
    if step.tool == "files.write_outside_roots":
        return (
            f"هكتب ملف برة الفولدرات المصرح بيها: {step.tool_argument}"
            if arabic
            else f"write a file outside the approved folders: {step.tool_argument}"
        )
    if step.tool in {"email_send", "email_reply"}:
        # The exact mail: account, recipient, subject, body. Built from the same
        # three fields the send will use, so what he approves is what goes.
        from jarvis.mail import preview as mail_preview

        return mail_preview(
            step.tool,
            step.chat,
            step.tool_argument,
            step.text,
            arabic=arabic,
        )
    if step.tool == "terminal_action":
        action = step.tool_argument or step.text or ""
        return (
            f"هشغل الأمر المسموح {action}"
            if arabic
            else f"run the allowlisted action {action}"
        )
    if text:
        return f"{step.tool}: «{text}»" if arabic else f'{step.tool}: "{text}"'
    return f"{step.tool} {step.tool_argument}".strip()


def _pause_reply(
    records: Sequence[StepRecord],
    step: Step,
    rest: Sequence[Step],
    arabic: bool,
    total: int,
    detail: Mapping[str, Any] | None = None,
) -> str:
    ran = _done_reply(records, arabic)
    preview = _preview(step, arabic)
    # A tool that showed the exact thing it would do (an allowlisted command line)
    # puts that line in front of him before he says yes, not after.
    command = ""
    if isinstance(detail, Mapping):
        inner = detail.get("detail")
        if isinstance(inner, Mapping):
            command = str(inner.get("command_preview") or "")
    if command:
        preview = f"{preview}: {command}"
    after = len(rest)
    if arabic:
        line = f"الخطوة {step.index} من {total} محتاجة تأكيدك: {preview}. قول «أيوه»."
        if after:
            line += f" وبعدها أكمل {_count_ar(after)}."
    else:
        line = f"Step {step.index} of {total} needs your confirmation: {preview}. Say yes."
        if after:
            line += f" I will then run the {after} remaining step{'s' if after != 1 else ''}."
    return f"{ran} {line}".strip()


def _failure_reason(detail: Mapping[str, Any], arabic: bool) -> str:
    status = str(detail.get("status") or "")
    if status == "not_found":
        return "مش لاقي البرنامج" if arabic else "the app was not found"
    if status == "ambiguous":
        return "في أكتر من برنامج بالاسم ده" if arabic else "more than one app matches that name"
    if status == "refused":
        return "الأداة رفضت التنفيذ" if arabic else "the tool refused"
    if status == "not_executed":
        return "الأداة دي مش موصولة بالشات" if arabic else "that tool is not wired to chat"
    if status == "expired":
        return "التأكيد انتهى" if arabic else "the confirmation expired"
    return "الأداة رجعت خطأ" if arabic else "the tool reported a failure"


def _fail_reply(
    records: Sequence[StepRecord], step: Step, rest: Sequence[Step], arabic: bool
) -> str:
    failed = records[-1] if records else None
    reason = _failure_reason(failed.detail if failed else {}, arabic)
    ran = _done_reply(records[:-1] if records else [], arabic)
    if arabic:
        line = f"الخطوة {step.index} ({step.tool}) ما نفذتش: {reason}."
        if rest:
            names = "، ".join(f"{item.index}) {item.tool}" for item in rest)
            line += f" والباقي ما اتنفذش: {names}."
        else:
            line += " ومفيش خطوات بعدها."
    else:
        line = f"Step {step.index} ({step.tool}) did not run: {reason}."
        if rest:
            names = ", ".join(f"{item.index}) {item.tool}" for item in rest)
            line += f" Untouched: {names}."
        else:
            line += " There were no steps after it."
    return f"{ran} {line}".strip()


def _refuse_reply(step: Step, arabic: bool) -> str:
    if arabic:
        return f"مش هنفذ الطلب ده: الخطوة {step.index} ({step.tool}) ممنوعة، فمفيش ولا خطوة هتتنفذ."
    return (
        f"I will not run this: step {step.index} ({step.tool}) is in the never tier, "
        "so none of the steps will run."
    )


def cancelled_reply(paused: PausedPlan | None, arabic: bool) -> str:
    """What he hears when he says no to a paused plan."""
    ran = _done_reply(list(paused.done), arabic) if paused else ""
    if arabic:
        line = "تمام، لغيت. مفيش حاجة اتبعتت والباقي ما اتنفذش."
    else:
        line = "Okay, cancelled. Nothing was sent and the rest did not run."
    return f"{ran} {line}".strip()


# --------------------------------------------------------------------------- store


class PendingPlans:
    """One paused plan per conversation, waiting for his yes.

    The plan that stopped is kept here rather than in the model's memory: it is
    the steps that have not run yet, so a "yes" resumes exactly where the loop
    stopped instead of asking the model to plan the same request again.
    """

    def __init__(self, ttl_seconds: int = 180, max_entries: int = 32):
        self.ttl_seconds = int(ttl_seconds)
        self.max_entries = int(max_entries)
        self._entries: dict[str, tuple[PausedPlan, float]] = {}
        self._lock = threading.Lock()

    def remember(self, conversation_id: str, paused: PausedPlan) -> None:
        now = time.monotonic()
        paused.conversation_id = conversation_id
        with self._lock:
            for key, (_, expiry) in list(self._entries.items()):
                if expiry <= now:
                    self._entries.pop(key, None)
            if len(self._entries) >= self.max_entries:
                oldest = min(self._entries, key=lambda key: self._entries[key][1])
                self._entries.pop(oldest, None)
            self._entries[conversation_id] = (paused, now + self.ttl_seconds)

    def take(self, conversation_id: str) -> PausedPlan | None:
        with self._lock:
            entry = self._entries.pop(conversation_id, None)
        if entry is None:
            return None
        paused, expiry = entry
        if expiry <= time.monotonic():
            return None
        return paused

    def clear(self, conversation_id: str) -> None:
        with self._lock:
            self._entries.pop(conversation_id, None)
