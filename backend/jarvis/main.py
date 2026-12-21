import subprocess
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import Response
from fastapi.middleware.cors import CORSMiddleware

from jarvis.api import desktop_routes, state
from jarvis.api.desktop_actions_api import router as desktop_actions_router
from jarvis.api.desktop_input_api import router as desktop_input_router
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
from jarvis.filesystem.intelligence import FileIntelligenceService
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
from jarvis.intelligence.provider_api import build_router as build_provider_router
from jarvis.intelligence.providers import build_provider
from jarvis.intelligence.steps import (
    PausedPlan,
    PendingPlans,
    StepRun,
    cancelled_reply,
    run_steps,
    steps_from_turn,
)
from jarvis.intelligence.web_research import WebResearchError, WebSearchService
from jarvis.memory.conversation import ConversationMemory
from jarvis.security.audit import AuditLog
from jarvis.screen.capture import ScreenCaptureError, capture_screen_png
from jarvis.screen.controls import UIInspectionError, inspect_foreground_window
from jarvis.screen.clicker import SafeUIClicker, UIClickError
from jarvis.screen.input import InputController, TOOL_ACTIONS, describe_input
from jarvis.screen.vision import VisionService, VisionUnavailable
from jarvis.security.permissions import authorize_terminal_action, is_terminal_action_allowed
from jarvis.terminal.service import SafeTerminal
from jarvis.voice.tts import VoiceUnavailable, synthesize_speech


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Reading Windows notifications is the only background work in JARVIS: it is
    # read-only, local, and can be turned off with NOTIFICATIONS_ENABLED=false.
    state.notifications.start()
    try:
        yield
    finally:
        state.notifications.stop()


app = FastAPI(
    title="JARVIS API",
    version="0.11.0",
    description=(
        "Local-first bilingual desktop assistant: app launcher, WhatsApp Desktop control through UI "
        "Automation, Windows message notifications, permission tiers, file actions with undo, a browser "
        "service, cloud or local AI providers, on-demand local screen understanding, safe web research, "
        "approved-folder file intelligence, preview-first terminal actions, real keyboard and mouse control, "
        "and optional neural voice"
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
# One provider layer for the whole app: cloud (Groq/Gemini) when configured, local Ollama as fallback.
llm = build_provider(settings)
# The desktop routes act on these same objects, so a message approved in chat is the
# one the interface confirms, and one audit log records both.
state.configure(audit=audit, memory=memory, llm=llm)
planner = TaskPlanner(llm)
assistant = AssistantBrain(llm)
app_launcher = AppLauncher()
app_previews = PendingAppPreviews()
# A plan that stopped for his yes: the steps that have not run yet, per conversation.
pending_plans = PendingPlans()
web_research = WebSearchService()
vision = VisionService(settings.ollama_base_url, settings.vision_model)
ui_clicker = SafeUIClicker()
# Typing, clicking, hotkeys, scrolling and dragging: auto tier, audited, no prompt.
pc_input = InputController(audit=audit)

app.include_router(desktop_routes.router)
app.include_router(desktop_actions_router)
app.include_router(desktop_input_router)
app.include_router(build_provider_router(llm))


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "app": settings.app_name, "version": app.version, "model": llm.model}


@app.get("/api/ai/status")
def ai_status() -> dict[str, object]:
    return llm.status()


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
    """Run one plan step through exactly the dispatch a single tool takes today.

    Each branch is the helper the one-tool path calls: ``open_app_action`` for the
    launcher (auto tier, audited), ``run_desktop_tool`` for WhatsApp and the
    notifications (so the send token and its one confirmation are the same ones),
    and ``run_input_tool`` for the keyboard and mouse (auto tier, with
    ``_LAST_OPENED_APP`` as the window, so typing lands in the app the previous
    step opened). A tool a panel owns comes back ``not_executed``, which the loop
    reports instead of claiming it ran.
    """
    tool = str(step.get("tool") or "")
    argument = str(step.get("tool_argument") or "")
    if tool == "open_app":
        return open_app_action(argument)
    if tool == "list_apps":
        available = app_launcher.list_apps()
        return {"status": "completed", "tool": "list_apps", "apps": available, "count": len(available)}
    if tool in DESKTOP_TOOL_ROUTES:
        if tool == "whatsapp_send_message" and step.get("confirmed"):
            # He said yes to the exact text the loop showed him. Prepare arms the
            # single-use token and confirm spends it: the same two calls a one-tool
            # turn makes, with his yes already in hand.
            prepared = state.assistant.prepare_send(str(step.get("chat") or ""), str(step.get("text") or ""))
            if str(prepared.get("status") or "") == "awaiting_confirmation":
                return state.assistant.confirm_send(None)
            return prepared
        return run_desktop_tool(tool, step)
    if tool in TOOL_ACTIONS:
        return run_input_tool(tool, step)
    return {"status": "not_executed", "tool": tool, "argument": argument}


def _plan_answer(run: StepRun, message: str, conversation_id: str) -> dict[str, object]:
    """Shape a plan run like every other chat answer, plus the step list.

    The reply is the loop's own summary of what ran; the model's ``reply`` is not
    used for a plan, because it cannot know which steps actually happened.
    """
    if run.paused is not None:
        pending_plans.remember(conversation_id, run.paused)
    reply = run.reply or describe_action({"status": "not_executed", "tool": "steps"}, message)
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

    try:
        turn = assistant.respond(message, history=history)
    except OllamaUnavailable as exc:
        audit.record("chat_unavailable", {"reason": str(exc)[:300]})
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
        return _plan_answer(run, message, payload.conversation_id)

    if tool == "open_app":
        action = open_app_action(argument)
        reply = describe_action(action, message)
        if action.get("status") == "confirmation_required" and isinstance(action.get("preview_id"), str):
            app_previews.remember(payload.conversation_id, str(action["preview_id"]))
    elif tool == "list_apps":
        available = app_launcher.list_apps()
        action = {"status": "completed", "tool": "list_apps", "apps": available, "count": len(available)}
        reply = describe_action(action, message)
    elif tool in DESKTOP_TOOL_ROUTES:
        # WhatsApp and notification tools run through the desktop controller, so the
        # permission tiers, the single-use send token and the audit trail are the same
        # ones the panel routes use.
        return _desktop_answer(run_desktop_tool(tool, turn), payload.conversation_id)
    elif tool in TOOL_ACTIONS:
        # Typing, clicking, hotkeys, scrolling and dragging are auto tier: they run
        # now and the reply says what actually happened. No confirmation, ever.
        return _input_answer(run_input_tool(tool, turn), message, payload.conversation_id)
    elif tool != "none":
        # These panels own their own endpoints; chat names the tool and says so honestly.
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


@app.post("/api/web/search")
def web_search(payload: WebSearchRequest) -> dict[str, object]:
    try:
        results = web_research.search(payload.query, payload.limit)
    except WebResearchError as exc:
        audit.record("web_search_failed", {"query_length": len(payload.query), "reason": str(exc)[:200]})
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    audit.record("web_search", {"query_length": len(payload.query), "result_count": len(results)})
    return {"query": payload.query, "results": results, "provider": "Bing RSS", "read_only": True}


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

