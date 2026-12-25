import base64
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import Response
from fastapi.middleware.cors import CORSMiddleware

from jarvis.api import desktop_routes, state
from jarvis.api import models3d_api
from jarvis.api.tv_api import build_router as build_tv_router
from jarvis.api.android_api import build_router as build_phone_router
from jarvis.models3d.service import Model3DService
from jarvis.api.desktop_actions_api import router as desktop_actions_router
from jarvis.api.clipboard_api import router as clipboard_router
from jarvis.api.desktop_input_api import router as desktop_input_router
from jarvis.api.files_find_api import router as files_find_router
from jarvis.api.learned_api import build_router as build_learned_router
from jarvis.api.preferences_api import build_router as build_preferences_router
from jarvis.api.reminders_api import build_router as build_reminders_router
from jarvis.api.routines_api import build_router as build_routines_router
from jarvis.api.screen_control_api import router as screen_control_router
from jarvis.api.web_pages_api import router as web_pages_router
from jarvis.api.voice_listen_api import build_listen_router
from jarvis.api.schemas import (
    AppCancelRequest,
    AppConfirmRequest,
    AppOpenRequest,
    ChatRequest,
    FileSearchRequest,
    FileRootRequest,
    FileSearchIntelRequest,
    FileReadRequest,
    FileBrowseRequest,
    FileAnalyzeRequest,
    TaskPlanRequest,
    TerminalPreviewRequest,
    TerminalExecuteRequest,
    TerminalCancelRequest,
    VoiceRequest,
    VisionAnalyzeRequest,
    ScreenClickPreviewRequest,
    ScreenClickExecuteRequest,
    ScreenClickCancelRequest,
    WebReadRequest,
    WebResearchRequest,
    WebSearchRequest,
)
from jarvis.browser.pages import PageReader, describe_page_action
from jarvis.clipboard.service import ClipboardService, describe_clipboard
from jarvis.apps.service import (
    AmbiguousAppError,
    AppLaunchError,
    AppLauncher,
    AppNotFoundError,
    PendingAppPreviews,
)
from jarvis.core.config import settings
from jarvis.desktop import intents as intent_kinds
from jarvis.desktop.intents import parse_intent
from jarvis.filesystem.service import WorkspaceFileService
from jarvis.filesystem.intelligence import FileIntelligenceError, FileIntelligenceService
from jarvis.intelligence.assistant import (
    AssistantBrain,
    app_name_from_request,
    describe_action,
    is_arabic,
    is_cancellation,
    is_confirmation,
)
from jarvis.intelligence.ollama_provider import OllamaUnavailable
from jarvis.intelligence.planner import PlanningError, TaskPlanner
from jarvis.intelligence.router import CommandRouter
from jarvis.intelligence.provider_api import build_router as build_provider_router
from jarvis.api.model_provider_api import build_router as build_model_provider_router
from jarvis.core.secrets import SecretStore
from jarvis.intelligence import self_check
from jarvis.intelligence.providers import build_provider
from jarvis.intelligence.steps import (
    PausedPlan,
    PendingPlans,
    StepRun,
    cancelled_reply,
    permission_action,
    run_steps,
    steps_from_turn,
)
from jarvis.android import describe as describe_phone
from jarvis.devices import route_device, which_device_question
from jarvis.android import intents as phone_intents
from jarvis.android import service as phone_service
from jarvis.tv import describe as describe_tv
from jarvis.tv import intents as tv_intents
from jarvis.tv import service as tv_service
from jarvis.browser import session as browser_session
from jarvis.intelligence.web_research import WebResearchError, WebSearchService
from jarvis import ui_state
from jarvis.mail import connect as mail_connect
from jarvis.mail import describe as describe_mail
from jarvis.mail.service import MAIL_TOOLS, MailService
from jarvis.memory.conversation import ConversationMemory
from jarvis.memory.learned import LearnedActionStore
from jarvis.memory.preferences import PreferenceStore
from jarvis.security.audit import AuditLog
from jarvis.reminders.service import (
    ReminderScheduler,
    ReminderService,
    ReminderStore,
    describe_reminder,
)
from jarvis.routines.service import (
    RoutineScheduler,
    RoutineService,
    RoutineStore,
    describe_routine,
)
from jarvis.documents import service as documents
from jarvis.system import service as system_control
from jarvis.documents.outline import (
    DOCUMENT,
    PRESENTATION,
    SPREADSHEET,
    accepts_offer,
    document_kind,
    is_heavy_request,
)
from jarvis.screen.capture import ScreenCaptureError, capture_screen_png
from jarvis.screen.control_actions import (
    TOOL_ACTIONS as SCREEN_TOOL_ACTIONS,
    ControlActions,
    describe_control_action,
)
from jarvis.screen.controls import UIInspectionError, inspect_foreground_window
from jarvis.screen.clicker import SafeUIClicker, UIClickError
from jarvis.screen.input import InputController, TOOL_ACTIONS, describe_input
from jarvis.screen.vision import VisionService, VisionUnavailable
from jarvis.security.permissions import (
    ActionTier,
    authorize_terminal_action,
    decide,
    is_terminal_action_allowed,
    tier_for,
)
from jarvis.terminal.service import SafeTerminal
from jarvis.voice.listener import WakeWordListener
from jarvis.voice.tts import VoiceUnavailable, synthesize_speech


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Reading Windows notifications is the only background work JARVIS starts on
    # its own: it is read-only, local, and can be turned off with
    # NOTIFICATIONS_ENABLED=false.
    state.notifications.start()
    # The wake-word listener starts with the app (JARVIS_WAKE_WORD_ENABLED, on by
    # default, and the switch in the interface stops it). It fails soft: a missing
    # microphone or model is reported in /api/voice/listen/status and never stops
    # the API from serving, and typing keeps working with the loop down.
    if settings.wake_word_enabled:
        voice_listener.start()
    # The routine clock. A single uvicorn worker runs it, so one thread is one
    # runner; it stops with the app and a bad routine never stops the clock.
    if settings.routines_enabled:
        routine_scheduler.start()
    # The reminder clock: the same shape as the routine one, on a one-second tick,
    # because "بعد خمس دقايق" should land on the minute he asked for. A reminder that
    # came due while the app was closed is fired on the first pass.
    if settings.reminders_enabled:
        reminder_scheduler.start()
    try:
        yield
    finally:
        reminder_scheduler.stop()
        routine_scheduler.stop()
        voice_listener.stop()
        state.notifications.stop()


app = FastAPI(
    title="JARVIS API",
    version="0.15.0",
    description=(
        "Local-first bilingual desktop assistant: app launcher, WhatsApp Desktop control through UI "
        "Automation, Windows message notifications, permission tiers, file actions with undo, a browser "
        "service, cloud or local AI providers, on-demand local screen understanding, safe web research, "
        "approved-folder file intelligence, preview-first terminal actions, real keyboard and mouse control, "
        "clicking a control by its name with an OCR fallback, a plain-text clipboard, a file name search, "
        "saved routines on a clock, one-shot reminders that fire once and stop, "
        "and opening or reading a web page, "
        "optional neural voice, and a fully local wake-word listener with offline speech-to-text"
    ),
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type"],
)

files = WorkspaceFileService(settings.workspace_dir)
file_intelligence = FileIntelligenceService(settings.workspace_dir, settings.data_dir / "file_roots.json")
terminal = SafeTerminal(settings.workspace_dir)
audit = AuditLog(settings.data_dir / "jarvis.sqlite3")
memory = ConversationMemory(settings.data_dir / "jarvis.sqlite3")
# His standing instructions, in his own words: one small JSON file in the data
# folder, local only, printed into the prompt and never sent anywhere else.
preferences = PreferenceStore(settings.data_dir / "preferences.json")
# The actions he told JARVIS to do once. A later request with the same words
# runs the same call without asking the model again; a different sentence does
# not, because a different sentence is a different instruction.
learned_actions = LearnedActionStore(settings.data_dir / "learned_actions.json")
# One provider layer for the whole app: cloud (Groq/Gemini) when configured, local Ollama as fallback.
llm = build_provider(settings)
# A key pasted into the interface has to take effect now, not on the next start, so
# the provider is rebuilt in place rather than re-imported.
def _rebuild_llm() -> None:
    global llm
    SecretStore().load_into_environment()
    llm = build_provider(settings)
    if getattr(llm, "audit", None) is None:
        try:
            llm.audit = audit.record
        except Exception:  # pragma: no cover - the audit never breaks a rebuild
            pass
    return llm
# A rate limit and the wait it caused are written to the same audit log as
# everything else, so a turn that fell back can be read back and explained.
if hasattr(llm, "audit"):
    llm.audit = audit.record
# The desktop routes act on these same objects, so a message approved in chat is the
# one the interface confirms, and one audit log records both.
state.configure(audit=audit, memory=memory, llm=llm)
planner = TaskPlanner(llm)
assistant = AssistantBrain(llm, preferences=preferences)
# The rule table in front of the model: the short Arabic commands it should not
# be asked to guess at. It answers in the model's own shape, so the turn below
# runs through the same dispatcher, tiers, previews and audit rows.
command_router = CommandRouter()
app_launcher = AppLauncher()
app_previews = PendingAppPreviews()
# One terminal preview per conversation, waiting for his yes. The token itself
# lives in the terminal service, which is the only thing that can spend it, so a
# preview shown in chat is the same single-use preview the panel confirms.
terminal_previews = PendingAppPreviews(ttl_seconds=SafeTerminal.PREVIEW_TTL_SECONDS)
# A plan that stopped for his yes: the steps that have not run yet, per conversation.
pending_plans = PendingPlans()
# A document waiting on one answer: the structure we offered him, or the file we
# just built and offered to open. One per conversation, dropped when it goes stale.
pending_documents = documents.PendingDocuments()
web_research = WebSearchService()
mail = MailService()
studio = Model3DService(settings.data_dir / "models", llm=None)
vision = VisionService(settings.ollama_base_url, settings.vision_model)
ui_clicker = SafeUIClicker()
# Typing, clicking, hotkeys, scrolling and dragging: auto tier, audited, no prompt.
pc_input = InputController(audit=audit)
# Reading the window in front and clicking a control by the name on it: the same
# input layer sends the click, so the guards and the audit rows are the same ones.
screen_controls = ControlActions(pc_input, audit=audit)
# Plain text on the clipboard, capped and audited by length only.
clipboard = ClipboardService(audit=audit)
# Opening a page, and reading one as text: no browser driving, no clicks on a page.
pages = PageReader(allowed_domains=settings.web_allowed_domains, audit=audit)
# Saved routines: one command, run at the time he chose, through the same steps.
routine_store = RoutineStore(settings.data_dir / "jarvis.sqlite3")
routines = RoutineService(routine_store, audit=audit)
routine_scheduler = RoutineScheduler(routines, tick_seconds=settings.routine_tick_seconds, audit=audit)
# One-shot reminders: a note to himself with a time on it, in the same sqlite file
# so it survives a restart. The thread beside the routine clock fires each one once;
# what a fired reminder does with the memory and the page is wired further down,
# after the objects it needs exist.
reminder_store = ReminderStore(settings.data_dir / "jarvis.sqlite3")
reminders = ReminderService(reminder_store, audit=audit)
reminder_scheduler = ReminderScheduler(reminders, tick_seconds=settings.reminder_tick_seconds, audit=audit)
# The wake-word listener owns its own microphone thread; the routes only start and
# watch it, so no request ever waits on the models or the device.
voice_listener = WakeWordListener(audit=audit)
# The television on his network and the phone on his cable. Both keep their own
# small state file in the data folder (the TV's key and address, the phone's
# wireless address); neither is ever edited by hand, and both write an audit row
# for every command they actually send.
tv = tv_service.TvService(audit=audit)
phone = phone_service.PhoneService(audit=audit)

app.include_router(desktop_routes.router)
app.include_router(desktop_actions_router)
app.include_router(desktop_input_router)
app.include_router(screen_control_router)
app.include_router(clipboard_router)
app.include_router(files_find_router)
app.include_router(web_pages_router)
app.include_router(build_routines_router(routines, routine_scheduler))
app.include_router(build_reminders_router(reminders, reminder_scheduler))
app.include_router(build_preferences_router(preferences))
app.include_router(build_learned_router(learned_actions))
app.include_router(build_provider_router(llm))
app.include_router(build_model_provider_router(
    SecretStore(), rebuild=_rebuild_llm, provider=lambda: llm))
app.include_router(build_listen_router(voice_listener))
app.include_router(models3d_api.router)
app.include_router(build_tv_router(tv))
app.include_router(build_phone_router(phone))


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "app": settings.app_name, "version": app.version, "model": llm.model}


@app.get("/api/ai/status")
def ai_status() -> dict[str, object]:
    return llm.status()


def _compatible_line(provider: object) -> str:
    """One line for the second backend, in the same self-check answer.

    It asks the endpoint what it lists, so the line is a fact: either it answers and
    names the model it would use, or it says what came back. The key is never printed.
    """
    # The app wraps the cloud slot in a resilient provider, which may in turn be a
    # chain with Groq first: look at every level instead of one shape.
    candidates: list[object] = [provider]
    primary = getattr(provider, "primary", None)
    if primary is not None:
        candidates.append(primary)
    candidates.extend(list(getattr(provider, "providers", []) or []))
    candidates.extend(list(getattr(primary, "providers", []) or []))
    # The resilient wrapper also reports the name of its primary, so the one that
    # matters is the one that can actually list models.
    target = next((item for item in candidates
                   if getattr(item, "name", "") == "freemodel" and hasattr(item, "models")),
                  None)
    if target is None:
        return ""
    if not bool(getattr(target, "configured", False)):
        return "\n- freemodel: مفيش مفتاح محفوظ."
    try:
        models = tuple(target.models(timeout=8.0))
    except Exception as exc:  # noqa: BLE001 - the failure is the line
        return f"\n- freemodel: مش بيرد ({str(exc)[:100]})"
    first = models[0] if models else "؟"
    total = len(getattr(target, "api_keys", ()) or ())
    usable = len(target.usable_keys()) if hasattr(target, "usable_keys") else total
    index = int(getattr(target, "active_index", 0) or 0) + 1
    where = f"، المفتاح {index} من {total} (فاضل {usable} النهاردة)" if total > 1 else ""
    return f"\n- freemodel: بيرد، {len(models)} موديل، أول واحد {first}{where}"


@app.get("/api/ai/self-check")
def ai_self_check() -> dict[str, object]:
    """One structured request with the real schema, in one call.

    The model that answers a structured turn is configured, not hard-coded, and a
    model that returns empty content turns every chat into a failure. This is the
    second it takes to find out, instead of finding out at his desk.
    """
    # Every model in the chain, so one call says what the key can actually reach.
    chain = getattr(llm, "model_chain", ())
    if chain:
        report = self_check.run_chain(llm)
        audit.record(
            "ai_self_check",
            {
                "ok": bool(report.get("ok")),
                "provider": report.get("provider"),
                "configured_model": report.get("configured_model"),
                "usable_model": report.get("usable_model"),
                "models": [row.get("model") for row in report.get("models") or []],
            },
        )
        lines = [
            f"- {row.get('model')}: {'ok' if row.get('ok') else str(row.get('error') or 'failed')[:120]}"
            for row in report.get("models") or []
        ]
        summary = (
            f"الموديل الشغال: {report.get('usable_model') or 'مفيش'} — جرّبت {len(lines)} موديل."
            if report.get("ok")
            else f"مفيش موديل شغال على المفتاح ده. شوف {llm.GROQ_CONSOLE_URL if hasattr(llm, 'GROQ_CONSOLE_URL') else 'console.groq.com/keys'}."
        )
        return {**report, "line": summary + ("\n" + "\n".join(lines) if lines else "")
                + _compatible_line(llm)}
    result = self_check.run(llm)
    audit.record(
        "ai_self_check",
        {"ok": bool(result.get("ok")), "provider": result.get("provider"),
         "model": result.get("model"), "seconds": result.get("seconds")},
    )
    return {**result, "line": self_check.line(result, arabic=True) + _compatible_line(llm)}


