"""HTTP surface for real keyboard and mouse control.

Mounted in ``main.py`` with two lines, the same way the file and browser router
is mounted, so it never clashes with the chat route:

    from jarvis.api.desktop_input_api import router as desktop_input_router
    app.include_router(desktop_input_router)

Every route runs through the same ``InputController`` the chat path uses, so the
permission tiers, the secure-desktop and password-field refusals, the coordinate
bounds and the audit trail are identical whichever way the action is asked for.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from jarvis.core.config import settings
from jarvis.screen.input import (
    INPUT_ACTIONS,
    MAX_CLICKS,
    MAX_KEYS_PER_COMBO,
    MAX_SCROLL_NOTCHES,
    MAX_TEXT_LENGTH,
    InputController,
)
from jarvis.security.audit import AuditLog
from jarvis.security.permissions import describe_tiers

router = APIRouter()

# Same database file as the chat path and the other routers, so one audit trail
# records every input action whoever asked for it.
audit = AuditLog(settings.data_dir / "jarvis.sqlite3")
pc_input = InputController(audit=audit)


class TypeRequest(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_TEXT_LENGTH)


class ClickRequest(BaseModel):
    x: int = Field(ge=-100_000, le=100_000)
    y: int = Field(ge=-100_000, le=100_000)
    button: Literal["left", "right", "middle"] = "left"
    clicks: int = Field(default=1, ge=1, le=MAX_CLICKS)


class KeysRequest(BaseModel):
    combo: str = Field(min_length=1, max_length=80)


class ScrollRequest(BaseModel):
    amount: int = Field(ge=-MAX_SCROLL_NOTCHES, le=MAX_SCROLL_NOTCHES)


class DragRequest(BaseModel):
    x1: int = Field(ge=-100_000, le=100_000)
    y1: int = Field(ge=-100_000, le=100_000)
    x2: int = Field(ge=-100_000, le=100_000)
    y2: int = Field(ge=-100_000, le=100_000)
    button: Literal["left", "right", "middle"] = "left"
    duration_ms: int = Field(default=400, ge=60, le=5000)


def _http(result: dict[str, Any]) -> dict[str, Any]:
    status = result.get("status")
    if status == "refused":
        raise HTTPException(status_code=403, detail=result.get("message") or "Refused.")
    if status == "failed":
        raise HTTPException(status_code=409, detail=result.get("message") or "Failed.")
    return result


@router.get("/api/desktop/input/pointer")
def input_pointer() -> dict[str, Any]:
    """Where the pointer is and how big the screen is, so the model can aim."""
    return _http(pc_input.pointer())


@router.post("/api/desktop/input/type")
def input_type(payload: TypeRequest) -> dict[str, Any]:
    return _http(pc_input.type_text(payload.text))


@router.post("/api/desktop/input/click")
def input_click(payload: ClickRequest) -> dict[str, Any]:
    return _http(pc_input.click(payload.x, payload.y, payload.button, payload.clicks))


@router.post("/api/desktop/input/keys")
def input_keys(payload: KeysRequest) -> dict[str, Any]:
    return _http(pc_input.press_keys(payload.combo))


@router.post("/api/desktop/input/scroll")
def input_scroll(payload: ScrollRequest) -> dict[str, Any]:
    return _http(pc_input.scroll(payload.amount))


@router.post("/api/desktop/input/drag")
def input_drag(payload: DragRequest) -> dict[str, Any]:
    return _http(pc_input.drag(payload.x1, payload.y1, payload.x2, payload.y2, payload.button, payload.duration_ms))


@router.get("/api/desktop/input/actions")
def input_actions() -> dict[str, Any]:
    """The input actions and their tier, read from the one permission boundary."""
    tiers = {
        row["tier"]: row["actions"]
        for row in describe_tiers()
    }
    return {
        "actions": [
            {"action": action, "tier": next(tier for tier, names in tiers.items() if action in names)}
            for action in INPUT_ACTIONS
        ],
        "limits": {
            "max_text_length": MAX_TEXT_LENGTH,
            "max_scroll_notches": MAX_SCROLL_NOTCHES,
            "max_keys_per_combo": MAX_KEYS_PER_COMBO,
            "max_clicks": MAX_CLICKS,
        },
        "confirmation_required": False,
        "refused_contexts": ["secure_desktop", "password_field", "out_of_bounds"],
    }
