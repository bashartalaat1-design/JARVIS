"""HTTP surface for saved routines.

Built with a router factory and mounted in ``main.py`` with the service the app
already built, the same way the provider and listener routers are mounted. That
keeps one ``RoutineService`` behind chat and behind the routes: the confirm-tier
pause, the never-tier refusal at save time and the audit rows are one set of
rules, not two.

The routines themselves live in the sqlite file the audit log and the memory use,
so they survive a restart.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from jarvis.routines.service import (
    MAX_COMMAND_CHARS,
    MAX_TITLE_CHARS,
    MAX_WHEN_CHARS,
    RoutineScheduler,
    RoutineService,
)


class RoutineCreateRequest(BaseModel):
    command: str = Field(min_length=1, max_length=MAX_COMMAND_CHARS)
    schedule: str = Field(min_length=1, max_length=MAX_WHEN_CHARS)
    title: str = Field(default="", max_length=MAX_TITLE_CHARS)


class RoutineDeleteRequest(BaseModel):
    reference: str = Field(min_length=1, max_length=MAX_TITLE_CHARS)


def _http(result: dict[str, Any]) -> dict[str, Any]:
    status = result.get("status")
    if status == "refused":
        raise HTTPException(status_code=403, detail=result.get("message") or "Refused.")
    if status == "failed":
        raise HTTPException(status_code=409, detail=result.get("message") or "Failed.")
    return result


def build_router(service: RoutineService, scheduler: RoutineScheduler | None = None) -> APIRouter:
    router = APIRouter()

    @router.get("/api/routines")
    def routines_list() -> dict[str, Any]:
        payload = _http(service.list())
        payload["scheduler"] = {
            "running": bool(scheduler.running) if scheduler is not None else False,
            "tick_seconds": scheduler.tick_seconds if scheduler is not None else 0,
            "waiting_for_confirmation": sorted(service.pending),
        }
        return payload

    @router.post("/api/routines")
    def routines_add(payload: RoutineCreateRequest) -> dict[str, Any]:
        return _http(service.add(payload.command, payload.schedule, title=payload.title))

    @router.delete("/api/routines")
    def routines_delete(payload: RoutineDeleteRequest) -> dict[str, Any]:
        return _http(service.delete(payload.reference))

    @router.delete("/api/routines/{routine_id}")
    def routines_delete_by_id(routine_id: str) -> dict[str, Any]:
        return _http(service.delete(routine_id))

    @router.post("/api/routines/{routine_id}/confirm")
    def routines_confirm(routine_id: str) -> dict[str, Any]:
        """His yes to a run that stopped at a confirm-tier step."""
        return _http(service.confirm(routine_id))

    @router.post("/api/routines/{routine_id}/run")
    def routines_run_now(routine_id: str) -> dict[str, Any]:
        """Run one routine immediately, through the same steps and tiers."""
        routine = service.store.get(routine_id)
        if routine is None:
            raise HTTPException(status_code=404, detail="Routine not found.")
        run = service.run(routine)
        return run.public()

    return router
