"""HTTP surface for one-shot reminders.

Built with a router factory and mounted in ``main.py`` with the service the app
already built, the same way the routines, provider and listener routers are
mounted. That keeps one ``ReminderService`` behind chat and behind the routes: a
reminder set by talking and a reminder set from the panel are the same row, with
the same clock and the same wording.

The last route is a stream rather than a read: ``GET /api/reminders/events`` holds
one connection open and pushes each fired reminder as it happens, so the page can
show it and speak it through the voice route it already calls. A reminder that
nobody hears is not a reminder, and polling the list would make it late by however
long the poll interval is.

The reminders themselves live in the sqlite file the audit log and the memory use,
so they survive a restart.
"""
from __future__ import annotations

import json
import queue
from datetime import datetime, timedelta
from typing import Any, Iterator

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from jarvis.reminders.service import (
    MAX_DELAY_SECONDS,
    MAX_TEXT_CHARS,
    ReminderScheduler,
    ReminderService,
)

# How often the stream sends a comment line so a proxy, a browser or a sleeping
# laptop notices the connection is still meant to be open.
HEARTBEAT_SECONDS = 15


class ReminderCreateRequest(BaseModel):
    """One reminder from the panel: the words, and when it should be said."""

    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)
    # An ISO time ("2026-12-22T21:00", with or without an offset), or a delay in
    # seconds. One of the two, so the caller says which clock it is using.
    due_at: str = Field(default="", max_length=40)
    in_seconds: int | None = Field(default=None, ge=0, le=MAX_DELAY_SECONDS)
    conversation_id: str = Field(default="default", min_length=1, max_length=64)


def _http(result: dict[str, Any]) -> dict[str, Any]:
    status = result.get("status")
    if status == "refused":
        raise HTTPException(status_code=403, detail=result.get("message") or "Refused.")
    if status == "failed":
        raise HTTPException(status_code=409, detail=result.get("message") or "Failed.")
    return result


def _due_at(payload: ReminderCreateRequest) -> datetime:
    """The moment the panel asked for, in his local time."""
    if payload.in_seconds is not None:
        return datetime.now().astimezone() + timedelta(seconds=int(payload.in_seconds))
    if not payload.due_at.strip():
        raise HTTPException(status_code=400, detail="Give a due_at time or in_seconds.")
    try:
        moment = datetime.fromisoformat(payload.due_at.strip())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="due_at is not an ISO time.") from exc
    if moment.tzinfo is None:
        moment = moment.astimezone()
    return moment


def _event_stream(service: ReminderService) -> Iterator[str]:
    """One reminder per server-sent event, with a comment line when it is quiet."""
    subscriber = service.subscribe()
    try:
        yield ": connected\n\n"
        while True:
            try:
                event = subscriber.get(timeout=HEARTBEAT_SECONDS)
            except queue.Empty:
                yield ": keep-alive\n\n"
                continue
            if event is None:
                break
            yield f"event: reminder\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
    finally:
        service.unsubscribe(subscriber)


def build_router(service: ReminderService, scheduler: ReminderScheduler | None = None) -> APIRouter:
    router = APIRouter()

    @router.get("/api/reminders")
    def reminders_list(include_fired: bool = Query(default=False)) -> dict[str, Any]:
        payload = _http(service.list(include_fired=include_fired))
        payload["scheduler"] = {
            "running": bool(scheduler.running) if scheduler is not None else False,
            "tick_seconds": scheduler.tick_seconds if scheduler is not None else 0,
            "listening": service.subscriber_count,
        }
        return payload

    @router.post("/api/reminders")
    def reminders_add(payload: ReminderCreateRequest) -> dict[str, Any]:
        return _http(service.add(payload.text, _due_at(payload), conversation_id=payload.conversation_id))

    @router.delete("/api/reminders/{reminder_id}")
    def reminders_cancel(reminder_id: str) -> dict[str, Any]:
        return _http(service.cancel(reminder_id))

    @router.get("/api/reminders/events")
    def reminders_events() -> StreamingResponse:
        """The stream the page listens on; each fired reminder arrives once."""
        return StreamingResponse(
            _event_stream(service),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-store",
                "Connection": "keep-alive",
                # nginx and friends buffer by default, which would hold a reminder
                # until the connection closes.
                "X-Accel-Buffering": "no",
            },
        )

    return router
