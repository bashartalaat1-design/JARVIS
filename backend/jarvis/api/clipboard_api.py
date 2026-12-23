"""HTTP surface for the clipboard: plain text in, plain text out.

Mounted in ``main.py`` next to the other routers. The same ``ClipboardService``
the chat tools use, so the 20k cap and the length-only audit row hold on both
paths.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from jarvis.clipboard.service import MAX_CLIPBOARD_CHARS, ClipboardService
from jarvis.core.config import settings
from jarvis.security.audit import AuditLog

router = APIRouter()

audit = AuditLog(settings.data_dir / "jarvis.sqlite3")
clipboard = ClipboardService(audit=audit)


class ClipboardWriteRequest(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_CLIPBOARD_CHARS)


def _http(result: dict[str, Any]) -> dict[str, Any]:
    status = result.get("status")
    if status == "refused":
        raise HTTPException(status_code=403, detail=result.get("message") or "Refused.")
    if status == "failed":
        raise HTTPException(status_code=409, detail=result.get("message") or "Failed.")
    return result


@router.get("/api/clipboard")
def clipboard_read() -> dict[str, Any]:
    return _http(clipboard.read())


@router.post("/api/clipboard")
def clipboard_write(payload: ClipboardWriteRequest) -> dict[str, Any]:
    return _http(clipboard.write(payload.text))
