import subprocess

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import Response
from fastapi.middleware.cors import CORSMiddleware

from jarvis.api.schemas import ChatRequest, FileSearchRequest, TaskPlanRequest, TerminalRequest, VoiceRequest
from jarvis.core.config import settings
from jarvis.filesystem.service import WorkspaceFileService
from jarvis.intelligence.ollama_provider import OllamaProvider, OllamaUnavailable
from jarvis.intelligence.planner import PlanningError, TaskPlanner
from jarvis.memory.conversation import ConversationMemory
from jarvis.security.audit import AuditLog
from jarvis.security.permissions import authorize_terminal_action
from jarvis.terminal.service import SafeTerminal
from jarvis.voice.tts import VoiceUnavailable, synthesize_speech


app = FastAPI(
    title="JARVIS API",
    version="0.2.1",
    description="Local-first desktop assistant with conversation memory, plan-only planning, and optional neural voice",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)

files = WorkspaceFileService(settings.workspace_dir)
terminal = SafeTerminal(settings.workspace_dir)
audit = AuditLog(settings.data_dir / "jarvis.sqlite3")
memory = ConversationMemory(settings.data_dir / "jarvis.sqlite3")
llm = OllamaProvider(settings.ollama_base_url, settings.ollama_model or "qwen2.5:3b")
planner = TaskPlanner(llm)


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


@app.post("/api/terminal/run")
def run_terminal(payload: TerminalRequest) -> dict[str, object]:
    decision = authorize_terminal_action(payload.action, payload.approved)
    if not decision.allowed:
        raise HTTPException(status_code=403, detail=decision.reason)
    try:
        result = terminal.run(payload.action)
        audit.record("terminal_action", {"action": payload.action, "exit_code": result["exit_code"]})
        return result
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
