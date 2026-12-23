"""HTTP surface for opening a page and reading one as text.

Mounted in ``main.py``. Both routes run through the same ``PageReader`` the chat
tools use, so the domain allowlist and the login/bank refusal are one rule, not
two.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from jarvis.browser.pages import MAX_URL_CHARS, PageReader
from jarvis.core.config import settings
from jarvis.security.audit import AuditLog

router = APIRouter()

audit = AuditLog(settings.data_dir / "jarvis.sqlite3")
pages = PageReader(allowed_domains=settings.web_allowed_domains, audit=audit)


class PageRequest(BaseModel):
    url: str = Field(min_length=3, max_length=MAX_URL_CHARS)


def _http(result: dict[str, Any]) -> dict[str, Any]:
    status = result.get("status")
    if status == "refused":
        raise HTTPException(status_code=403, detail=result.get("message") or "Refused.")
    if status == "failed":
        raise HTTPException(status_code=409, detail=result.get("message") or "Failed.")
    return result


@router.post("/api/web/open")
def web_open(payload: PageRequest) -> dict[str, Any]:
    return _http(pages.open(payload.url))


@router.post("/api/web/page/read")
def web_page_read(payload: PageRequest) -> dict[str, Any]:
    return _http(pages.read(payload.url))
