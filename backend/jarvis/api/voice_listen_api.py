"""HTTP control for the wake-word listener.

Four routes, all local, none of which touch the microphone themselves:

    POST /api/voice/listen/start   ask the listener to begin (returns at once)
    POST /api/voice/listen/stop    stop it and release the microphone
    GET  /api/voice/listen/status  state, device, last transcript, last error
    GET  /api/voice/listen/events  server-sent events: state changes and partials

The listener is built once in ``main.py`` and handed here with
``build_listen_router(listener)``, the same way the provider router is built
from the provider, so the routes and the background thread act on one object.
Tests pass a fake listener through the same function.
"""
from __future__ import annotations

import asyncio
import queue
import time
from typing import Any, AsyncIterator

import logging

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from jarvis.voice.listen_state import (
    HEARTBEAT_SECONDS,
    ListenEvent,
    format_sse,
    heartbeat_sse,
)

# The store publishes from the listener's thread into a plain queue; the stream
# polls it instead of blocking a worker thread, so a closed tab is noticed at
# once and the event loop is never held.
POLL_SECONDS = 0.1

_LOG = logging.getLogger(__name__)


def refusal_line(status: dict[str, Any]) -> str:
    """The one line that says why the listener would not start.

    Three different failures used to arrive as the same bare 503: a missing
    package, a wake-word or speech model that is not where the code looks, and a
    microphone that will not open. They are not the same problem and they are not
    fixed the same way, so the line names which one it is.
    """
    cause = str(status.get("cause") or "").strip()
    if cause:
        return cause
    missing = [str(item) for item in (status.get("missing") or []) if str(item).strip()]
    if missing:
        return "missing dependency or model: " + "; ".join(missing)
    error = str(status.get("error") or status.get("last_error") or "").strip()
    if error:
        return error
    return "the listener refused to start and gave no reason"


def build_listen_router(listener: Any) -> APIRouter:
    """Routes bound to one listener object."""

    router = APIRouter(tags=["voice"])

    @router.post("/api/voice/listen/start")
    def listen_start() -> dict[str, Any]:
        """Start the listener. A refusal is a 503 whose body says which failure it was."""
        status = listener.start()
        if status.get("state") == "error":
            cause = refusal_line(status)
            _LOG.warning("POST /api/voice/listen/start -> 503: %s", cause)
            raise HTTPException(
                status_code=503,
                detail={
                    "cause": cause,
                    "reason": "missing_dependency" if "missing dependency or model" in cause else "device_unavailable",
                    **status,
                },
            )
        return status

    @router.post("/api/voice/listen/stop")
    def listen_stop() -> dict[str, Any]:
        return listener.stop()

    @router.get("/api/voice/listen/status")
    def listen_status() -> dict[str, Any]:
        """Always answerable, even when nothing is installed and nothing is running."""
        return listener.status()

    @router.get("/api/voice/listen/events")
    async def listen_events(request: Request) -> StreamingResponse:
        return StreamingResponse(
            event_stream(listener, request),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-store",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return router


async def event_stream(listener: Any, request: Request | None = None) -> AsyncIterator[str]:
    """Yield the current state, then every event the listener publishes.

    The first frame is a snapshot, so a tab that connects late still draws the
    right state without waiting for the next change. A comment line every
    ``HEARTBEAT_SECONDS`` keeps proxies and the browser from closing an idle
    stream. The subscriber is removed when the client goes away.
    """
    store = listener.store
    subscriber = store.subscribe()
    try:
        yield format_sse(ListenEvent("state", listener.status(), event_id="0"))
        last_write = time.monotonic()
        while True:
            if request is not None and await _disconnected(request):
                return
            try:
                event = subscriber.get_nowait()
            except queue.Empty:
                event = None
            if event is not None:
                yield format_sse(event)
                last_write = time.monotonic()
                continue
            if time.monotonic() - last_write >= HEARTBEAT_SECONDS:
                yield heartbeat_sse()
                last_write = time.monotonic()
            await asyncio.sleep(POLL_SECONDS)
    finally:
        store.unsubscribe(subscriber)


async def _disconnected(request: Request) -> bool:
    try:
        return await request.is_disconnected()
    except Exception:  # pragma: no cover - a fake request in tests
        return False
