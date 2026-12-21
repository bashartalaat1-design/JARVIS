import subprocess
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import Response
from fastapi.middleware.cors import CORSMiddleware

from jarvis.api.schemas import (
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
from jarvis.core.config import settings
from jarvis.filesystem.service import WorkspaceFileService
from jarvis.filesystem.intelligence import FileIntelligenceService
from jarvis.intelligence.ollama_provider import OllamaProvider, OllamaUnavailable
from jarvis.intelligence.planner import PlanningError, TaskPlanner
from jarvis.intelligence.web_research import WebResearchError, WebSearchService
from jarvis.memory.conversation import ConversationMemory
from jarvis.security.audit import AuditLog
from jarvis.screen.capture import ScreenCaptureError, capture_screen_png
from jarvis.screen.controls import UIInspectionError, inspect_foreground_window
from jarvis.screen.clicker import SafeUIClicker, UIClickError
from jarvis.screen.vision import VisionService, VisionUnavailable
from jarvis.security.permissions import authorize_terminal_action, is_terminal_action_allowed
from jarvis.terminal.service import SafeTerminal
from jarvis.voice.tts import VoiceUnavailable, synthesize_speech


app = FastAPI(
    title="JARVIS API",
    version="0.9.0",
    description="Local-first bilingual desktop assistant with on-demand local screen understanding, safe web research, approved-folder file intelligence, preview-first terminal actions, and optional neural voice",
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
llm = OllamaProvider(settings.ollama_base_url, settings.ollama_model or "qwen2.5:3b")
planner = TaskPlanner(llm)
web_research = WebSearchService()
vision = VisionService(settings.ollama_base_url, settings.vision_model)
ui_clicker = SafeUIClicker()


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


@app.post("/api/chat")
def chat(payload: ChatRequest) -> dict[str, str]:
    message = payload.message.strip()
    history = memory.recent(payload.conversation_id, limit=10)
    memory.add(payload.conversation_id, "user", message)
    audit.record("chat_message", {"chars": len(message), "conversation_id": payload.conversation_id})
    try:
        reply = llm.chat(message, history=history)
    except OllamaUnavailable as exc:
        audit.record("chat_unavailable", {"reason": str(exc)[:300]})
        raise HTTPException(
            status_code=503,
            detail="Local AI is unavailable. Check that Ollama is running and the selected model is installed.",
        ) from exc
    memory.add(payload.conversation_id, "assistant", reply)
    audit.record("chat_response", {"model": llm.model, "chars": len(reply)})
    return {"reply": reply, "status": "ok", "provider": "ollama", "model": llm.model}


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

