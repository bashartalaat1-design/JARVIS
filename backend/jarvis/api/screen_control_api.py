"""HTTP surface for finding a control by name and clicking it.

Mounted in ``main.py`` the same way the input router is mounted. Both routes go
through the same ``ControlActions`` object the chat path uses, so the secure
desktop check, the password-field check, the disabled/invisible refusal, the
screen bounds and the audit rows are identical whichever way it is asked for.
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from jarvis.core.config import settings
from jarvis.screen.control_actions import ACTION_CLICK_CONTROL, ACTION_FIND, MAX_CLICKS, ControlActions
from jarvis.screen.input import InputController
from jarvis.security.audit import AuditLog
from jarvis.security.permissions import describe_tiers

router = APIRouter()

audit = AuditLog(settings.data_dir / "jarvis.sqlite3")
pc_input = InputController(audit=audit)
control_actions = ControlActions(pc_input, audit=audit)


class ControlClickRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    button: Literal["left", "right", "middle"] = "left"
    clicks: int = Field(default=1, ge=1, le=MAX_CLICKS)


def _http(result: dict[str, Any]) -> dict[str, Any]:
    status = result.get("status")
    if status == "refused":
        raise HTTPException(status_code=403, detail=result.get("message") or "Refused.")
    if status in {"failed", "ocr_unavailable"}:
        raise HTTPException(status_code=409, detail=result.get("message") or "Failed.")
    return result


@router.get("/api/screen/find")
def screen_find(text: str = Query(min_length=1, max_length=120)) -> dict[str, Any]:
    """What on the window in front matches this name. Read-only."""
    return _http(control_actions.find(text))


@router.post("/api/screen/click")
def screen_click(payload: ControlClickRequest) -> dict[str, Any]:
    return _http(control_actions.click(payload.name, payload.button, payload.clicks))


@router.get("/api/screen/click/actions")
def screen_click_actions() -> dict[str, Any]:
    """The two actions and their tier, read from the one permission boundary."""
    rows = {row["tier"]: row["actions"] for row in describe_tiers()}
    return {
        "actions": [
            {"action": action, "tier": next(tier for tier, names in rows.items() if action in names)}
            for action in (ACTION_FIND, ACTION_CLICK_CONTROL)
        ],
        "limits": {"max_clicks": MAX_CLICKS},
        "confirmation_required": False,
        "refused_contexts": ["secure_desktop", "password_field", "control_disabled", "control_not_visible"],
    }
