"""HTTP surface for desktop control, kept out of main.py so the wiring stays small.

Every route here resolves through the same permission boundary the chat path
uses, and every one returns the same shape: a short reply, what was done, and
whether it was actually done.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from jarvis.api import state
from jarvis.api.schemas import (
    WhatsAppOpenChatRequest,
    WhatsAppSendConfirmRequest,
    WhatsAppSendPreviewRequest,
)
from jarvis.desktop.capabilities import registry_rows
from jarvis.notifications.service import NotificationsUnavailable
from jarvis.security.permissions import describe_tiers

router = APIRouter()


def _http(result: dict[str, Any]) -> dict[str, Any]:
    status = result.get("status")
    if status == "refused":
        raise HTTPException(status_code=403, detail=result.get("reply", "Refused."))
    if status == "failed":
        raise HTTPException(status_code=409, detail=result.get("reply", "Failed."))
    return result


@router.get("/api/permissions/tiers")
def permission_tiers() -> dict[str, Any]:
    return {
        "tiers": describe_tiers(),
        "default_for_unregistered_actions": "never",
        "tools": registry_rows(),
    }


@router.get("/api/notifications/status")
def notifications_status() -> dict[str, Any]:
    return state.notifications.status()


@router.get("/api/notifications/recent")
def notifications_recent(limit: int = Query(default=10, ge=1, le=50)) -> dict[str, Any]:
    items = state.notifications.recent(limit)
    return {"notifications": items, "count": len(items), "local_only": True, "read_only": True}


@router.post("/api/notifications/refresh")
def notifications_refresh() -> dict[str, Any]:
    try:
        result = state.notifications.refresh()
    except NotificationsUnavailable as exc:
        state.audit.record("notifications_refresh_failed", {"reason": str(exc)[:200]})
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {**result, "status_detail": state.notifications.status()}


@router.get("/api/whatsapp/status")
def whatsapp_status() -> dict[str, Any]:
    return state.whatsapp.status()


@router.post("/api/whatsapp/open")
def whatsapp_open() -> dict[str, Any]:
    return _http(state.assistant.handle("افتح واتساب"))


@router.post("/api/whatsapp/open-chat")
def whatsapp_open_chat(payload: WhatsAppOpenChatRequest) -> dict[str, Any]:
    return _http(state.assistant.open_chat(payload.name))


@router.post("/api/whatsapp/messages")
def whatsapp_messages(limit: int = Query(default=10, ge=1, le=30)) -> dict[str, Any]:
    return _http(state.assistant.read_messages(limit))


# Sending is auto tier: this route sends, and the reply names the chat and the exact
# text. The name stays for the page that already calls it, and the two routes below
# stay because the boundary still has a confirm tier: if whatsapp.send_message ever
# goes back to it, prepare_send arms a token again and these are how it is spent.
@router.post("/api/whatsapp/send/preview")
def whatsapp_send_preview(payload: WhatsAppSendPreviewRequest) -> dict[str, Any]:
    return _http(state.assistant.prepare_send(payload.chat, payload.text))


@router.post("/api/whatsapp/send/confirm")
def whatsapp_send_confirm(payload: WhatsAppSendConfirmRequest) -> dict[str, Any]:
    if not payload.confirmed:
        raise HTTPException(
            status_code=403,
            detail="Confirming a send needs confirmed=true; without an armed token there is nothing to confirm.",
        )
    return _http(state.assistant.confirm_send(payload.token))


@router.post("/api/whatsapp/send/cancel")
def whatsapp_send_cancel() -> dict[str, Any]:
    return state.assistant.cancel_send()