@app.post("/api/voice/speak")
async def voice_speak(payload: VoiceRequest) -> Response:
    try:
        audio, voice = await synthesize_speech(payload.text)
    except VoiceUnavailable as exc:
        audit.record("voice_failed", {"chars": len(payload.text), "reason": str(exc)[:200]})
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    audit.record("voice_generated", {"chars": len(payload.text), "voice": voice})
    return Response(
        content=audio,
        media_type="audio/mpeg",
        headers={"Cache-Control": "no-store", "X-JARVIS-Voice": voice},
    )


@app.get("/api/memory/history")
def conversation_history(
    conversation_id: str = Query(default="default", min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$"),
    limit: int = Query(default=40, ge=1, le=40),
) -> dict[str, object]:
    return {"messages": memory.recent(conversation_id, limit), "conversation_id": conversation_id}


def _provider_fields() -> dict[str, object]:
    """Which model answered, so the interface can say when the fallback answered."""
    meta = getattr(llm, "last_reply", None)
    if meta is not None and hasattr(meta, "as_dict"):
        return dict(meta.as_dict())
    name = str(getattr(llm, "name", "ollama"))
    return {
        "provider": name,
        "model": llm.model,
        "primary_provider": name,
        "fallback": False,
        "fallback_reason": None,
    }


def _answer(reply: str, action: dict[str, object], *, executed: bool = False) -> dict[str, object]:
    return {
        "reply": reply,
        "status": "ok",
        "tool_request": {"tool": "open_app", "argument": ""},
        "action": action,
        "executed": executed,
        **_provider_fields(),
    }


def _desktop_answer(result: dict[str, object], conversation_id: str) -> dict[str, object]:
    """Shape a desktop-control result like every other chat answer."""
    reply = str(result.get("reply", ""))
    memory.add(conversation_id, "assistant", reply)
    tool = str(result.get("action") or "answer")
    status = str(result.get("status") or "ok")
    action = {"status": status, "tool": tool, "detail": result.get("detail")}
    audit.record(
        "chat_response",
        {"model": llm.model, "chars": len(reply), "tool": tool, "status": status, "executed": bool(result.get("executed"))},
    )
    return {
        "reply": reply,
        "status": "ok",
        "tool_request": {"tool": tool, "argument": ""},
        "action": action,
        "executed": bool(result.get("executed")),
        "confirmation": result.get("confirmation"),
        **_provider_fields(),
    }


def _desktop_turn(message: str, conversation_id: str) -> dict[str, object]:
    """One turn through the desktop controller: intents, confirmations, tools."""
    try:
        result = state.assistant.handle(message, conversation_id)
    except OllamaUnavailable as exc:
        audit.record("chat_unavailable", {"reason": str(exc)[:300]})
        raise HTTPException(
            status_code=503,
            detail="No AI model could answer. Check the cloud provider key or that Ollama is running with the selected model installed.",
        ) from exc
    return _desktop_answer(result, conversation_id)


DESKTOP_TOOL_ROUTES = {
    "notifications_recent",
    "whatsapp_open",
    "whatsapp_open_chat",
    "whatsapp_read_messages",
    "whatsapp_send_message",
}


def run_desktop_tool(tool: str, turn: dict[str, object]) -> dict[str, object]:
    """Send a model tool request through the same boundary the desktop routes use."""
    chat = str(turn.get("chat") or "")
    text = str(turn.get("text") or "")
    if tool == "whatsapp_open":
        return state.assistant.open_whatsapp()
    if tool == "whatsapp_open_chat":
        return state.assistant.open_chat(chat)
    if tool == "whatsapp_read_messages":
        return state.assistant.read_messages(10)
    if tool == "whatsapp_send_message":
        return state.assistant.prepare_send(chat, text)
    if tool == "notifications_recent":
        return state.assistant.recent_notifications(5)
    return {
        "reply": describe_action({"status": "not_executed", "tool": tool}, ""),
        "action": tool,
        "status": "not_executed",
        "executed": False,
    }


# The last app JARVIS opened. The chat box lives in a browser, so by the time he
# asks JARVIS to type, the browser has the focus again; typing goes back to the
# app JARVIS just opened instead of into the page he typed the request on.
_LAST_OPENED_APP: dict[str, str] = {"name": ""}


def run_input_tool(tool: str, turn: dict[str, object]) -> dict[str, object]:
    """Hand one model input request to the keyboard and mouse layer.

    The model puts a key combination or a point in ``tool_argument`` and the text
    to type in ``text``; ``InputController.run_tool`` parses it, bounds it,
    refuses the secure desktop and password fields, and writes the audit row.
    """
    window = str(turn.get("window") or "").strip() or _LAST_OPENED_APP["name"]
    return pc_input.run_tool(
        tool,
        str(turn.get("tool_argument") or ""),
        str(turn.get("text") or ""),
        window,
    )


# The four reminder tools, in the order the prompt lists them. Declared before the
# route table below, which maps every one of them to the reminder service.
REMINDER_TOOLS = ("remind_in", "remind_at", "remind_list", "remind_cancel")


# The tools added after the keyboard layer: the clipboard, a file name search, the
# saved routines and the two page tools, plus the two that read a window and click
# a control by name. Each one answers in the same shape the input tools use
# (status / action / detail), so one reply writer and one step dispatcher carry all
# of them, and a step inside a routine behaves exactly like a step in chat.
EXTRA_TOOL_ROUTES: dict[str, str] = {
    **{name: "screen" for name in SCREEN_TOOL_ACTIONS},
    "clipboard_read": "clipboard",
    "clipboard_write": "clipboard",
    "file_find": "files",
    "routine_add": "routines",
    "routine_list": "routines",
    "routine_delete": "routines",
    # A reminder is his own note, auto tier: it is set, listed and taken back
    # without a prompt, and the reply names the exact time it resolved to.
    **{name: "reminders" for name in REMINDER_TOOLS},
    "web_open": "pages",
    "web_page_read": "pages",
    # The tools that used to be advertised and then answered "not wired": the
    # public web, the approved-folder files and the screen. They run through the
    # services that already existed for their panels, and answer in the same shape
    # as the rest, so one reply writer and one step dispatcher carry them.
    "web_search": "web",
    "web_research": "web",
    "file_search": "files",
    "file_read": "files",
    "screen_capture": "screen",
    "screen_analyze": "screen",
    "screen_elements": "screen",
    # His standing instructions: one line in the local preferences file.
    "remember_preference": "preferences",
    # The files he asks for: a deck, a document, a sheet, written into the app's
    # own documents folder from his own words.
    "create_presentation": "documents",
    "create_document": "documents",
    "create_spreadsheet": "documents",
    # The machine itself: readings, the sound and light and radios, power, a process.
    "system_status": "system",
    "system_set": "system",
    "system_power": "system",
    "system_kill": "system",
    # His three mail accounts: reading is auto tier, sending and replying stop the
    # plan and wait for his yes.
    **{name: "mail" for name in MAIL_TOOLS},
    # A named site in the browser profile he is already signed into.
    "browser_session": "browser",
    # What was said earlier: the words, when, and who said them.
    "history_search": "memory",
    # A 3D scene built from his words: a new file in the app's own models folder.
    "create_3d_scene": "models3d",
    # The screen as a value: studio, mode, hand control, voice, theme, brain, cards.
    "ui_control": "ui",
    # The television and the phone: their own modules answer every name, so one
    # row here per tool is all the chat route needs to reach them.
    **{name: "tv" for name in tv_service.TV_TOOLS},
    **{name: "phone" for name in phone_service.PHONE_TOOLS},
}

SYSTEM_TOOLS: tuple[str, ...] = ("system_status", "system_set", "system_power", "system_kill")

# The three document tools, and the file type each one makes.
DOCUMENT_TOOLS: dict[str, str] = {
    "create_presentation": PRESENTATION,
    "create_document": DOCUMENT,
    "create_spreadsheet": SPREADSHEET,
}


def provider_failure_line(exc: Exception, arabic: bool, *, heavy: bool = False) -> str:
    """One honest sentence naming the provider and the reason.

    A chat turn never ends in a bare 503 while a capable provider is configured: it
    ends with an answer or with this line. Three failures are named separately,
    because they need different things from him: an empty answer (the model spent
    its budget thinking), a rate limit, and everything else.
    """
    provider = str(getattr(exc, "provider", "") or "")
    if not provider:
        provider = str(getattr(llm, "name", "") or "Groq")
    empty = bool(getattr(exc, "empty", False))
    if str(getattr(exc, "reason", "")) == "model_unavailable":
        page = "https://console.groq.com/keys"
        if arabic:
            return (
                f"مفتاح {provider} ماعندهوش أي موديل شغال من اللي جرّبتهم. "
                f"افتح {page} وشوف الموديلات المتاحة على المفتاح، وحطّ واحد منها في GROQ_MODEL في .env."
            )
        return (
            f"The {provider} key has no usable model among the ones tried. "
            f"Open {page} to see which models the key can reach, and set one of them in GROQ_MODEL."
        )
    if empty:
        if arabic:
            return (
                f"{provider} رد بإجابة فاضية (الموديل صرف التوكنز في التفكير). "
                "جرّب تاني، ولو كرر، غيّر الموديل في .env أو شيل GROQ_MODEL وخليه الافتراضي."
            )
        return (
            f"{provider} returned an empty answer (the model spent its budget thinking). "
            "Try again, and if it repeats, change the model in .env or unset GROQ_MODEL to use the default."
        )
    if heavy:
        if arabic:
            return (
                f"مش قادر أعمل الطلب ده دلوقتي: {provider} مش راضي يرد (حد أو شبكة)، "
                f"والموديل المحلي الصغير مش هيعمله صح. جرّب تاني بعد دقيقة، ولو كررت، شوف مفتاح {provider} في .env."
            )
        return (
            f"I cannot do this one right now: {provider} is not answering (rate limit or network) "
            f"and the small local model cannot do it properly. Try again in a minute, and if it repeats, "
            f"check the {provider} key in .env."
        )
    if arabic:
        return f"{provider} مش راضي يرد دلوقتي: {str(exc)[:120]}. جرّب تاني بعد لحظة."
    return f"{provider} is not answering right now: {str(exc)[:120]}. Try again in a moment."


def heavy_unavailable_line(exc: Exception, arabic: bool) -> str:
    """Kept for the heavy path, which names the provider and what to do."""
    return provider_failure_line(exc, arabic, heavy=True)


def remember_preference_action(turn: dict[str, object]) -> dict[str, object]:
    """Save one of his standing instructions, in the words he used.

    The sentence goes in as it arrived: no rewriting, no summary, no parsing into
    fields. ``source_text`` keeps the message it came from, so a line in the
    prompt can always be traced back to what he actually said.
    """
    sentence = " ".join(str(turn.get("text") or turn.get("tool_argument") or "").split())
    if not sentence:
        return {
            "status": "refused",
            "action": "preferences.remember",
            "reason": "invalid_argument",
            "message": "There is nothing to remember.",
            "detail": {},
        }
    try:
        saved = preferences.add(sentence, source_text=str(turn.get("source_text") or sentence))
    except (OSError, ValueError) as exc:
        audit.record("preference_save_failed", {"reason": str(exc)[:160]})
        return {
            "status": "failed",
            "action": "preferences.remember",
            "reason": "write_failed",
            "message": str(exc)[:200],
            "detail": {},
        }
    audit.record("preference_saved", {"key": saved.key, "chars": len(saved.value)})
    return {
        "status": "ok",
        "action": "preferences.remember",
        "reason": "",
        "message": "",
        "detail": {"key": saved.key, "value": saved.value, "count": len(preferences.all())},
    }


def _turn_tools(turn: dict[str, object]) -> list[str]:
    steps = turn.get("steps")
    if isinstance(steps, list) and steps:
        return [str(step.get("tool") or "") for step in steps if isinstance(step, dict)]
    tool = str(turn.get("tool") or "none")
    return [] if tool in {"", "none"} else [tool]


def note_learned(message: str, turn: dict[str, object]) -> dict[str, object] | None:
    """Remember a sentence he gave once, and the call it actually ran.

    Nothing in the never tier is learned: a sentence that would have been refused
    cannot become a habit. A request that only listed or read something is not a
    habit either - only an action that ran is.
    """
    tools = [tool for tool in _turn_tools(turn) if tool]
    if not tools:
        return None
    for tool in tools:
        if decide(permission_action(tool)).tier is ActionTier.NEVER:
            audit.record("learned_action_refused", {"tool": tool})
            return None
    try:
        saved = learned_actions.learn(
            message,
            tool=str(turn.get("tool") or ""),
            tool_argument=str(turn.get("tool_argument") or ""),
            chat=str(turn.get("chat") or ""),
            text=str(turn.get("text") or ""),
            steps=[step for step in (turn.get("steps") or []) if isinstance(step, dict)],
        )
    except (OSError, ValueError) as exc:
        audit.record("learned_action_failed", {"reason": str(exc)[:160]})
        return None
    audit.record("learned_action_saved", {"tools": tools, "chars": len(saved.sentence)})
    return saved.as_dict()


def learned_turn(message: str) -> dict[str, object] | None:
    """The stored call for this exact request, if there is one."""
    found = learned_actions.match(message)
    if found is None:
        return None
    audit.record("chat_learned_action", {"tools": found.tools, "chars": len(found.sentence)})
    return found.turn()


LEARNED_LINE_AR = "حفظت الطلب ده، هعمله من غير سؤال المرة الجاية."
LEARNED_LINE_EN = "Saved that request; I will do it without asking next time."


def learned_answer(
    answer: dict[str, object],
    message: str,
    turn: dict[str, object],
    source: str,
) -> dict[str, object]:
    """Learn the request now that it has run, and say so in one line.

    Only a turn the model had to read is learned: a routed command is already
    deterministic, and a learned one is already in the store. The line is said
    once, with the reply that ran, so he can correct it there and then.
    """
    if source != "model" or not answer.get("executed"):
        return answer
    saved = note_learned(message, turn)
    if saved is None:
        return answer
    line = LEARNED_LINE_AR if is_arabic(message) else LEARNED_LINE_EN
    reply = str(answer.get("reply") or "").strip()
    answer["reply"] = f"{reply} {line}".strip()
    return answer


def run_extra_tool(
    tool: str,
    turn: dict[str, object],
    conversation_id: str = "default",
) -> dict[str, object]:
    """Run one of the later tools, keeping the result shape every reply writer reads."""
    argument = str(turn.get("tool_argument") or "").strip()
    text = str(turn.get("text") or "")
    if tool in SCREEN_TOOL_ACTIONS:
        return screen_controls.run_tool(tool, argument, text)
    if tool == "clipboard_read":
        return clipboard.read()
    if tool == "clipboard_write":
        return clipboard.write(text or argument)
    if tool == "file_find":
        return file_find_action(argument or text)
    if tool in {"routine_add", "routine_list", "routine_delete"}:
        return routines.run_tool(tool, argument, text)
    if tool == "remember_preference":
        return remember_preference_action(turn)
    if tool in DOCUMENT_TOOLS:
        # The instruction is longer than the 120 character tool_argument, so "text"
        # is where the model puts it; the argument is the fallback for a routed turn.
        return documents.create(DOCUMENT_TOOLS[tool], text or argument)
    if tool in MAIL_TOOLS:
        # The chat field carries the recipient for a send, the account for a reply;
        # the argument carries the subject or the message number, text the body.
        return mail.run_tool(
            tool,
            argument,
            text,
            chat=str(turn.get("chat") or ""),
            confirmed=bool(turn.get("confirmed")),
        )
    if tool == "browser_session":
        return browser_session.open_site(argument or text)
    if tool == "history_search":
        return history_search_action(argument or text, conversation_id)
    if tool == "create_3d_scene":
        return create_3d_scene_action(argument or text)
    if tool == "ui_control":
        applied = ui_state.apply(argument or text)
        if not applied.get("ok"):
            return {"status": "refused", "action": "ui_control", "reason": "unknown_view",
                    "message": "قولي الشاشة: استوديو، كيمياء، فيزياء، هندسة، بناء، الإيد، الصوت، الثيم، الدماغ، الكروت.",
                    "detail": {"views": sorted(ui_state.VIEWS)}}
        return {"status": "ok", "action": "ui_control", "reason": "", "message": "", "detail": applied}
    if tool in SYSTEM_TOOLS:
        # The model names a capability from a fixed list; nothing it writes reaches
        # a shell. system_kill and system_power only run after his yes.
        return system_control.run_tool(tool, argument, text)
    if tool in tv_service.TV_TOOLS:
        # The TV and the phone keep their own name-to-method tables, so a new
        # capability is added in its module and reaches chat without a branch here.
        return tv.run_tool(tool, argument, text)
    if tool in phone_service.PHONE_TOOLS:
        return phone.run_tool(tool, argument, text)
    if tool in REMINDER_TOOLS:
        # The reminder belongs to the conversation he asked in, so the line it says
        # when it fires lands in the history of that chat, not a shared one.
        return reminders.run_tool(tool, argument, text, conversation_id=conversation_id)
    if tool in {"web_open", "web_page_read"}:
        return pages.run_tool(tool, argument, text)
    handler = INTELLIGENCE_TOOL_HANDLERS.get(tool)
    if handler is not None:
        return handler(turn)
    return {
        "status": "refused",
        "action": tool,
        "reason": "unknown_tool",
        "message": "That tool does not exist.",
        "detail": {},
    }


def run_tool(tool: str, turn: dict[str, object]) -> dict[str, object]:
    """Run one advertised tool by name, through the one registry that answers them.

    ``TOOL_HANDLERS`` is the list behind ``ToolName``: every tool the model may
    choose has exactly one row there, and the completeness test walks the literal
    and fails when a row is missing. A name with no row has nothing behind it, and
    says so, instead of sending him to a panel that was never going to answer.
    """
    handler = TOOL_HANDLERS.get(str(tool or "").strip())
    if handler is None:
        return {"status": "not_executed", "tool": tool, "argument": str(turn.get("tool_argument") or "")}
    return handler(turn)


def file_find_action(fragment: str) -> dict[str, object]:
    """Name search over the approved folders, in the same result shape."""
    try:
        found = file_intelligence.find_by_name(fragment)
    except (FileIntelligenceError, PermissionError) as exc:
        return {"status": "refused", "action": "files.find", "reason": "not_allowed",
                "message": str(exc)[:200], "detail": {}}
    except (ValueError, FileNotFoundError) as exc:
        return {"status": "refused", "action": "files.find", "reason": "invalid_argument",
                "message": str(exc)[:200], "detail": {}}
    return {"status": "ok", "action": "files.find", "reason": "", "message": "", "detail": found}


def _size_kb(size_bytes: object) -> str:
    try:
        size = int(size_bytes or 0)
    except (TypeError, ValueError):
        size = 0
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    return f"{max(1, round(size / 1024))} KB"


def describe_file_find(result: dict[str, object], *, arabic: bool = True) -> str:
    """The one sentence after a name search: how many, and the newest few."""
    status = str(result.get("status") or "")
    reason = str(result.get("reason") or "")
    detail = dict(result.get("detail") or {})
    if status == "ok":
        count = int(detail.get("count") or 0)
        fragment = str(detail.get("query") or "")
        if not count:
            return (
                f"مفيش ملف اسمه فيه «{fragment}» في الفولدرات المصرح بيها."
                if arabic
                else f'No file with "{fragment}" in its name in the approved folders.'
            )
        results = list(detail.get("results") or [])
        parts = [f"«{item.get('name', '')}» ({_size_kb(item.get('size_bytes'))})" for item in results[:4]]
        joined = "، ".join(parts)
        if arabic:
            return f"لقيت {count} ملف: {joined}."
        return f"Found {count} files: {joined}."
    if status == "refused":
        if reason == "invalid_argument":
            return (
                "محتاج حرفين على الأقل من اسم الملف."
                if arabic
                else "Give me at least two characters of the file name."
            )
        return (
            "مش هقدر أدور في الفولدرات دي."
            if arabic
            else "I cannot search those folders."
        )
    return ("مش عارف أقول إيه حصل." if arabic else "I cannot say what happened.")


# --------------------------------------------------------------------------- tools
# The tools that were advertised and then answered "not wired": the public web,
# the approved-folder files, the screen and the window in front. Each one runs the
# service that already existed for its panel, returns the same result shape the
# input and extra tools return (status / action / reason / message / detail) and
# writes the same audit row the panel route writes. The words he hears are written
# here from the result, in his language, like every other tool answer.

WEB_SEARCH_LIMIT = 6
WEB_RESEARCH_SOURCES = 3
FILE_SEARCH_LIMIT = 20
FILE_READ_PREVIEW = 700
SCREEN_ELEMENTS_LIMIT = 80
SCREEN_ELEMENT_NAMES = 5

TERMINAL_LABELS: dict[str, tuple[str, str]] = {
    "python_version": ("نسخة بايثون", "the Python version"),
    "node_version": ("نسخة نود", "the Node version"),
    "git_version": ("نسخة جت", "the Git version"),
    "current_directory": ("مسار الورك سبيس", "the workspace path"),
    "list_workspace": ("ملفات الورك سبيس", "the workspace files"),
    "open_notepad": ("المفكرة", "Notepad"),
    "open_calculator": ("الآلة الحاسبة", "Calculator"),
    "open_explorer": ("مستكشف الملفات", "File Explorer"),
    "open_browser": ("واجهة جارفيس", "the JARVIS page"),
}


def _clip(text: object, limit: int) -> str:
    """One line of a result, cut to ``limit`` characters for a chat reply."""
    value = " ".join(str(text or "").split())
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def _approved_roots() -> list[dict[str, object]]:
    try:
        return list(file_intelligence.list_roots())
    except Exception:  # a registry that will not read is no approved folder
        return []


def _resolve_approved_file(reference: str) -> tuple[str, str] | None:
    """The approved folder and the path inside it for a file the model named.

    The model gets one string: a path it read from a search result, or a bare name
    the user said out loud. An absolute path is mapped to the folder that contains
    it, a name is looked for inside each approved folder in turn, and nothing
    outside an approved folder resolves. So a read can never leave the folders he
    approved, however the model spells the file.
    """
    text = str(reference or "").strip().strip('"').strip("'")
    if not text:
        return None
    candidate = Path(text)
    for root in _approved_roots():
        root_id = str(root.get("root_id") or "")
        base = Path(str(root.get("path") or ""))
        if not root_id or not str(base):
            continue
        try:
            if candidate.is_absolute():
                relative = candidate.relative_to(base)
            else:
                if not (base / candidate).exists():
                    continue
                relative = candidate
        except (ValueError, OSError):
            continue
        return root_id, str(relative)
    return None


def _refused(action: str, reason: str, message: str, detail: dict[str, object] | None = None) -> dict[str, object]:
    return {"status": "refused", "action": action, "reason": reason, "message": message, "detail": detail or {}}


def _failed(action: str, reason: str, message: str, detail: dict[str, object] | None = None) -> dict[str, object]:
    return {"status": "failed", "action": action, "reason": reason, "message": message, "detail": detail or {}}


def _ok(action: str, detail: dict[str, object]) -> dict[str, object]:
    return {"status": "ok", "action": action, "reason": "", "message": "", "detail": detail}


# -- the public web ---------------------------------------------------------
def web_search_action(turn: dict[str, object]) -> dict[str, object]:
    """Search the public web and answer with the hits and their addresses."""
    query = str(turn.get("tool_argument") or "").strip() or str(turn.get("text") or "").strip()
    if not query:
        return _refused("web.search", "invalid_argument", "There is nothing to search for.")
    try:
        # The same query building and the same relevance filter as research: a plain
        # search is not an excuse to send his whole sentence and print what comes back.
        plan, results = web_research.search_plan(query, limit=WEB_SEARCH_LIMIT)
    except WebResearchError as exc:
        audit.record("web_search_failed", {"query_length": len(query), "reason": str(exc)[:200]})
        return _failed("web.search", "search_unavailable", str(exc)[:200], {"query": query})
    shown = results[:WEB_SEARCH_LIMIT]
    videos = [item for item in shown if str(item.get("kind")) == "video"]
    video_error = str(getattr(web_research, "last_video_error", "") or "")
    audit.record(
        "web_search",
        {
            "query_length": len(query),
            "result_count": len(results),
            "video_count": len(videos),
            "video_error": video_error[:200],
            "queries": [text for _, text in plan.queries],
        },
    )
    return _ok(
        "web.search",
        {
            "query": query,
            "count": len(shown),
            "results": shown,
            "videos": videos,
            "video_error": video_error,
            "queries": [text for _, text in plan.queries],
            "query_line": plan.line(),
            "read_only": True,
        },
    )


def web_research_action(turn: dict[str, object]) -> dict[str, object]:
    """Search, read the first pages and answer from them, with the sources."""
    query = str(turn.get("tool_argument") or "").strip() or str(turn.get("text") or "").strip()
    if not query:
        return _refused("web.read", "invalid_argument", "There is no question to research.")
    try:
        result = web_research.research(query, llm, WEB_RESEARCH_SOURCES)
    except WebResearchError as exc:
        audit.record(
            "web_research_failed",
            {"query_length": len(query), "reason": str(exc)[:200],
             "last_search_url": getattr(web_research, "last_search_url", "")[:300]},
        )
        return _failed("web.read", "search_unavailable", str(exc)[:200], {"query": query})
    except OllamaUnavailable as exc:
        # The search still works without the model that would summarize it, so he
        # gets the hits and the sources, and is told which piece is missing.
        audit.record("web_research_model_unavailable", {"query_length": len(query), "reason": str(exc)[:200]})
        try:
            results = web_research.search(query, WEB_SEARCH_LIMIT)
        except WebResearchError:
            results = []
        return _ok(
            "web.read",
            {
                "query": query,
                "answer": "",
                "sources": [],
                "results": results,
                "count": len(results),
                "model_unavailable": True,
                "model": str(getattr(llm, "model", "")),
            },
        )
    degraded = bool(result.get("degraded"))
    audit.record(
        "web_research_completed",
        {
            "query_length": len(query),
            "source_count": result["source_count"],
            "video_count": len(list(result.get("videos") or [])),
            "video_error": str(result.get("video_error") or "")[:200],
            "queries": list(result.get("queries") or []),
            "degraded": degraded,
            "summary_error": str(result.get("summary_error") or "")[:200],
            "model": llm.model,
        },
    )
    return _ok(
        "web.read",
        {
            "query": query,
            "answer": str(result["answer"]),
            "sources": list(result["sources"]),
            "results": list(result.get("results") or []),
            "videos": list(result.get("videos") or []),
            "video_error": str(result.get("video_error") or ""),
            "queries": list(result.get("queries") or []),
            "query_line": str(result.get("query_line") or ""),
            "suggestions": result.get("suggestions") or {},
            "count": int(result["source_count"]),
            "model_unavailable": degraded,
            "summary_error": str(result.get("summary_error") or ""),
            "model": str(getattr(llm, "model", "")),
        },
    )


# -- the approved folders ---------------------------------------------------
def file_search_action(turn: dict[str, object]) -> dict[str, object]:
    """Search the approved folders: names and contents, newest names first."""
    query = str(turn.get("tool_argument") or "").strip() or str(turn.get("text") or "").strip()
    if len(query) < 2:
        return _refused("files.search", "invalid_argument", "Give me at least two characters to search for.")
    try:
        results = file_intelligence.search(query, limit=FILE_SEARCH_LIMIT)
    except PermissionError as exc:
        return _refused("files.search", "not_allowed", str(exc)[:200])
    except FileNotFoundError as exc:
        return _refused("files.search", "no_folders", str(exc)[:200])
    except ValueError as exc:
        return _refused("files.search", "invalid_argument", str(exc)[:200])
    if results:
        audit.record("file_intelligence_search", {"query_length": len(query), "result_count": len(results), "match": "content"})
        return _ok("files.search", {"query": query, "count": len(results), "results": results, "match": "content"})

    # A content search only opens the file types it can read. A name search finds
    # any file, so "فين ملف X" still answers when the file is a photo or an archive.
    try:
        found = file_intelligence.find_by_name(query, limit=FILE_SEARCH_LIMIT)
    except (FileIntelligenceError, PermissionError, ValueError, FileNotFoundError):
        found = {"results": [], "count": 0}
    names = list(found.get("results") or [])
    audit.record("file_intelligence_search", {"query_length": len(query), "result_count": len(names), "match": "name"})
    return _ok("files.search", {"query": query, "count": len(names), "results": names, "match": "name"})


def file_read_action(turn: dict[str, object]) -> dict[str, object]:
    """Read one file, but only from inside the folders he approved."""
    reference = str(turn.get("tool_argument") or "").strip() or str(turn.get("text") or "").strip()
    if not reference:
        return _refused("files.read", "invalid_argument", "Which file?")
    resolved = _resolve_approved_file(reference)
    if resolved is None:
        audit.record("file_read_refused", {"reason": "outside_approved_roots", "name": Path(reference).name[:120]})
        return _refused(
            "files.read",
            "not_found",
            "No approved folder holds that file.",
            {
                "reference": reference[:200],
                "roots": [str(root.get("label") or "") for root in _approved_roots()][:8],
            },
        )
    root_id, relative = resolved
    try:
        item = file_intelligence.read_file(root_id, relative)
    except FileNotFoundError:
        return _refused("files.read", "not_found", "The file was not found.", {"reference": reference[:200]})
    except PermissionError as exc:
        audit.record("file_read_refused", {"reason": "not_allowed", "file_name": Path(relative).name[:120]})
        return _refused("files.read", "not_allowed", str(exc)[:200])
    except (ValueError, FileIntelligenceError) as exc:
        return _refused("files.read", "unsupported", str(exc)[:200], {"reference": reference[:200]})
    audit.record("file_intelligence_read", {"root_id": root_id, "file_name": Path(relative).name})
    content = str(item.get("content") or "")
    return _ok(
        "files.read",
        {
            "name": str(item.get("name") or ""),
            "relative_path": str(item.get("relative_path") or ""),
            "root_label": str(item.get("root_label") or ""),
            "format": str((item.get("metadata") or {}).get("format") or ""),
            "size_bytes": (item.get("metadata") or {}).get("size_bytes"),
            "content": content[:FILE_READ_PREVIEW],
            "chars": len(content),
            "truncated": bool(item.get("truncated")) or len(content) > FILE_READ_PREVIEW,
            "read_only": True,
        },
    )


# -- the screen and the window in front -------------------------------------
def screen_capture_action(turn: dict[str, object]) -> dict[str, object]:
    """Take one screenshot and hand it back in the reply; nothing is written to disk."""
    try:
        image, dimensions = capture_screen_png()
    except ScreenCaptureError as exc:
        audit.record("screen_capture_failed", {"reason": str(exc)[:160]})
        return _failed("screen.capture", "capture_unavailable", str(exc)[:200])
    audit.record("screen_captured", {"width": dimensions["width"], "height": dimensions["height"], "saved": False})
    return _ok(
        "screen.capture",
        {
            "width": dimensions["width"],
            "height": dimensions["height"],
            "saved": False,
            "image_base64": base64.b64encode(image).decode("ascii"),
        },
    )


def screen_analyze_action(turn: dict[str, object]) -> dict[str, object]:
    """Screenshot, then describe it with the local vision model."""
    question = str(turn.get("tool_argument") or "").strip() or str(turn.get("text") or "").strip()
    try:
        image, dimensions = capture_screen_png()
    except ScreenCaptureError as exc:
        audit.record("screen_capture_failed", {"reason": str(exc)[:160]})
        return _failed("screen.inspect", "capture_unavailable", str(exc)[:200])
    try:
        result = vision.analyze(base64.b64encode(image).decode("ascii"), question)
    except ValueError as exc:
        return _refused("screen.inspect", "invalid_question", str(exc)[:200], {"dimensions": dimensions})
    except VisionUnavailable as exc:
        audit.record("screen_analysis_failed", {"model": vision.model, "reason": str(exc)[:180]})
        return _failed(
            "screen.inspect",
            "vision_unavailable",
            str(exc)[:200],
            {"model": vision.model, "dimensions": dimensions},
        )
    audit.record(
        "screen_analyzed",
        {
            "model": vision.model,
            "question_chars": len(question),
            "image_width": result["dimensions"]["width"],
            "image_height": result["dimensions"]["height"],
            "local_only": True,
        },
    )
    return _ok(
        "screen.inspect",
        {
            "analysis": str(result.get("analysis") or ""),
            "model": str(result.get("model") or vision.model),
            "dimensions": result.get("dimensions") or dimensions,
            "question": question,
            "local_only": True,
            "read_only": True,
        },
    )


def screen_elements_action(turn: dict[str, object]) -> dict[str, object]:
    """Read the controls of the window in front, read-only, never clicking."""
    try:
        result = inspect_foreground_window(limit=SCREEN_ELEMENTS_LIMIT)
    except UIInspectionError as exc:
        audit.record("screen_ui_inspection_failed", {"reason": str(exc)[:160]})
        return _failed("screen.inspect", "inspection_unavailable", str(exc)[:200])
    window = dict(result.get("window") or {})
    audit.record(
        "screen_ui_inspected",
        {
            "process_id": window.get("process_id"),
            "control_count": result.get("count"),
            "read_only": True,
        },
    )
    names = [
        str(control.get("name") or "")
        for control in (result.get("controls") or [])
        if str(control.get("name") or "").strip()
    ]
    return _ok(
        "screen.inspect",
        {
            "window_title": str(window.get("title") or ""),
            "process_id": window.get("process_id"),
            "count": int(result.get("count") or 0),
            "names": names[:SCREEN_ELEMENT_NAMES],
            "read_only": True,
            "values_excluded": True,
        },
    )


# -- the terminal allowlist -------------------------------------------------
def terminal_action(turn: dict[str, object], *, confirmed: bool = False) -> dict[str, object]:
    """One allowlisted diagnostic, through the preview token the panel also uses.

    The terminal layer runs nothing without a preview and an explicit yes, so chat
    does the same: the first call creates the preview and reports the exact command,
    and only the confirmed call executes it. The allowlist is fixed in code, so the
    model chooses among nine known actions and cannot pass a command of its own.
    """
    action = str(turn.get("tool_argument") or "").strip() or str(turn.get("text") or "").strip()
    allowed = [str(item.get("action") or "") for item in terminal.actions()]
    if not action:
        return _refused("terminal.diagnostic", "invalid_argument", "Which action?", {"allowed": allowed[:9]})
    if not is_terminal_action_allowed(action):
        audit.record("terminal_action_refused", {"action": action[:64]})
        return _refused("terminal.diagnostic", "not_allowed", "That action is not in the allowlist.", {"allowed": allowed[:9]})
    try:
        preview = terminal.preview(action)
    except (ValueError, RuntimeError) as exc:
        return _failed("terminal.diagnostic", "preview_unavailable", str(exc)[:200], {"action": action})
    audit.record(
        "terminal_preview_created",
        {"action": action, "preview_suffix": preview["preview_id"][-8:], "spoken": True},
    )
    if not confirmed:
        return {
            "status": "confirmation_required",
            "action": "terminal.diagnostic",
            "reason": "",
            "message": "",
            "detail": {
                "action": action,
                "title": str(preview.get("title") or ""),
                "description": str(preview.get("description") or ""),
                "command_preview": str(preview.get("command_preview") or ""),
                "category": str(preview.get("category") or ""),
                "preview_id": str(preview.get("preview_id") or ""),
                "expires_in_seconds": int(preview.get("expires_in_seconds") or 0),
            },
        }
    return _run_terminal_preview(str(preview["preview_id"]), action)


def _run_terminal_preview(preview_id: str, action: str) -> dict[str, object]:
    """Spend one preview token: the same single-use call the panel route makes."""
    try:
        result = terminal.execute_preview(preview_id, confirmed=True)
    except PermissionError as exc:
        audit.record("terminal_execution_denied", {"action": action})
        return _refused("terminal.diagnostic", "expired", str(exc)[:200], {"action": action})
    except (ValueError, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        audit.record("terminal_action_failed", {"action": action, "reason": str(exc)[:160]})
        return _failed("terminal.diagnostic", "failed", str(exc)[:200], {"action": action})
    audit.record(
        "terminal_action_completed",
        {"action": action, "exit_code": result["exit_code"], "kind": result["kind"]},
    )
    return _ok("terminal.diagnostic", result)


# --------------------------------------------------------------------------- registry
# The list the model may choose from is ``ToolName`` in
# ``jarvis.intelligence.assistant``. This is the list that answers it: one row per
# tool, pointing at the function that runs it. The completeness test in
# tests/test_tool_wiring.py walks the first and fails when the second is missing a
# row, so a tool cannot be advertised without a handler again.


def _route_to(runner: Callable[[str, dict[str, object]], dict[str, object]], tool: str):
    """One registry row for a tool another dispatcher already runs by name."""

    def handler(turn: dict[str, object]) -> dict[str, object]:
        return runner(tool, turn)

    return handler


def list_apps_action() -> dict[str, object]:
    available = app_launcher.list_apps()
    return {"status": "completed", "tool": "list_apps", "apps": available, "count": len(available)}


INTELLIGENCE_TOOL_HANDLERS: dict[str, Callable[[dict[str, object]], dict[str, object]]] = {
    "web_search": web_search_action,
    "web_research": web_research_action,
    "file_search": file_search_action,
    "file_read": file_read_action,
    "screen_capture": screen_capture_action,
    "screen_analyze": screen_analyze_action,
    "screen_elements": screen_elements_action,
}

TOOL_HANDLERS: dict[str, Callable[[dict[str, object]], dict[str, object]]] = {
    "open_app": lambda turn: open_app_action(str(turn.get("tool_argument") or "")),
    "list_apps": lambda turn: list_apps_action(),
    "terminal_action": lambda turn: terminal_action(turn, confirmed=bool(turn.get("confirmed"))),
    # The web, file and screen tools each have their own function, so a reader can
    # follow a tool from its name straight to the code that runs it.
    **INTELLIGENCE_TOOL_HANDLERS,
    **{name: _route_to(run_desktop_tool, name) for name in DESKTOP_TOOL_ROUTES},
    **{name: _route_to(run_input_tool, name) for name in TOOL_ACTIONS},
    **{
        name: _route_to(run_extra_tool, name)
        for name in EXTRA_TOOL_ROUTES
        if name not in INTELLIGENCE_TOOL_HANDLERS
    },
}

# The chat tools whose permission tier is confirm: each one runs as a one-step
# plan, so the loop stops and asks once and his yes resumes it, instead of a second
# confirmation mechanism that could disagree with the first. Read from the
# boundary rather than listed here, so moving a tool's tier moves it in and out of
# this path on its own. Nothing is in it today: a WhatsApp send and a routine save
# or delete are auto tier, and terminal_action has its own preview token and its
# own branch below.
CONFIRM_TIER_TOOLS = frozenset(
    name
    for name in TOOL_HANDLERS
    if name != "terminal_action" and tier_for(permission_action(name)) is ActionTier.CONFIRM
)


# --------------------------------------------------------------------------- replies
def create_3d_scene_action(text: str) -> dict[str, object]:
    """His sentence in, a saved scene file out. The studio opens it by name."""
    prompt = " ".join(str(text or "").split())
    if not prompt:
        return {"status": "refused", "action": "create_3d_scene", "reason": "invalid_argument",
                "message": "قولي الموديل بتاع إيه.", "detail": {}}
    try:
        created = studio.create_from_text(prompt)
    except (ValueError, OSError) as exc:
        audit.record("model3d_failed", {"chars": len(prompt), "reason": str(exc)[:200]})
        return {"status": "failed", "action": "create_3d_scene", "reason": "build_failed",
                "message": str(exc)[:200], "detail": {}}
    if str(created.get("status")) != "created":
        return {"status": "failed", "action": "create_3d_scene", "reason": "empty",
                "message": str(created.get("message") or ""), "detail": {}}
    audit.record("model3d_created", {"kind": created.get("kind"), "parts": created.get("part_count"),
                                     "name": created.get("name")})
    return {"status": "ok", "action": "create_3d_scene", "reason": "", "message": "", "detail": created}


def describe_3d_scene(result: dict[str, object], *, arabic: bool = True) -> str:
    """The path, the part count, and the offer to open the studio on it."""
    detail = dict(result.get("detail") or {})
    if str(result.get("status")) != "ok":
        message = str(result.get("message") or "")
        return (f"مش قادر أعمل الموديل: {message}" if arabic else f"I could not build the model: {message}")
    name = str(detail.get("name") or "")
    title = str(detail.get("title") or name)
    parts = detail.get("part_count") or 0
    path = str(detail.get("path") or "")
    glb = str(detail.get("glb_path") or "")
    note = str(detail.get("note") or "")
    if arabic:
        lines = [f"عملت الموديل «{title}» — {parts} جزء.", f"الملف: {path}"]
        if glb:
            lines.append(f"ونسخة .glb: {glb}")
        if note:
            lines.append(note)
        lines.append("تحب أفتحه في الاستوديو؟")
        return "\n".join(lines)
    lines = [f'Built "{title}" - {parts} parts.', f"File: {path}"]
    if glb:
        lines.append(f"GLB: {glb}")
    if note:
        lines.append(note)
    lines.append("Want me to open it in the studio?")
    return "\n".join(lines)


def history_search_action(text: str, conversation_id: str = "") -> dict[str, object]:
    """Find what was said before, in this chat or in any of them."""
    words = " ".join(str(text or "").split())
    if not words:
        return {"status": "refused", "action": "history_search", "reason": "invalid_argument",
                "message": "What should I look for?", "detail": {}}
    rows = memory.search(words, 8)
    audit.record("history_search", {"terms": len(words.split()), "found": len(rows)})
    return {"status": "ok", "action": "history_search", "reason": "", "message": "",
            "detail": {"query": words, "count": len(rows), "messages": rows}}


def describe_history(result: dict[str, object], *, arabic: bool = True) -> str:
    detail = dict(result.get("detail") or {})
    rows = [row for row in (detail.get("messages") or []) if isinstance(row, dict)]
    if str(result.get("status")) != "ok":
        return str(result.get("message") or "مش قادر أدور في اللي فات." if arabic else "I cannot search the history.")
    if not rows:
        return (f"مفيش حاجة في اللي فات عن «{detail.get('query')}»." if arabic
                else f'Nothing earlier matches "{detail.get("query")}".')
    lines = [f"لقيت {len(rows)} حاجة في اللي فات:" if arabic else f"Found {len(rows)} earlier:"]
    for row in rows[:5]:
        who = "إنت" if row.get("role") == "user" else "أنا"
        when = str(row.get("created_at") or "")[:16].replace("T", " ")
        content = " ".join(str(row.get("content") or "").split())
        lines.append(f"- {when} — {who}: {content[:160]}")
    return "\n".join(lines)


def _is_video(item: object) -> bool:
    return isinstance(item, dict) and str(item.get("kind") or "") == "video"


def _result_lines(items: list[object], *, arabic: bool, limit: int = 4) -> list[str]:
    """Each hit on its own line: videos with their channel and length, pages with a URL.

    A video is a card in the app, so the line here carries the same facts the card
    shows - what it is called, who made it, how long it runs, where it plays.
    """
    lines: list[str] = []
    for index, item in enumerate(items[:limit], start=1):
        if not isinstance(item, dict):
            continue
        title = _clip(item.get("title"), 90)
        url = _clip(item.get("url"), 140)
        if _is_video(item):
            channel = _clip(item.get("channel"), 60)
            duration = _clip(item.get("duration"), 12)
            meta = "، ".join(piece for piece in (channel, duration) if piece)
            label = "فيديو" if arabic else "video"
            head = f"{index}) ▶ {title}"
            if meta:
                head += f" ({label}: {meta})"
            lines.append(head)
            lines.append(f"   {url}")
        else:
            lines.append(f"{index}) {title}: {url}")
    return lines


def describe_web_search(result: dict[str, object], *, arabic: bool = True) -> str:
    """What he hears after a web search: how many hits, and where they are."""
    status = str(result.get("status") or "")
    detail = dict(result.get("detail") or {})
    query = str(detail.get("query") or "")
    if status == "ok":
        results = list(detail.get("results") or [])
        if not results:
            return f"مفيش نتايج عن «{query}»." if arabic else f'No results for "{query}".'
        videos = [item for item in results if _is_video(item)]
        if videos:
            head = (
                f"لقيت {len(results)} نتيجة عن «{query}» منها {len(videos)} فيديو:"
                if arabic
                else f'Found {len(results)} results for "{query}", {len(videos)} of them videos:'
            )
        else:
            head = (
                f"لقيت {len(results)} نتيجة عن «{query}»:"
                if arabic
                else f'Found {len(results)} results for "{query}":'
            )
        lines = [head, *_result_lines(results, arabic=arabic, limit=4)]
        query_line = str(detail.get("query_line") or "")
        if query_line:
            lines.append(query_line)
        return "\n".join(lines)
    if status == "refused":
        return (
            "قولي أدور على إيه."
            if arabic
            else "Tell me what to search for."
        )
    return (
        f"مش قادر أدور على النت دلوقتي: {_clip(result.get('message'), 160)}"
        if arabic
        else f"I could not search the web: {_clip(result.get('message'), 160)}"
    )


def _suggestion_lines(suggestions: object, *, arabic: bool) -> list[str]:
    """What to do next, from the search that was just read.

    The ideas and the offer come from the same excerpts the answer came from, so
    they cannot carry a fact the sources did not. The offer is an offer: nothing
    runs until he says yes to it.
    """
    if not isinstance(suggestions, dict):
        return []
    summary = str(suggestions.get("summary") or "").strip()
    ideas = [str(idea).strip() for idea in (suggestions.get("ideas") or []) if str(idea).strip()]
    offer = str(suggestions.get("offer") or "").strip()
    thin = bool(suggestions.get("thin"))
    if not summary and not ideas and not offer:
        return []
    lines: list[str] = []
    if thin:
        lines.append("المصادر قليلة، واللي تحت مبني على اللي لقيتهم بس." if arabic else
                     "The sources are thin; what follows rests only on what was found.")
    if summary:
        lines.append(summary)
    if ideas:
        lines.append("أفكار وحلول:" if arabic else "Ideas and solutions:")
        lines.extend(f"- {idea}" for idea in ideas[:3])
    if offer:
        lines.append(("تحب " + offer) if arabic else ("Want me to " + offer))
    return lines


def describe_web_research(result: dict[str, object], *, arabic: bool = True) -> str:
    """What he hears after a research turn: the answer, then the sources."""
    status = str(result.get("status") or "")
    detail = dict(result.get("detail") or {})
    query = str(detail.get("query") or "")
    query_line = str(detail.get("query_line") or "")
    if status == "ok":
        if detail.get("model_unavailable"):
            # The summariser is down. The search still worked, so the results that
            # ARE about his question are shown, labelled, with their own line each -
            # never an unrelated link dressed up as an answer.
            model = str(detail.get("model") or "")
            results = list(detail.get("results") or [])
            head = (
                f"مش قادر ألخص المصادر دلوقتي"
                + (f" ({model})" if model else "")
                + f"، بس دي أقرب {len(results)} نتايج ليها علاقة بـ«{query}»:"
                if arabic
                else "I cannot write the summary right now"
                + (f" ({model})" if model else "")
                + f", but these {len(results)} results are about \"{query}\":"
            )
            lines = [head]
            for index, item in enumerate(results[:4], start=1):
                if _is_video(item):
                    lines.append(f"{index}) ▶ {_clip(item.get('title'), 90)}")
                    lines.append(f"   {_clip(item.get('url'), 140)}")
                    continue
                lines.append(f"{index}) {_clip(item.get('title'), 90)}")
                lines.append(f"   {_clip(item.get('url'), 140)}")
                snippet = _clip(item.get("snippet"), 160)
                if snippet:
                    lines.append(f"   {snippet}")
            if query_line:
                lines.append(query_line)
            return "\n".join(lines)
        answer = _clip(detail.get("answer"), 700)
        sources = list(detail.get("sources") or [])
        lines = [answer] if answer else []
        lines.extend(_suggestion_lines(detail.get("suggestions"), arabic=arabic))
        if sources:
            lines.append("المصادر:" if arabic else "Sources:")
            for item in sources[:4]:
                lines.append(f"[{item.get('id')}] {_clip(item.get('title'), 80)}: {_clip(item.get('url'), 120)}")
        if query_line:
            lines.append(query_line)
        return "\n".join(lines) if lines else ("مفيش إجابة واضحة." if arabic else "No clear answer.")
    if status == "refused":
        return "قولي السؤال اللي عايز أبحث عنه." if arabic else "Tell me the question to research."
    message = str(result.get("message") or "")
    if "relevant" in message.lower():
        # Nothing survived the relevance check. Say that, and offer to search again
        # differently - never a list of links that are not about his question.
        queries = list(detail.get("queries") or [])
        tail = ("\nبحثت بـ: " + " | ".join(queries)) if queries and arabic else ""
        if arabic:
            return f"مالقيتش حاجة ليها علاقة بـ«{query}». عايز أدور بصيغة تانية؟{tail}"
        return (
            f'I found nothing relevant to "{query}". Want me to search differently?'
            + (("\nSearched: " + " | ".join(queries)) if queries else "")
        )
    return (
        f"مش قادر أبحث دلوقتي: {_clip(message, 160)}"
        if arabic
        else f"I could not research that: {_clip(message, 160)}"
    )


def describe_file_search(result: dict[str, object], *, arabic: bool = True) -> str:
    """What he hears after a file search: how many, and which ones."""
    status = str(result.get("status") or "")
    reason = str(result.get("reason") or "")
    detail = dict(result.get("detail") or {})
    query = str(detail.get("query") or "")
    if status == "ok":
        results = list(detail.get("results") or [])
        if not results:
            return (
                f"مفيش ملف اسمه أو محتواه فيه «{query}» في الفولدرات المصرح بيها."
                if arabic
                else f'No file with "{query}" in its name or its text in the approved folders.'
            )
        head = (
            f"لقيت {len(results)} ملف عن «{query}»:"
            if arabic
            else f'Found {len(results)} files for "{query}":'
        )
        lines = [head]
        for item in results[:4]:
            line = f"- «{_clip(item.get('name'), 70)}»"
            size = item.get("size_bytes")
            if size:
                line += f" ({_size_kb(size)})"
            where = str(item.get("root_label") or "")
            if where:
                line += f" في {where}" if arabic else f" in {where}"
            excerpt = _clip(item.get("excerpt"), 90)
            if excerpt:
                line += f": {excerpt}"
            lines.append(line)
        return "\n".join(lines)
    if status == "refused":
        if reason == "invalid_argument":
            return (
                "محتاج حرفين على الأقل من الاسم أو من الكلام اللي جوه الملف."
                if arabic
                else "Give me at least two characters of the name or of the text inside the file."
            )
        if reason == "no_folders":
            return (
                "مفيش فولدرات مصرح بيها للدوران فيها. ضيف فولدر من إعدادات الملفات الأول."
                if arabic
                else "No approved folders to search. Add one in the file settings first."
            )
        return "مش هقدر أدور في الفولدرات دي." if arabic else "I cannot search those folders."
    return "مش عارف أقول إيه حصل." if arabic else "I cannot say what happened."


def describe_file_read(result: dict[str, object], *, arabic: bool = True) -> str:
    """What he hears after reading a file: its first lines, and that there is more."""
    status = str(result.get("status") or "")
    reason = str(result.get("reason") or "")
    detail = dict(result.get("detail") or {})
    if status == "ok":
        name = str(detail.get("name") or "")
        content = str(detail.get("content") or "").strip()
        more = bool(detail.get("truncated"))
        if not content:
            return (
                f"«{name}» فاضي، مفيش نص فيه."
                if arabic
                else f'"{name}" is empty; there is no text in it.'
            )
        head = f"«{name}»: {content}" if arabic else f'"{name}": {content}'
        return head + ("… وفيه باقي." if arabic else "… and there is more.")
    if status == "refused":
        if reason == "not_found":
            roots = "، ".join(str(item) for item in (detail.get("roots") or [])[:5])
            if arabic:
                return (
                    f"مش لاقي الملف ده في الفولدرات المصرح بيها: {roots}."
                    if roots
                    else "مش لاقي الملف ده في الفولدرات المصرح بيها."
                )
            return (
                f"That file is not in the approved folders: {roots}."
                if roots
                else "That file is not in the approved folders."
            )
        if reason == "not_allowed":
            return (
                "الملف ده محمي من القراءة (كلمات سر أو مفاتيح أو إعدادات)."
                if arabic
                else "That file is protected from reading (passwords, keys or settings)."
            )
        if reason == "unsupported":
            return (
                f"نوع الملف ده مش من الأنواع اللي بقراها: {_clip(result.get('message'), 120)}"
                if arabic
                else f"I cannot read that file type: {_clip(result.get('message'), 120)}"
            )
        return "محتاج أعرف اسم الملف أو مساره." if arabic else "I need the file's name or path."
    return "مش عارف أقول إيه حصل." if arabic else "I cannot say what happened."


def describe_screen_tool(tool: str, result: dict[str, object], *, arabic: bool = True) -> str:
    """What he hears after a screenshot, a description, or a window reading."""
    status = str(result.get("status") or "")
    reason = str(result.get("reason") or "")
    detail = dict(result.get("detail") or {})
    message = _clip(result.get("message"), 180)
    if status == "ok":
        if tool == "screen_capture":
            width = detail.get("width")
            height = detail.get("height")
            return (
                f"خدت سكرين شوت للشاشة ({width}×{height})."
                if arabic
                else f"Took a screenshot ({width}×{height})."
            )
        if tool == "screen_analyze":
            analysis = _clip(detail.get("analysis"), 700)
            return (
                f"الشاشة فيها: {analysis}"
                if arabic
                else f"On screen: {analysis}"
            )
        title = str(detail.get("window_title") or "")
        count = int(detail.get("count") or 0)
        names = [str(name) for name in (detail.get("names") or [])[:SCREEN_ELEMENT_NAMES]]
        joined = "، ".join(f"«{name}»" for name in names) if arabic else ", ".join(f'"{name}"' for name in names)
        if arabic:
            counted = "عنصر واحد" if count == 1 else "عنصرين" if count == 2 else f"{count} عنصر"
            head = f"النافذة اللي قدام «{title}» فيها {counted}." if title else f"النافذة اللي قدام فيها {counted}."
            return head + (f" منهم: {joined}." if joined else "")
        head = f'The window in front ("{title}") has {count} controls.' if title else f"The window in front has {count} controls."
        return head + (f" Some of them: {joined}." if joined else "")
    if status == "failed":
        if reason == "vision_unavailable":
            model = str(detail.get("model") or "moondream")
            return (
                f"مش قادر أوصف الشاشة: الموديل البصري «{model}» مش متاح على الجهاز. "
                f"السكرين شوت نفسه شغال، وقراءة عناصر النافذة شغالة. لو عايز الوصف نزّل الموديل: ollama pull {model}"
                if arabic
                else f"I cannot describe the screen: the vision model \"{model}\" is not available. "
                f"The screenshot itself works, and reading the window's controls works. "
                f"To get the description, pull the model: ollama pull {model}"
            )
        if reason == "capture_unavailable":
            return (
                f"مش قادر آخد سكرين شوت: {message}"
                if arabic
                else f"I could not take a screenshot: {message}"
            )
        return (
            f"مش قادر أقرا النافذة اللي قدام: {message}"
            if arabic
            else f"I could not read the window in front: {message}"
        )
    if status == "refused":
        return (
            f"مش هعمل ده: {message}"
            if arabic
            else f"I will not do that: {message}"
        )
    return "مش عارف أقول إيه حصل." if arabic else "I cannot say what happened."


def describe_terminal(result: dict[str, object], *, arabic: bool = True) -> str:
    """What he hears before and after an allowlisted terminal action."""
    status = str(result.get("status") or "")
    reason = str(result.get("reason") or "")
    detail = dict(result.get("detail") or {})
    action = str(detail.get("action") or "")
    label_ar, label_en = TERMINAL_LABELS.get(action, (action, action))

    if status == "confirmation_required":
        command = str(detail.get("command_preview") or "")
        if arabic:
            line = f"هشغل «{label_ar}»"
            line += f": {command}" if command else ""
            return line + ". قول «أيوه» وأنا أنفذها."
        line = f"I will run {label_en}"
        line += f": {command}" if command else ""
        return line + '. Say "yes" and I will run it.'

    if status == "ok":
        kind = str(detail.get("kind") or "")
        if kind == "application":
            return (
                f"فتحت {label_ar}."
                if arabic
                else f"Opened {label_en}."
            )
        output = _clip(detail.get("stdout"), 300) or _clip(detail.get("stderr"), 300)
        if arabic:
            return f"«{label_ar}»: {output}" if output else f"«{label_ar}» خلص من غير أي مخرجات."
        line = f"{label_en}: {output}" if output else f"{label_en}: finished with no output."
        return line[0].upper() + line[1:]

    if status == "refused":
        if reason == "expired":
            return (
                "التأكيد ده انتهى. اطلب الأمر تاني وأنا أوريك بالظبط هشغل إيه."
                if arabic
                else "That confirmation expired. Ask again and I will show you exactly what would run."
            )
        if reason == "not_allowed":
            allowed = "، ".join(str(item) for item in (detail.get("allowed") or [])[:6])
            if arabic:
                return (
                    f"الأمر ده مش في القائمة المسموحة. المسموح: {allowed}."
                    if allowed
                    else "الأمر ده مش في القائمة المسموحة."
                )
            return (
                f"That action is not in the allowlist. Allowed: {allowed}."
                if allowed
                else "That action is not in the allowlist."
            )
        return "قولي أنهي أمر من القائمة المسموحة." if arabic else "Tell me which allowlisted action."

    if status == "cancelled":
        return "تمام، مش هشغله." if arabic else "Okay, I will not run it."

    if status == "failed":
        return (
            f"حاولت أشغل «{label_ar}» بس ما نجحش: {_clip(result.get('message'), 160)}"
            if arabic
            else f"I tried to run {label_en}, but it failed: {_clip(result.get('message'), 160)}"
        )
    return "مش عارف أقول إيه حصل." if arabic else "I cannot say what happened."


def describe_preference(result: dict[str, object], *, arabic: bool = True) -> str:
    """One sentence after saving a standing instruction, written by code."""
    detail = result.get("detail") if isinstance(result.get("detail"), dict) else {}
    detail = dict(detail or {})
    status = str(result.get("status") or "")
    value = str(detail.get("value") or "").strip()
    if status == "ok":
        if arabic:
            return f"حفظتها: «{value}». هفضل ماشي عليها من دلوقتي."
        return f'Saved it: "{value}". I will keep to it from now on.'
    if status == "failed":
        if arabic:
            return "حاولت أحفظ الكلام ده بس الملف ما اتكتبش. جرب تاني."
        return "I tried to save that, but the file was not written. Try again."
    if arabic:
        return "مفيش كلام أحفظه."
    return "There is nothing to save."


def describe_extra(tool: str, result: dict[str, object], *, arabic: bool = True) -> str:
    """One sentence for one of the later tools, written by code, not the model."""
    if tool in SCREEN_TOOL_ACTIONS:
        return describe_control_action(result, arabic=arabic)
    if tool.startswith("clipboard"):
        return describe_clipboard(result, arabic=arabic)
    if tool == "file_find":
        return describe_file_find(result, arabic=arabic)
    if tool.startswith("routine"):
        return describe_routine(result, arabic=arabic)
    if tool in REMINDER_TOOLS:
        return describe_reminder(result, arabic=arabic)
    if tool in {"web_open", "web_page_read"}:
        return describe_page_action(result, arabic=arabic)
    if tool == "web_search":
        return describe_web_search(result, arabic=arabic)
    if tool == "web_research":
        return describe_web_research(result, arabic=arabic)
    if tool == "file_search":
        return describe_file_search(result, arabic=arabic)
    if tool == "file_read":
        return describe_file_read(result, arabic=arabic)
    if tool in {"screen_capture", "screen_analyze", "screen_elements"}:
        return describe_screen_tool(tool, result, arabic=arabic)
    if tool == "terminal_action":
        return describe_terminal(result, arabic=arabic)
    if tool == "remember_preference":
        return describe_preference(result, arabic=arabic)
    if tool in DOCUMENT_TOOLS:
        return documents.describe(result, arabic=arabic)
    if tool in MAIL_TOOLS:
        return describe_mail(result, arabic=arabic)
    if tool == "browser_session":
        return browser_session.describe(result, arabic=arabic)
    if tool == "history_search":
        return describe_history(result, arabic=arabic)
    if tool == "create_3d_scene":
        return describe_3d_scene(result, arabic=arabic)
    if tool == "ui_control":
        detail = dict(result.get("detail") or {})
        if str(result.get("status")) != "ok":
            return str(result.get("message") or "")
        return str(detail.get("line_ar" if arabic else "line_en") or ("تم." if arabic else "Done."))
    if tool in SYSTEM_TOOLS:
        return describe_system(tool, result, arabic=arabic)
    if tool in tv_service.TV_TOOLS:
        return describe_tv.describe(result, arabic=arabic)
    if tool in phone_service.PHONE_TOOLS:
        return describe_phone.describe(result, arabic=arabic)
    return "تم." if arabic else "Done."


def _extra_answer(tool: str, turn: dict[str, object], message: str, conversation_id: str) -> dict[str, object]:
    """Shape one of the later tools' results like every other chat answer."""
    # A reminder remembers the conversation it was set in, so its line lands in that
    # chat's history when it fires; every other tool ignores the extra argument.
    if tool in DOCUMENT_TOOLS:
        return _document_answer(
            run_extra_tool(tool, turn, conversation_id), tool, message, conversation_id
        )
    result = run_extra_tool(tool, turn, conversation_id)
    reply = describe_extra(tool, result, arabic=is_arabic(message))
    memory.add(conversation_id, "assistant", reply)
    status = str(result.get("status") or "")
    action = {
        "status": status,
        "tool": tool,
        "reason": str(result.get("reason") or ""),
        "window_title": str(result.get("window_title") or ""),
        "detail": result.get("detail"),
    }
    audit.record(
        "chat_response",
        {
            "model": str(getattr(llm, "answered_by", "") or llm.model),
            "configured_model": llm.model,
            "chars": len(reply),
            "tool": tool,
            "status": status,
            "executed": status == "ok",
        },
    )
    answer = {
        "reply": reply,
        "status": "ok",
        "tool_request": {"tool": tool, "argument": str(turn.get("tool_argument") or "")},
        "action": action,
        "executed": status == "ok",
        **_provider_fields(),
    }
    # A search asked for in the chat is a set of results, not only a sentence: the
    # deck draws the same cards the Web Intelligence panel draws, so they ride at
    # the top of the answer instead of being left inside the tool detail where the
    # page cannot see them. Nothing is added when a tool returns no results.
    detail = result.get("detail")
    if isinstance(detail, dict):
        results = detail.get("results")
        if isinstance(results, list) and results:
            answer["results"] = results
            answer["videos"] = detail.get("videos") or []
            answer["web"] = {
                "query": str(detail.get("query") or turn.get("tool_argument") or ""),
                "count": len(results),
                "read_only": True,
            }
    return answer


def _reading_line(reading: dict[str, object], arabic: bool) -> str:
    """One reading, in his language, or the reason there is none."""
    name = str(reading.get("name") or "")
    if not reading.get("ok"):
        reason = str(reading.get("reason") or "")
        if arabic:
            return f"{_SYSTEM_AR.get(name, name)}: مش متاح — {reason}"
        return f"{name}: not available - {reason}"
    value = reading.get("value")
    detail = reading.get("detail") or {}
    if name == "battery":
        charging = bool((detail or {}).get("charging"))
        if arabic:
            return f"البطارية {value}% و{'بتشحن' if charging else 'مش بتشحن'}"
        return f"Battery {value}%, {'charging' if charging else 'on battery'}"
    if name == "wifi":
        if value is None:
            return "مش متصل بأي واي فاي" if arabic else "Not connected to Wi-Fi"
        signal = (detail or {}).get("signal")
        if arabic:
            return f"متصل بـ {value}" + (f"، الإشارة {signal}%" if signal is not None else "")
        return f"Connected to {value}" + (f", signal {signal}%" if signal is not None else "")
    if name == "bluetooth":
        if arabic:
            return "البلوتوث شغال" if value else "البلوتوث مقفول"
        return "Bluetooth is on" if value else "Bluetooth is off"
    if name == "volume":
        muted = bool((detail or {}).get("muted"))
        if arabic:
            return f"الصوت {value}%" + (" (مكتوم)" if muted else "")
        return f"Volume {value}%" + (" (muted)" if muted else "")
    if name == "brightness":
        return f"السطوع {value}%" if arabic else f"Brightness {value}%"
    if name == "disks":
        rows = value if isinstance(value, list) else []
        parts = [
            f"{row.get('drive')}: فاضي {row.get('free_gb')} من {row.get('total_gb')} جيجا"
            if arabic else f"{row.get('drive')}: {row.get('free_gb')} of {row.get('total_gb')} GB free"
            for row in rows[:4]
        ]
        return "؛ ".join(parts) if arabic else "; ".join(parts)
    if name == "processes":
        rows = value if isinstance(value, list) else []
        parts = [f"{row.get('name')} {row.get('memory_mb')} ميجا" if arabic else
                 f"{row.get('name')} {row.get('memory_mb')} MB" for row in rows[:5]]
        return "أكتر البرامج في الذاكرة: " + "، ".join(parts) if arabic else "Top memory: " + ", ".join(parts)
    if name == "uptime":
        hours = (detail or {}).get("hours")
        return f"شغال من {hours} ساعة" if arabic else f"Up {hours} hours"
    if name == "user":
        return f"المستخدم {value}" if arabic else f"User {value}"
    if name == "resolution":
        return f"الشاشة {value}" if arabic else f"Screen {value}"
    if name == "camera":
        return f"الكاميرا موجودة ({value})" if arabic else f"Camera present ({value})"
    return f"{name}: {value}"


_SYSTEM_AR = {
    "battery": "البطارية",
    "wifi": "الواي فاي",
    "bluetooth": "البلوتوث",
    "volume": "الصوت",
    "brightness": "السطوع",
    "disks": "المساحة",
    "processes": "البرامج",
    "uptime": "مدة التشغيل",
    "user": "المستخدم",
    "resolution": "الشاشة",
    "camera": "الكاميرا",
}

_SET_NAMES_AR = {
    "volume": "الصوت",
    "mute": "كتم الصوت",
    "brightness": "السطوع",
    "wifi": "الواي فاي",
    "bluetooth": "البلوتوث",
    "airplane": "وضع الطيران",
    "night_light": "الوضع الليلي",
    "lock": "قفل الشاشة",
    "media": "الموسيقى",
    "recycle_bin": "سلة المحذوفات",
    "screenshot": "سكرين شوت",
    "power": "الجهاز",
    "kill_process": "البرنامج",
}


def describe_system(tool: str, result: dict[str, object], *, arabic: bool = True) -> str:
    """One answer about the machine, written by code from what it actually read.

    A set action reports the value the machine reads back, never the value that was
    asked for, and a capability that cannot work here says why in one line.
    """
    status = str(result.get("status") or "")
    detail = result.get("detail") or {}
    if not isinstance(detail, dict):
        detail = {}

    if status != "ok":
        reason = str(result.get("message") or result.get("reason") or "")
        if not reason:
            return "مش عارف أعمل ده على الجهاز ده." if arabic else "I could not do that on this machine."
        # Windows' own messages are English; the thing it is about is named in his
        # language so he can tell at a glance what did not work.
        capability = str(detail.get("capability") or "")
        label = _SET_NAMES_AR.get(capability, "") if arabic else ""
        if label:
            return f"{label}: {reason}"
        return reason

    if tool == "system_status":
        readings = detail.get("readings") or []
        lines_out = [_reading_line(reading, arabic) for reading in readings if isinstance(reading, dict)]
        if not lines_out:
            return "مفيش قراءات." if arabic else "No readings."
        return "\n".join(lines_out)

    capability = str(detail.get("capability") or "")
    actual = detail.get("actual")
    name = _SET_NAMES_AR.get(capability, capability) if arabic else capability.replace("_", " ")
    if capability == "screenshot":
        if arabic:
            return f"خدت سكرين شوت وحفظته: {actual}"
        return f"Took a screenshot: {actual}"
    if capability == "lock":
        return "قفلت الشاشة." if arabic else "Locked the screen."
    if capability == "power":
        return ("تمام، الجهاز بيقفل." if arabic else "Shutting the machine down.") if actual == "shutdown" else (
            f"تمام، {actual}." if arabic else f"On it: {actual}."
        )
    if capability == "kill_process":
        return f"قفلت {actual}." if arabic else f"Stopped {actual}."
    if capability == "media":
        return f"بعت أمر {actual} للمشغل." if arabic else f"Sent {actual} to the player."
    if capability in {"volume", "brightness"}:
        return f"{name} بقى {actual}%." if arabic else f"{name.capitalize()} is now {actual}%."
    if capability in {"wifi", "bluetooth", "airplane", "mute"}:
        on = bool(actual)
        if arabic:
            return f"{name} بقى {'شغال' if on else 'مقفول'}."
        return f"{name} is now {'on' if on else 'off'}."
    if capability == "recycle_bin":
        return "فضيت سلة المحذوفات." if arabic else "Emptied the recycle bin."
    return f"تم: {name}." if arabic else f"Done: {name}."


def _document_answer(
    result: dict[str, object],
    tool: str,
    message: str,
    conversation_id: str,
) -> dict[str, object]:
    """Say what was made, and keep the one thing he may want next within reach.

    A ``needs_detail`` result is the request coming back with the structure it would
    use; it is remembered, so his next "اعمله" builds exactly those headings. A file
    that was built is remembered too, so "أفتحه" opens that file and not a guess.
    """
    arabic = is_arabic(message)
    reply = documents.describe(result, arabic=arabic)
    status = str(result.get("status") or "")
    kind = str(result.get("kind") or "")

    if status == "needs_detail" and result.get("outline") is not None:
        pending_documents.remember(
            conversation_id,
            documents.Pending(mode="create", kind=kind, outline=result["outline"]),  # type: ignore[arg-type]
        )
    elif status == "ok":
        pending_documents.remember(
            conversation_id,
            documents.Pending(mode="open", kind=kind, path=str(result.get("path") or "")),
        )

    memory.add(conversation_id, "assistant", reply)
    audit.record(
        "chat_document",
        {
            "kind": kind,
            "status": status,
            "count": int(result.get("count") or 0),
            "path": str(result.get("path") or ""),
            "tool": tool,
        },
    )
    return {
        "reply": reply,
        "status": "ok",
        "tool_request": {"tool": tool, "argument": ""},
        "action": {
            "status": status,
            "tool": tool,
            "kind": kind,
            "path": str(result.get("path") or ""),
            "detail": result.get("detail"),
        },
        "executed": status == "ok",
        **_provider_fields(),
    }


def _finish_document(
    pending: "documents.Pending",
    message: str,
    conversation_id: str,
) -> dict[str, object]:
    """His yes to a document: build the structure he approved, or open the file."""
    arabic = is_arabic(message)
    if pending.mode == "open" and pending.path:
        result = documents.open_path(pending.path)
        status = str(result.get("status") or "")
        path = str(result.get("path") or pending.path)
        if status == "ok":
            reply = f"فتحته: {path}" if arabic else f"Opened it: {path}"
        elif arabic:
            reply = f"حاولت أفتحه بس ماقدرتش: {path}"
        else:
            reply = f"I tried to open it but could not: {path}"
        memory.add(conversation_id, "assistant", reply)
        audit.record("document_opened", {"status": status, "path": path})
        return {
            "reply": reply,
            "status": "ok",
            "tool_request": {"tool": "create_" + (pending.kind or "document"), "argument": ""},
            "action": {"status": status, "tool": "documents.open", "path": path},
            "executed": status == "ok",
            **_provider_fields(),
        }

    tool = {"presentation": "create_presentation", "document": "create_document",
            "spreadsheet": "create_spreadsheet"}.get(pending.kind or "", "create_document")
    return _document_answer(documents.build_pending(pending), tool, message, conversation_id)


def _confirm_tier_turn(tool: str, turn: dict[str, object], message: str, conversation_id: str) -> dict[str, object]:
    """A confirm-tier single tool runs as a one-step plan, so his yes is the same yes.

    ``run_steps`` already knows how to pause a confirm-tier step, remember it for
    this conversation and resume it when the next message is a yes. Reusing it here
    means a routine is saved through exactly the flow a paused plan uses, instead
    of a second confirmation mechanism that could disagree with the first.
    """
    run = run_steps(
        steps_from_turn(
            {
                "tool": tool,
                "tool_argument": str(turn.get("tool_argument") or ""),
                "chat": str(turn.get("chat") or ""),
                "text": str(turn.get("text") or ""),
            }
        ),
        dispatch_step,
        arabic=is_arabic(message),
        audit=audit.record,
    )
    return _plan_answer(run, message, conversation_id)


def _input_answer(result: dict[str, object], message: str, conversation_id: str) -> dict[str, object]:
    """Shape an input result like every other chat answer, in the language he used."""
    reply = describe_input(result, arabic=is_arabic(message))
    memory.add(conversation_id, "assistant", reply)
    status = str(result.get("status") or "")
    action = {
        "status": status,
        "tool": str(result.get("action") or ""),
        "reason": str(result.get("reason") or ""),
        "window_title": str(result.get("window_title") or ""),
        "detail": result.get("detail"),
    }
    audit.record(
        "chat_response",
        {
            "model": llm.model,
            "chars": len(reply),
            "tool": action["tool"],
            "status": status,
            "executed": status == "ok",
        },
    )
    return {
        "reply": reply,
        "status": "ok",
        "tool_request": {"tool": action["tool"], "argument": ""},
        "action": action,
        "executed": status == "ok",
        **_provider_fields(),
    }


def _finish_app_confirmation(conversation_id: str, preview_id: str, message: str) -> dict[str, object]:
    """Spend the app preview the user just said yes to."""
    try:
        result = app_launcher.execute(preview_id, confirmed=True)
    except PermissionError as exc:
        audit.record("app_open_confirm_denied", {"preview_suffix": preview_id[-8:], "reason": str(exc)[:140]})
        reply = describe_action({"status": "expired"}, message)
        memory.add(conversation_id, "assistant", reply)
        return _answer(reply, {"status": "expired", "tool": "open_app"})
    except AppLaunchError as exc:
        audit.record("app_open_failed", {"preview_suffix": preview_id[-8:], "reason": str(exc)[:160]})
        reply = describe_action({"status": "failed", "app": {"name": ""}}, message)
        memory.add(conversation_id, "assistant", reply)
        return _answer(reply, {"status": "failed", "tool": "open_app"})

    audit.record("app_opened", {"app": result["app"]["name"], "kind": result["app"]["kind"], "spoken": True})
    reply = describe_action(result, message)
    memory.add(conversation_id, "assistant", reply)
    return _answer(reply, result, executed=True)


def _terminal_answer(result: dict[str, object], message: str, conversation_id: str) -> dict[str, object]:
    """Shape a terminal result like every other chat answer, in the language he used."""
    reply = describe_terminal(result, arabic=is_arabic(message))
    memory.add(conversation_id, "assistant", reply)
    status = str(result.get("status") or "")
    detail = dict(result.get("detail") or {})
    action: dict[str, object] = {
        "status": status,
        "tool": "terminal_action",
        "reason": str(result.get("reason") or ""),
        "action_name": str(detail.get("action") or ""),
        "command_preview": str(detail.get("command_preview") or ""),
    }
    if status == "confirmation_required" and detail.get("preview_id"):
        # The interface can confirm the same preview chat is waiting on.
        action["preview_id"] = str(detail["preview_id"])
    audit.record(
        "chat_response",
        {
            "model": llm.model,
            "chars": len(reply),
            "tool": "terminal_action",
            "status": status,
            "executed": status == "ok",
        },
    )
    return {
        "reply": reply,
        "status": "ok",
        "tool_request": {"tool": "terminal_action", "argument": str(detail.get("action") or "")},
        "action": action,
        "executed": status == "ok",
        **_provider_fields(),
    }


def _terminal_turn(turn: dict[str, object], message: str, conversation_id: str) -> dict[str, object]:
    """One allowlisted command: show the exact command, and remember its token.

    The preview is side-effect free, so the reply can promise nothing that has not
    been checked: it names the action and the exact command line, and the token is
    kept for the one yes that follows. A "no" cancels the token.
    """
    result = terminal_action(turn, confirmed=False)
    preview_id = str((result.get("detail") or {}).get("preview_id") or "")
    if str(result.get("status") or "") == "confirmation_required" and preview_id:
        terminal_previews.remember(conversation_id, preview_id)
    return _terminal_answer(result, message, conversation_id)


def _finish_terminal_confirmation(conversation_id: str, preview_id: str, message: str) -> dict[str, object]:
    """His yes: spend the preview token, or say that it already expired."""
    try:
        action = terminal.pending_action(preview_id)
    except PermissionError:
        audit.record("terminal_confirm_expired", {"preview_suffix": preview_id[-8:]})
        return _terminal_answer(
            {"status": "refused", "action": "terminal.diagnostic", "reason": "expired", "detail": {}},
            message,
            conversation_id,
        )
    return _terminal_answer(_run_terminal_preview(preview_id, action), message, conversation_id)


def open_app_action(name: str, *, auto: bool = True) -> dict[str, object]:
    """Resolve an app name and open it, or report candidates / a miss.

    The permission boundary registers ``apps.open`` as AUTO ("run it now and say
    what you did"), so chat opens the app and reports it instead of asking first.
    The panel routes keep their own preview/confirm flow.
    """
    query = name.strip()
    if not query:
        return {"status": "not_found", "tool": "open_app", "query": "", "candidates": []}
    try:
        preview = app_launcher.preview(query)
    except AmbiguousAppError as exc:
        audit.record("app_open_ambiguous", {"query": query[:80], "candidate_count": len(exc.candidates)})
        return {"status": "ambiguous", "tool": "open_app", "query": query, "candidates": list(exc.candidates)}
    except AppNotFoundError:
        audit.record("app_open_not_found", {"query": query[:80]})
        return {"status": "not_found", "tool": "open_app", "query": query, "candidates": []}
    except AppLaunchError as exc:
        audit.record("app_open_preview_failed", {"query": query[:80], "reason": str(exc)[:160]})
        return {"status": "not_found", "tool": "open_app", "query": query, "candidates": []}
    audit.record(
        "app_open_preview_created",
        {"query": query[:80], "app": preview["app"]["name"], "preview_suffix": preview["preview_id"][-8:]},
    )
    if auto:
        try:
            result = app_launcher.execute(str(preview["preview_id"]), confirmed=True)
        except (PermissionError, AppLaunchError) as exc:
            audit.record("app_open_auto_failed", {"query": query[:80], "reason": str(exc)[:160]})
            return {"status": "failed", "tool": "open_app", "query": query, "app": preview.get("app", {})}
        audit.record(
            "app_opened",
            {"app": result["app"]["name"], "kind": result["app"]["kind"], "spoken": True, "auto": True},
        )
        _LAST_OPENED_APP["name"] = str((result.get("app") or {}).get("name") or "")
        return {"status": "launched", "tool": "open_app", "query": query, **result}
    return {"status": "confirmation_required", "tool": "open_app", **preview}


def dispatch_step(step: dict[str, object]) -> dict[str, object]:
    """Run one plan step through the same registry a single tool goes through.

    ``run_tool`` is the one place a tool name becomes a call: the launcher (auto
    tier, audited), the desktop controller for WhatsApp and the notifications (so
    a send goes through the same verified-chat gate and the same audit row as one
    typed in chat), the keyboard and mouse layer (with ``_LAST_OPENED_APP`` as the
    window, so typing lands in the app the previous step opened), and the web, file
    and screen services. A name no tool answers comes back ``not_executed``, which
    the loop reports instead of claiming it ran.
    """
    tool = str(step.get("tool") or "")
    return run_tool(tool, step)


# The routine runner plans a saved command with the same brain a chat message uses
# and runs the steps through the same dispatcher, so a routine has no path of its
# own into the machine. Wired here, after both exist.
routines.dispatch = dispatch_step
def plan_command(command: str) -> dict[str, object]:
    """Plan one saved command: the rule table first, the model for the rest.

    This is the plan-step entry point for a routine. A routine runs the same steps
    a chat message runs, so a command the router recognises is answered the same
    way it is in chat, without the model, and everything else goes to the model
    exactly as before.
    """
    routed = command_router.route(command)
    if routed is not None:
        audit.record("routine_router_hit", {"pattern": routed.pattern, "tools": routed.tools})
        return routed.turn()
    return assistant.respond(command)


routines.planner = plan_command
# A fired reminder is owed to him in the conversation, not only in a stream: the
# line goes into the memory the chat history is read from, and the same event is
# pushed to the page on GET /api/reminders/events, which speaks it through the
# voice route it already calls. JARVIS has no audio player of its own, and needs
# none: the page is the thing with speakers.
reminders.remember = lambda conversation_id, line: memory.add(conversation_id, "assistant", line)


def _plan_answer(run: StepRun, message: str, conversation_id: str) -> dict[str, object]:
    """Shape a plan run like every other chat answer, plus the step list.

    The reply is the loop's own summary of what ran; the model's ``reply`` is not
    used for a plan, because it cannot know which steps actually happened.
    """
    if run.paused is not None:
        pending_plans.remember(conversation_id, run.paused)
    reply = run.reply or describe_action({"status": "not_executed", "tool": "steps"}, message)
    # A step of one of the later tools answered in its own words (the list of
    # routines, the files it found, the sentence about the control it clicked).
    # For a plan that completed with exactly that one step, those words are the
    # whole answer and are better than the one-line summary.
    if run.status == "completed" and len(run.records) == 1:
        only = run.records[0]
        if only.tool in EXTRA_TOOL_ROUTES or only.tool in CONFIRM_TIER_TOOLS or only.tool == "terminal_action":
            reply = describe_extra(only.tool, dict(only.detail or {}), arabic=is_arabic(message)) or reply
    memory.add(conversation_id, "assistant", reply)
    audit.record(
        "chat_response",
        {
            "model": llm.model,
            "chars": len(reply),
            "tool": "steps",
            "plan_status": run.status,
            "steps": len(run.records),
            "executed": run.executed,
        },
    )
    return {
        "reply": reply,
        "status": "ok",
        "tool_request": {"tool": "steps", "argument": ""},
        "action": None,
        "executed": run.executed,
        # What the plan did, step by step, and where it stopped.
        "plan_status": run.status,
        "steps": run.public(),
        **_provider_fields(),
    }


def _resume_plan(paused: PausedPlan, message: str, conversation_id: str) -> dict[str, object]:
    """His yes: run the paused step and the steps after it, in order."""
    if state.assistant.has_pending_confirmation:
        # A plan pause never arms a message token, so one here belongs to something
        # else and would send without being the answer to this plan. Drop it.
        state.assistant.drop_pending()
        audit.record("chat_plan_dropped_stale_confirmation", {"conversation_id": conversation_id})
    run = run_steps(
        paused.steps,
        dispatch_step,
        arabic=is_arabic(message),
        audit=audit.record,
        confirmed={paused.steps[0].index},
        done=paused.done,
        total=paused.total,
    )
    return _plan_answer(run, message, conversation_id)


@app.post("/api/chat")
def chat(payload: ChatRequest) -> dict[str, object]:
    message = payload.message.strip()
    history = memory.recent(payload.conversation_id, limit=10)
    memory.add(payload.conversation_id, "user", message)
    audit.record("chat_message", {"chars": len(message), "conversation_id": payload.conversation_id})

    # One pending confirmation at a time, and the one that cannot be taken back wins:
    # a WhatsApp message that is armed and waiting for its single yes/no is settled first.
    if state.assistant.has_pending_confirmation:
        return _desktop_turn(message, payload.conversation_id)

    # A plan that stopped for his yes picks up where it left off: his yes runs the
    # paused step and the steps after it, a no drops the rest, anything else means
    # he moved on and the plan is dropped rather than resumed later by surprise.
    paused_plan = pending_plans.take(payload.conversation_id)
    if paused_plan is not None:
        if is_confirmation(message):
            return _resume_plan(paused_plan, message, payload.conversation_id)
        if is_cancellation(message):
            audit.record(
                "chat_plan_cancelled",
                {
                    "conversation_id": payload.conversation_id,
                    "step": paused_plan.steps[0].index,
                    "tool": paused_plan.steps[0].tool,
                },
            )
            reply = cancelled_reply(paused_plan, is_arabic(message))
            memory.add(payload.conversation_id, "assistant", reply)
            return {
                "reply": reply,
                "status": "ok",
                "tool_request": {"tool": "steps", "argument": ""},
                "action": None,
                "executed": False,
                "plan_status": "cancelled",
                "steps": [record.public() for record in paused_plan.done],
                **_provider_fields(),
            }
        audit.record(
            "chat_plan_replaced",
            {"conversation_id": payload.conversation_id, "step": paused_plan.steps[0].index},
        )

    # A spoken yes/no finishes an app preview that is already waiting, before the model is asked.
    pending_preview = app_previews.take(payload.conversation_id)
    if pending_preview is not None:
        if is_confirmation(message):
            return _finish_app_confirmation(payload.conversation_id, pending_preview, message)
        if is_cancellation(message):
            app_launcher.cancel(pending_preview)
            audit.record("app_open_preview_cancelled", {"preview_suffix": pending_preview[-8:], "spoken": True})
            reply = describe_action({"status": "cancelled"}, message)
            memory.add(payload.conversation_id, "assistant", reply)
            return _answer(reply, {"status": "cancelled", "tool": "open_app"})
        # Anything else replaces the waiting question.
        app_launcher.cancel(pending_preview)

    # The same for an allowlisted command he was shown: the exact command line is
    # waiting for his yes, and a no cancels the single-use token instead of running it.
    pending_terminal = terminal_previews.take(payload.conversation_id)
    if pending_terminal is not None:
        if is_confirmation(message):
            return _finish_terminal_confirmation(payload.conversation_id, pending_terminal, message)
        if is_cancellation(message):
            terminal.cancel_preview(pending_terminal)
            audit.record("terminal_preview_cancelled", {"preview_suffix": pending_terminal[-8:], "spoken": True})
            return _terminal_answer(
                {"status": "cancelled", "action": "terminal.diagnostic", "detail": {}},
                message,
                payload.conversation_id,
            )
        # Anything else replaces the waiting question.
        terminal.cancel_preview(pending_terminal)

    # A document waiting on one answer: his yes builds the structure we offered, or
    # opens the file we just made. A no drops it; anything else is a new request and
    # replaces it, so a stale "أفتحه؟" can never build or open the wrong file.
    pending_document = pending_documents.take(payload.conversation_id)
    if pending_document is not None:
        # "اعمله" and "علي طول" are his yes to the structure we offered, exactly as
        # the question asked him; a bare "أيوه" is the same answer.
        if is_confirmation(message) or accepts_offer(message):
            return _finish_document(pending_document, message, payload.conversation_id)
        if is_cancellation(message):
            audit.record("document_cancelled", {"kind": pending_document.kind, "mode": pending_document.mode})
            reply = "تمام، مش هعمله." if is_arabic(message) else "Okay, dropping it."
            memory.add(payload.conversation_id, "assistant", reply)
            return _answer(reply, {"status": "cancelled", "tool": "documents"})

    # His television and his phone, in his own sentences. The device word decides
    # before either parser is asked, so a sentence that names the phone can never be
    # answered by the TV parser just because it ran first. "افتح يوتيوب" names no
    # device and stays the laptop's; "افتح يوتيوب على التلفزيون" is the TV.
    device_choice = route_device(message)
    if device_choice == "ask":
        reply = which_device_question(is_arabic(message))
        memory.add(payload.conversation_id, "assistant", reply)
        audit.record("chat_device_intent", {"tool": "", "matched": "which_device"})
        return _answer(reply, {"status": "refused", "tool": "device",
                               "reason": "which_device", "detail": {}})
    if device_choice == "phone":
        device = phone_intents.parse(message)
    elif device_choice == "tv":
        device = tv_intents.parse(message)
    else:
        device = None
    if device is not None:
        audit.record(
            "chat_device_intent",
            {"tool": device.tool, "matched": device.matched, "argument": device.argument[:80]},
        )
        device_turn = device.turn()
        return learned_answer(
            _extra_answer(device.tool, device_turn, message, payload.conversation_id),
            message,
            device_turn,
            "device",
        )

    # Device commands the code can place itself ("افتح واتساب", "ابعت لأحمد: ...",
    # "مين بعتلي") never wait on the model, and never get mangled by it.
    if parse_intent(message).kind != intent_kinds.NONE:
        return _desktop_turn(message, payload.conversation_id)

    # "Open X" is answered directly, so the commonest request never waits on the model.
    quick_name = app_name_from_request(message)
    if quick_name:
        quick_action = open_app_action(quick_name)
        if quick_action.get("status") in {"launched", "failed", "confirmation_required", "ambiguous"}:
            if quick_action.get("status") == "confirmation_required":
                app_previews.remember(payload.conversation_id, str(quick_action["preview_id"]))
            reply = describe_action(quick_action, message)
            memory.add(payload.conversation_id, "assistant", reply)
            audit.record("chat_response", {"model": "direct", "chars": len(reply), "tool": "open_app"})
            return {
                "reply": reply,
                "status": "ok",
                "tool_request": {"tool": "open_app", "argument": quick_name},
                "action": quick_action,
                "executed": quick_action.get("status") == "launched",
                **_provider_fields(),
            }

    # The short commands he repeats ("افتح يوتيوب", "اكتب ...", "دوس على حفظ")
    # are placed here, in code, before the model is asked: on those the model picks
    # the wrong tool. The routed turn has the model's own shape, so it runs through
    # the branches below unchanged - the same permission tiers, the same previews,
    # the same audit rows - and anything the table does not clearly recognise is
    # left to the model, exactly as it was.
    routed = command_router.route(message)
    source = "router"
    if routed is not None:
        turn = routed.turn()
        audit.record(
            "chat_router_hit",
            {"pattern": routed.pattern, "tools": routed.tools, "steps": len(routed.steps)},
        )
    else:
        # Same request, word for word: the call he gave once runs again without
        # the model. A sentence that differs in any way is not this request, so
        # it goes to the model as his fresh instruction.
        turn = learned_turn(message)
        source = "learned" if turn is not None else "model"
        if turn is None:
            heavy = is_heavy_request(message)
            try:
                turn = assistant.respond(message, history=history, heavy=heavy)
            except OllamaUnavailable as exc:
                heavy_failure = bool(getattr(exc, "heavy", False))
                empty_failure = bool(getattr(exc, "empty", False))
                audit.record(
                    "chat_unavailable",
                    {"reason": str(exc)[:300], "heavy": heavy_failure, "empty": empty_failure,
                     "cloud_configured": bool(getattr(llm, "is_cloud", False))},
                )
                if heavy_failure or empty_failure or bool(getattr(llm, "is_cloud", False)):
                    # A capable provider is configured, so a bare 503 would be a lie:
                    # the turn ends with one line naming what failed and what to do.
                    reply = provider_failure_line(exc, is_arabic(message), heavy=heavy_failure)
                    memory.add(payload.conversation_id, "assistant", reply)
                    return {
                        "reply": reply,
                        "status": "ok",
                        "tool_request": {"tool": "none", "argument": ""},
                        "action": None,
                        "executed": False,
                        "plain_chat": True,
                        "heavy_unavailable": heavy_failure,
                        "empty_answer": empty_failure,
                        **_provider_fields(),
                    }
                raise HTTPException(
                    status_code=503,
                    detail="No AI model could answer. Check the cloud provider key or that Ollama is running with the selected model installed.",
                ) from exc
            except ValueError as exc:
                # A small model can fumble the JSON schema. Fall back to a plain short answer
                # rather than failing the conversation; that path never claims an action.
                audit.record("chat_invalid_reply", {"reason": str(exc)[:300], "fallback": "plain_chat"})
                try:
                    reply = llm.chat(message, history=history, max_tokens=180)
                except OllamaUnavailable as unavailable:
                    if bool(getattr(llm, "is_cloud", False)) or getattr(unavailable, "empty", False):
                        reply = provider_failure_line(unavailable, is_arabic(message), heavy=heavy)
                        memory.add(payload.conversation_id, "assistant", reply)
                        return {
                            "reply": reply,
                            "status": "ok",
                            "tool_request": {"tool": "none", "argument": ""},
                            "action": None,
                            "executed": False,
                            "plain_chat": True,
                            "empty_answer": bool(getattr(unavailable, "empty", False)),
                            **_provider_fields(),
                        }
                    raise HTTPException(
                        status_code=503,
                        detail="No AI model could answer. Check the cloud provider key or that Ollama is running with the selected model installed.",
                    ) from unavailable
                memory.add(payload.conversation_id, "assistant", reply)
                return {
                    "reply": reply,
                    "status": "ok",
                    "tool_request": {"tool": "none", "argument": ""},
                    "action": None,
                    "executed": False,
                    # This answer came from a plain chat call because the structured turn failed.
                    # ("fallback" in the provider fields means a cloud provider fell back to local.)
                    "plain_chat": True,
                    **_provider_fields(),
                }

    # The message this turn came from, so a saved preference can keep its source.
    turn["source_text"] = message

    tool = str(turn.get("tool") or "none")
    argument = str(turn.get("tool_argument") or "")
    reply = str(turn["reply"])
    action: dict[str, object] | None = None

    # A request the model answered with a plan runs as a plan: up to four steps, in
    # order, each one through the same dispatch, permission tier, preview/confirm
    # and audit path a single tool takes. A turn without steps falls through to the
    # one-tool path below, unchanged.
    if turn.get("steps"):
        run = run_steps(steps_from_turn(turn), dispatch_step, arabic=is_arabic(message), audit=audit.record)
        return learned_answer(_plan_answer(run, message, payload.conversation_id), message, turn, source)

    if tool == "open_app":
        action = open_app_action(argument)
        reply = describe_action(action, message)
        if action.get("status") == "confirmation_required" and isinstance(action.get("preview_id"), str):
            app_previews.remember(payload.conversation_id, str(action["preview_id"]))
    elif tool == "list_apps":
        action = list_apps_action()
        reply = describe_action(action, message)
    elif tool in DESKTOP_TOOL_ROUTES:
        # WhatsApp and notification tools run through the desktop controller, so the
        # permission tiers, the single-use send token and the audit trail are the same
        # ones the panel routes use.
        return learned_answer(
            _desktop_answer(run_desktop_tool(tool, turn), payload.conversation_id), message, turn, source
        )
    elif tool in TOOL_ACTIONS:
        # Typing, clicking, hotkeys, scrolling and dragging are auto tier: they run
        # now and the reply says what actually happened. No confirmation, ever.
        return learned_answer(
            _input_answer(run_input_tool(tool, turn), message, payload.conversation_id), message, turn, source
        )
    elif tool in CONFIRM_TIER_TOOLS:
        # A confirm-tier tool goes through the plan loop: it pauses, asks once, and
        # his yes resumes it. Nothing is confirm tier today; the branch stays so the
        # next one is wired by its tier alone.
        return _confirm_tier_turn(tool, turn, message, payload.conversation_id)
    elif tool in EXTRA_TOOL_ROUTES:
        # Screen clicks by name, the clipboard, the file name and content search, the
        # file read, the routines, the two page tools, the public web search and
        # research, and the screenshot, description and window reading: auto tier,
        # run now, replied to by code in his language.
        return learned_answer(
            _extra_answer(tool, turn, message, payload.conversation_id), message, turn, source
        )
    elif tool == "terminal_action":
        # One allowlisted command: chat shows the exact command line and waits for
        # his yes, through the same preview token the terminal panel confirms.
        return _terminal_turn(turn, message, payload.conversation_id)
    elif tool != "none":
        if tool in TOOL_HANDLERS:
            # A tool with a handler always runs, even if a branch above missed it.
            # The completeness test covers the branches; this covers the next tool.
            return learned_answer(
            _extra_answer(tool, turn, message, payload.conversation_id), message, turn, source
        )
        # A name no tool answers: say so, and do not claim a panel owns it.
        action = {"status": "not_executed", "tool": tool, "argument": argument}
        reply = describe_action(action, message)

    memory.add(payload.conversation_id, "assistant", reply)
    audit.record("chat_response", {"model": llm.model, "chars": len(reply), "tool": tool})
    return {
        "reply": reply,
        "status": "ok",
        "tool_request": {"tool": tool, "argument": argument},
        "action": action,
        "executed": bool(action and action.get("status") == "launched"),
        **_provider_fields(),
    }


@app.post("/api/planner/plan")
def create_task_plan(payload: TaskPlanRequest) -> dict[str, object]:
    objective = payload.objective.strip()
    history = memory.recent(payload.conversation_id, limit=8)
    memory.add(payload.conversation_id, "user", objective)
    try:
        plan = planner.create_plan(objective, history=history)
    except PlanningError as exc:
        audit.record("planning_failed", {"reason": str(exc)[:300]})
        raise HTTPException(
            status_code=503,
            detail="JARVIS could not create a valid plan. Try simplifying the objective or check the local model.",
        ) from exc

    summary = plan["summary"]
    step_titles = [step["title"] for step in plan["steps"]]
    memory.add(
        payload.conversation_id,
        "assistant",
        "I prepared a plan for: " + objective[:500] + "\nSummary: " + summary[:700]
        + "\nPlanned steps: " + "; ".join(step_titles[:10]),
    )
    audit.record(
        "task_plan_created",
        {"conversation_id": payload.conversation_id, "step_count": len(plan["steps"]), "model": llm.model},
    )
    return {
        "status": "plan_created",
        "execution_mode": "plan_only",
        "model": llm.model,
        **plan,
    }


NOTHING_RELEVANT_AR = "مالقيتش حاجة ليها علاقة بالسؤال. جرّب صيغة تانية."


@app.post("/api/web/search")
def web_search(payload: WebSearchRequest) -> dict[str, object]:
    """The panel's Search button: the same filter the chat path uses."""
    try:
        # The panel runs the same query building and the same relevance filter as
        # chat. It used to call the raw search and print whatever came back, which
        # is how "write abou cell" filled the grid with chess sites.
        plan, results = web_research.search_plan(payload.query, limit=payload.limit)
    except WebResearchError as exc:
        audit.record("web_search_failed", {"query_length": len(payload.query), "reason": str(exc)[:200]})
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    audit.record(
        "web_search",
        {"query_length": len(payload.query), "result_count": len(results),
         "queries": [text for _, text in plan.queries], "source": "panel"},
    )
    return {
        "query": payload.query,
        "queries": [text for _, text in plan.queries],
        "query_line": plan.line(),
        "results": results[: payload.limit],
        "count": len(results),
        "relevant": bool(results),
        "message": "" if results else NOTHING_RELEVANT_AR,
        "provider": "Bing RSS",
        "read_only": True,
    }


@app.post("/api/web/read")
def web_read(payload: WebReadRequest) -> dict[str, object]:
    try:
        page = web_research.read_page(payload.url)
    except WebResearchError as exc:
        audit.record("web_read_blocked_or_failed", {"reason": str(exc)[:200]})
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record("web_page_read", {"domain": page["domain"], "chars": len(str(page["text"]))})
    return {**page, "read_only": True, "content_is_untrusted": True}


@app.post("/api/web/research")
def web_research_answer(payload: WebResearchRequest) -> dict[str, object]:
    query = payload.query.strip()
    try:
        result = web_research.research(query, llm, payload.source_limit)
    except WebResearchError as exc:
        audit.record("web_research_failed", {"query_length": len(query), "reason": str(exc)[:200]})
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except OllamaUnavailable as exc:
        audit.record("web_research_model_unavailable", {"reason": str(exc)[:200]})
        raise HTTPException(status_code=503, detail="The local AI model is unavailable for summarizing the sources.") from exc

    memory.add(payload.conversation_id, "user", "Research: " + query)
    memory.add(payload.conversation_id, "assistant", str(result["answer"])[:4000])
    audit.record("web_research_completed", {"query_length": len(query), "source_count": result["source_count"], "model": llm.model})
    return {**result, "status": "ok", "provider": "Bing RSS + Ollama", "read_only": True}


@app.get("/api/files/roots")
def list_file_roots() -> dict[str, object]:
    return {"roots": file_intelligence.list_roots(), "read_only": True}


@app.post("/api/files/roots")
def add_file_root(payload: FileRootRequest) -> dict[str, object]:
    try:
        root = file_intelligence.add_root(payload.path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="The selected folder does not exist.") from exc
    except (PermissionError, ValueError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    audit.record("file_root_added", {"root_id": root["root_id"]})
    return {"status": "approved", **root, "read_only": True}


@app.delete("/api/files/roots/{root_id}")
def remove_file_root(root_id: str) -> dict[str, str]:
    try:
        file_intelligence.remove_root(root_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    audit.record("file_root_removed", {"root_id": root_id})
    return {"status": "removed", "root_id": root_id}


@app.post("/api/files/intelligence/search")
def file_intelligence_search(payload: FileSearchIntelRequest) -> dict[str, object]:
    try:
        results = file_intelligence.search(payload.query, payload.root_id, payload.limit)
    except (FileNotFoundError, PermissionError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record("file_intelligence_search", {"query_length": len(payload.query), "result_count": len(results), "root_id": payload.root_id})
    return {"results": results, "count": len(results), "read_only": True, "scope": "explicitly approved folders"}


@app.post("/api/files/intelligence/browse")
def file_intelligence_browse(payload: FileBrowseRequest) -> dict[str, object]:
    try:
        return {**file_intelligence.browse(payload.root_id, payload.relative_path), "read_only": True}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (PermissionError, ValueError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@app.post("/api/files/intelligence/read")
def file_intelligence_read(payload: FileReadRequest) -> dict[str, object]:
    try:
        result = file_intelligence.read_file(payload.root_id, payload.relative_path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (PermissionError, ValueError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    audit.record("file_intelligence_read", {"root_id": payload.root_id, "file_name": Path(payload.relative_path).name})
    return result


@app.post("/api/files/intelligence/analyze")
def file_intelligence_analyze(payload: FileAnalyzeRequest) -> dict[str, object]:
    try:
        result = file_intelligence.analyze_file(payload.root_id, payload.relative_path, llm)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (PermissionError, ValueError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except OllamaUnavailable as exc:
        raise HTTPException(status_code=503, detail="The local AI model is unavailable for file analysis.") from exc
    audit.record("file_intelligence_analyzed", {"root_id": payload.root_id, "file_name": Path(payload.relative_path).name, "model": llm.model})
    return {**result, "status": "ok"}


@app.post("/api/files/search")
def search_files(payload: FileSearchRequest) -> dict[str, object]:
    try:
        results = files.search(payload.query, payload.limit)
        audit.record("workspace_search", {"query_length": len(payload.query), "result_count": len(results)})
        return {"results": results, "scope": "JARVIS workspace only"}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/files/read")
def read_file(path: str) -> dict[str, str | bool]:
    try:
        result = files.read_text(path)
        audit.record("workspace_file_read", {"path": path})
        return result
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (PermissionError, ValueError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@app.get("/api/mail/status")
def mail_status(account: str = "") -> dict[str, object]:
    """Each account on its own: connected, unread, last sync. Read-only."""
    return mail.status(account)


@app.get("/api/mail/inbox")
def mail_inbox(limit: int = 10, account: str = "") -> dict[str, object]:
    return mail.inbox(max(1, min(limit, 25)), account)


@app.get("/api/mail/read")
def mail_read(id: str, account: str = "") -> dict[str, object]:
    result = mail.read(id, account)
    if result.get("status") != "ok":
        raise HTTPException(status_code=404, detail=str(result.get("message") or "not found"))
    return result


@app.post("/api/mail/connect/start")
def mail_connect_start() -> dict[str, object]:
    """Open Google's app-password page in his own profile and say what to do next."""
    return mail_connect.start()


@app.post("/api/mail/connect")
def mail_connect_submit(payload: dict[str, object]) -> dict[str, object]:
    """Take the 16 characters from the masked field, save the account, prove the login.

    The password is read from this body once: it is not audited, not logged, not
    returned, and the reply says only whether the login worked.
    """
    address = str(payload.get("address") or "")
    label = str(payload.get("label") or "")
    password = str(payload.get("app_password") or payload.get("password") or "")
    result = mail_connect.connect(address, label, password)
    audit.record("mail_connect_attempt", {"address": address[-24:], "connected": bool(result.get("connected")),
                                          "reason": str(result.get("reason") or "")})
    return result


@app.delete("/api/mail/accounts/{label}")
def mail_account_remove(label: str) -> dict[str, object]:
    return mail_connect.remove(label)


@app.get("/api/mail/accounts")
def mail_accounts() -> dict[str, object]:
    """What is configured, with no password in the answer, plus the file to create."""
    from jarvis.mail.account import accounts_path, example_file

    return {
        "path": str(accounts_path()),
        "accounts": [account.public() for account in mail.accounts()],
        "example": example_file(),
    }


@app.get("/api/memory/search")
def memory_search(q: str, limit: int = 8, days: int = 0, conversation_id: str = "") -> dict[str, object]:
    """Past turns by their words, with role and time: what a later request reads."""
    rows = memory.search(q, max(1, min(limit, 25)), conversation_id=conversation_id, days=days)
    return {"query": q, "count": len(rows), "messages": rows}


@app.get("/api/ui/state")
def ui_state_get() -> dict[str, object]:
    """What the page should be showing: the same value a sentence sets."""
    return ui_state.snapshot()


@app.post("/api/ui/state")
def ui_state_set(payload: dict[str, object]) -> dict[str, object]:
    return ui_state.apply(str(payload.get("view") or ""))


@app.get("/api/vision/status")
def vision_status() -> dict[str, object]:
    return vision.status()


@app.get("/api/screen/elements")
def screen_elements() -> dict[str, object]:
    """Inspect only the foreground window, on demand, without interacting with it."""
    try:
        result = inspect_foreground_window(limit=80)
    except UIInspectionError as exc:
        audit.record("screen_ui_inspection_failed", {"reason": str(exc)[:160]})
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    audit.record("screen_ui_inspected", {"process_id": result["window"]["process_id"], "control_count": result["count"], "read_only": True})
    return result


@app.post("/api/screen/click/preview")
def screen_click_preview(payload: ScreenClickPreviewRequest) -> dict[str, object]:
    try:
        preview = ui_clicker.preview(payload.model_dump())
    except PermissionError as exc:
        audit.record("screen_click_preview_denied", {"name": payload.name[:120], "reason": str(exc)[:140]})
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except UIClickError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record("screen_click_preview_created", {"name": payload.name[:120], "process_id": payload.process_id, "preview_suffix": preview["preview_id"][-8:]})
    return preview


@app.post("/api/screen/click/cancel")
def screen_click_cancel(payload: ScreenClickCancelRequest) -> dict[str, bool]:
    cancelled = ui_clicker.cancel(payload.preview_id)
    audit.record("screen_click_preview_cancelled", {"preview_suffix": payload.preview_id[-8:], "cancelled": cancelled})
    return {"cancelled": cancelled}


@app.post("/api/screen/click/execute")
def screen_click_execute(payload: ScreenClickExecuteRequest) -> dict[str, object]:
    if not payload.confirmed:
        raise HTTPException(status_code=403, detail="Explicit confirmation is required for this exact button click.")
    try:
        result = ui_clicker.execute(payload.preview_id, confirmed=True)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except UIClickError as exc:
        audit.record("screen_click_execution_blocked", {"reason": str(exc)[:140]})
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    audit.record("screen_button_clicked", {"name": result["name"], "process_id": result["process_id"], "single_click": True})
    return result


@app.post("/api/screen/analyze")
def screen_analyze(payload: VisionAnalyzeRequest) -> dict[str, object]:
    try:
        result = vision.analyze(payload.image_base64, payload.question)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except VisionUnavailable as exc:
        audit.record("screen_analysis_failed", {"model": vision.model, "reason": str(exc)[:180]})
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    audit.record("screen_analyzed", {"model": vision.model, "question_chars": len(payload.question), "image_width": result["dimensions"]["width"], "image_height": result["dimensions"]["height"], "local_only": True})
    return {"status": "ok", **result}


@app.post("/api/screen/capture")
def screen_capture() -> Response:
    try:
        image, dimensions = capture_screen_png()
    except ScreenCaptureError as exc:
        audit.record("screen_capture_failed", {"reason": str(exc)[:160]})
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    audit.record("screen_captured", {"width": dimensions["width"], "height": dimensions["height"], "saved": False})
    return Response(content=image, media_type="image/png", headers={"Cache-Control": "no-store", "X-JARVIS-Screen-Width": str(dimensions["width"]), "X-JARVIS-Screen-Height": str(dimensions["height"])})


@app.get("/api/terminal/actions")
def terminal_actions() -> dict[str, object]:
    return {"actions": terminal.actions(), "shell_enabled": False, "approval_required": True}


@app.post("/api/terminal/preview")
def preview_terminal_action(payload: TerminalPreviewRequest) -> dict[str, object]:
    if not is_terminal_action_allowed(payload.action):
        audit.record("terminal_preview_denied", {"action": payload.action[:64]})
        raise HTTPException(status_code=403, detail="This action is not in the fixed safe allowlist.")
    try:
        preview = terminal.preview(payload.action)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record("terminal_preview_created", {"action": payload.action, "preview_id_suffix": preview["preview_id"][-8:]})
    return preview


@app.post("/api/terminal/cancel")
def cancel_terminal_preview(payload: TerminalCancelRequest) -> dict[str, object]:
    cancelled = terminal.cancel_preview(payload.preview_id)
    audit.record("terminal_preview_cancelled", {"preview_id_suffix": payload.preview_id[-8:], "cancelled": cancelled})
    return {"cancelled": cancelled}


@app.post("/api/terminal/execute")
def execute_terminal_action(payload: TerminalExecuteRequest) -> dict[str, object]:
    if not payload.confirmed:
        raise HTTPException(status_code=403, detail="Tick the approval checkbox and confirm this exact preview first.")
    try:
        action = terminal.pending_action(payload.preview_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    decision = authorize_terminal_action(action, approved=payload.confirmed)
    if not decision.allowed:
        audit.record("terminal_execution_denied", {"action": action})
        raise HTTPException(status_code=403, detail=decision.reason)
    try:
        result = terminal.execute_preview(payload.preview_id, confirmed=payload.confirmed)
        audit.record("terminal_action_completed", {"action": action, "exit_code": result["exit_code"], "kind": result["kind"]})
        return result
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (ValueError, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        audit.record("terminal_action_failed", {"action": action, "reason": str(exc)[:160]})
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/terminal/run", include_in_schema=False)
def legacy_terminal_run() -> dict[str, str]:
    raise HTTPException(status_code=410, detail="Direct terminal execution is disabled. Use preview then explicit one-time approval.")


@app.get("/api/apps/list")
def apps_list() -> dict[str, object]:
    available = app_launcher.list_apps()
    audit.record("apps_listed", {"count": len(available)})
    return {
        "apps": available,
        "count": len(available),
        "requires_confirmation": True,
        "source": "Start Menu shortcuts and the built-in app map",
    }


@app.post("/api/apps/open")
def apps_open(payload: AppOpenRequest) -> dict[str, object]:
    try:
        preview = app_launcher.preview(payload.name)
    except AmbiguousAppError as exc:
        audit.record("app_open_ambiguous", {"query": payload.name[:80], "candidate_count": len(exc.candidates)})
        return {
            "status": "ambiguous",
            "query": payload.name,
            "candidates": list(exc.candidates),
            "requires_confirmation": False,
        }
    except AppNotFoundError as exc:
        audit.record("app_open_not_found", {"query": payload.name[:80]})
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AppLaunchError as exc:
        audit.record("app_open_preview_failed", {"query": payload.name[:80], "reason": str(exc)[:160]})
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    audit.record(
        "app_open_preview_created",
        {"query": payload.name[:80], "app": preview["app"]["name"], "preview_suffix": preview["preview_id"][-8:]},
    )
    return {"status": "confirmation_required", **preview}


@app.post("/api/apps/cancel")
def apps_cancel(payload: AppCancelRequest) -> dict[str, bool]:
    cancelled = app_launcher.cancel(payload.preview_id)
    audit.record("app_open_preview_cancelled", {"preview_suffix": payload.preview_id[-8:], "cancelled": cancelled})
    return {"cancelled": cancelled}


@app.post("/api/apps/confirm")
def apps_confirm(payload: AppConfirmRequest) -> dict[str, object]:
    if not payload.confirmed:
        raise HTTPException(status_code=403, detail="Explicit confirmation is required to open an application.")
    try:
        result = app_launcher.execute(payload.preview_id, confirmed=True)
    except PermissionError as exc:
        audit.record("app_open_confirm_denied", {"preview_suffix": payload.preview_id[-8:], "reason": str(exc)[:140]})
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except AppLaunchError as exc:
        audit.record("app_open_failed", {"preview_suffix": payload.preview_id[-8:], "reason": str(exc)[:160]})
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    audit.record("app_opened", {"app": result["app"]["name"], "kind": result["app"]["kind"], "launched": True})
    return result

