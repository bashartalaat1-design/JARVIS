"""HTTP surface for file actions (with undo) and browser search.

Everything here lives in this module so it can be merged into ``main.py`` with two lines and
never clashes with the assistant prompt, the app launcher, or the chat route:

    from jarvis.api.desktop_actions_api import router as desktop_actions_router
    app.include_router(desktop_actions_router)
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from jarvis.browser.service import BrowserActionError, BrowserService, find_chrome_executable
from jarvis.core.config import settings
from jarvis.filesystem.actions import FileActionError, FileActionService, ProtectedPathError
from jarvis.security.audit import AuditLog

router = APIRouter()

file_actions = FileActionService(settings.data_dir)
browser = BrowserService()
audit = AuditLog(settings.data_dir / "jarvis.sqlite3")


class FileActionRequest(BaseModel):
    operation: str = Field(min_length=1, max_length=40)
    params: dict[str, Any] = Field(default_factory=dict)


class FileActionExecuteRequest(BaseModel):
    preview_id: str = Field(min_length=20, max_length=100)
    confirmed: bool = False


class FileActionCancelRequest(BaseModel):
    preview_id: str = Field(min_length=20, max_length=100)


class BrowserOpenRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048)


class BrowserSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=300)
    limit: int = Field(default=8, ge=1, le=10)
    open_page: bool = True


class BrowserReadRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048)


class BrowserCommandRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    limit: int = Field(default=5, ge=1, le=10)


def _file_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ProtectedPathError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, PermissionError):
        return HTTPException(status_code=403, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


# ---------------------------------------------------------------------- file actions


@router.get("/api/files/actions/operations")
def list_file_actions() -> dict[str, object]:
    return {"operations": file_actions.operations(), "undo": True, "backups": True}


@router.get("/api/files/actions/history")
def file_action_history(limit: int = Query(default=50, ge=1, le=200)) -> dict[str, object]:
    entries = file_actions.history(limit)
    return {"entries": entries, "count": len(entries)}


@router.post("/api/files/actions/run")
def run_file_action(payload: FileActionRequest) -> dict[str, object]:
    try:
        result = file_actions.run(payload.operation, payload.params)
    except FileActionError as exc:
        audit.record("file_action_refused", {"operation": payload.operation, "reason": str(exc)[:200]})
        raise _file_error(exc) from exc
    except OSError as exc:
        audit.record("file_action_failed", {"operation": payload.operation, "reason": str(exc)[:200]})
        raise HTTPException(status_code=400, detail=f"The file action failed: {exc}") from exc
    audit.record(
        "file_action_completed",
        {"operation": payload.operation, "entry_id": result.get("entry_id"), "undoable": result.get("undoable")},
    )
    return result


@router.post("/api/files/actions/preview")
def preview_file_action(payload: FileActionRequest) -> dict[str, object]:
    try:
        preview = file_actions.preview(payload.operation, payload.params)
    except FileActionError as exc:
        audit.record("file_action_preview_denied", {"operation": payload.operation, "reason": str(exc)[:200]})
        raise _file_error(exc) from exc
    audit.record(
        "file_action_preview_created",
        {"operation": payload.operation, "preview_suffix": preview["preview_id"][-8:]},
    )
    return preview


@router.post("/api/files/actions/cancel")
def cancel_file_action(payload: FileActionCancelRequest) -> dict[str, bool]:
    cancelled = file_actions.cancel_preview(payload.preview_id)
    audit.record("file_action_preview_cancelled", {"preview_suffix": payload.preview_id[-8:], "cancelled": cancelled})
    return {"cancelled": cancelled}


@router.post("/api/files/actions/execute")
def execute_file_action(payload: FileActionExecuteRequest) -> dict[str, object]:
    if not payload.confirmed:
        raise HTTPException(status_code=403, detail="Confirm this exact path before JARVIS changes or deletes it.")
    try:
        result = file_actions.execute_preview(payload.preview_id, confirmed=True)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileActionError as exc:
        audit.record("file_action_failed", {"reason": str(exc)[:200]})
        raise _file_error(exc) from exc
    except OSError as exc:
        audit.record("file_action_failed", {"reason": str(exc)[:200]})
        raise HTTPException(status_code=400, detail=f"The file action failed: {exc}") from exc
    audit.record(
        "file_action_completed",
        {"operation": result.get("operation"), "entry_id": result.get("entry_id"), "undoable": result.get("undoable")},
    )
    return result


@router.post("/api/files/actions/undo/{entry_id}")
def undo_file_action(entry_id: str) -> dict[str, object]:
    if not entry_id.isalnum() or len(entry_id) > 32:
        raise HTTPException(status_code=400, detail="That undo entry id is not valid.")
    try:
        result = file_actions.undo(entry_id)
    except FileActionError as exc:
        audit.record("file_action_undo_refused", {"entry_id": entry_id, "reason": str(exc)[:200]})
        raise _file_error(exc) from exc
    except OSError as exc:
        audit.record("file_action_undo_failed", {"entry_id": entry_id, "reason": str(exc)[:200]})
        raise HTTPException(status_code=400, detail=f"The undo failed: {exc}") from exc
    audit.record("file_action_undone", {"entry_id": entry_id, "summary": result.get("summary", "")[:200]})
    return result


# ---------------------------------------------------------------------- browser


@router.get("/api/browser/status")
def browser_status() -> dict[str, object]:
    chrome = find_chrome_executable()
    return {
        "chrome_found": chrome is not None,
        "chrome_path": str(chrome) if chrome else None,
        "search_provider": "Bing RSS for the answer text, the same search page opened in Chrome",
    }


@router.post("/api/browser/open")
def browser_open(payload: BrowserOpenRequest) -> dict[str, object]:
    try:
        result = browser.open_url(payload.url)
    except BrowserActionError as exc:
        audit.record("browser_open_failed", {"reason": str(exc)[:200]})
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record("browser_opened", {"browser": result.get("browser"), "method": result.get("method")})
    return {"status": "ok", **result}


@router.post("/api/browser/search")
def browser_search(payload: BrowserSearchRequest) -> dict[str, object]:
    try:
        result = browser.search(payload.query, limit=payload.limit, open_page=payload.open_page)
    except BrowserActionError as exc:
        audit.record("browser_search_failed", {"reason": str(exc)[:200]})
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    audit.record("browser_search", {"query_length": len(payload.query), "result_count": result["count"]})
    return result


@router.post("/api/browser/read")
def browser_read(payload: BrowserReadRequest) -> dict[str, object]:
    try:
        result = browser.read(payload.url)
    except BrowserActionError as exc:
        audit.record("browser_read_failed", {"reason": str(exc)[:200]})
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record("browser_page_read", {"domain": result.get("domain", "")})
    return result


@router.post("/api/browser/command")
def browser_command(payload: BrowserCommandRequest) -> dict[str, object]:
    """Deterministic hook for chat: 'دور على X' searches and answers with links."""
    try:
        result = browser.run_command(payload.text, limit=payload.limit)
    except BrowserActionError as exc:
        audit.record("browser_command_failed", {"reason": str(exc)[:200]})
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if result.get("handled"):
        audit.record("browser_command", {"intent": result.get("intent"), "opened": bool(result.get("opened"))})
    return result
