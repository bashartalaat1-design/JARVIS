"""HTTP surface for the television: the panel's buttons, on the same service as chat.

Built with a router factory and mounted in ``main.py`` with the ``TvService`` the app
already built, so a pairing started from the panel is the same attempt chat reports
on, and a volume change from a button writes the same audit row as the sentence.

The panel needs three things chat does not: discovery (to show what is on the
network before anything is paired), a pairing call that waits for the answer while
the page shows "press Allow on the TV", and the saved address to display.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from jarvis.tv import describe as tv_describe
from jarvis.tv.service import TvService


class TvPairRequest(BaseModel):
    host: str = Field(default="", max_length=64)
    # Kept for the one-shot blocking call, which chat does not use: the panel never
    # waits, because a browser gives up on a request long before a TV prompt expires.
    wait_seconds: int = Field(default=32, ge=5, le=60)


class TvCommandRequest(BaseModel):
    tool: str = Field(min_length=3, max_length=32)
    argument: str = Field(default="", max_length=200)
    text: str = Field(default="", max_length=500)


def _http(result: dict[str, Any], *, arabic: bool = True) -> dict[str, Any]:
    """The same result the chat path gets, plus the sentence, with the HTTP code."""
    result = dict(result)
    result["reply"] = tv_describe.describe(result, arabic=arabic)
    status = result.get("status")
    if status == "refused":
        raise HTTPException(status_code=403, detail=result["reply"])
    if status == "failed":
        raise HTTPException(status_code=409, detail=result["reply"])
    return result


def build_router(service: TvService) -> APIRouter:
    router = APIRouter()

    @router.get("/api/tv/status")
    def tv_status() -> dict[str, Any]:
        result = service.status()
        result["reply"] = tv_describe.describe(result, arabic=True)
        result["saved"] = {key: service.saved().get(key, "") for key in ("host", "name", "paired_at")}
        result["pairing"] = service.pairing_state()
        return result

    @router.get("/api/tv/find")
    def tv_find(timeout: float = 3.0) -> dict[str, Any]:
        return _http(service.find(timeout=max(1.0, min(6.0, timeout))))

    @router.post("/api/tv/pair")
    def tv_pair(payload: TvPairRequest) -> dict[str, Any]:
        """Start one pairing attempt and answer at once, exactly like the chat path.

        This used to wait for the TV inside the request, and a browser gives up on a
        request long before a thirty-second prompt expires: the page then showed a
        transport error ("did not receive a valid HTTP response") that had nothing to
        do with the TV. Now the route only connects and sends the register, which is
        fast and is the part that decides whether a prompt exists at all, and the
        wait happens on the server. The page reads GET /api/tv/pairing for how it
        ended. The chat path uses the same two halves, so both behave the same.
        """
        started = service.start_pairing(payload.host, wait_seconds=float(payload.wait_seconds))
        if "status" in started:
            # The socket never came up, or nothing was found: that is the answer, and
            # it carries what the search and the port probe saw.
            result = started
        else:
            result = {
                "status": "ok",
                "action": "tv.pair",
                "reason": "",
                "message": "",
                "detail": {
                    "waiting": started.get("state") == "waiting",
                    "prompt_shown": bool(started.get("register_sent")),
                    "register_sent": bool(started.get("register_sent")),
                    "host": started.get("host", ""),
                    "state": started.get("state", ""),
                    "started": True,
                },
            }
        result["reply"] = tv_describe.describe(result, arabic=True)
        detail = result.get("detail") or {}
        # The invite is the "press Allow now" line, and only when the register really
        # left on a live socket.
        if result.get("status") == "ok" and detail.get("register_sent"):
            result["invite"] = tv_describe.pair_invite(
                arabic=True, host=str(detail.get("host", "") or payload.host)
            )
        else:
            result["invite"] = ""
        return result

    @router.get("/api/tv/pairing")
    def tv_pairing() -> dict[str, Any]:
        """How the attempt the page started ended, or that it is still waiting."""
        state = service.pairing_state()
        line = ""
        if state.get("state") == "waiting":
            line = "لسه مستني موافقتك على شاشة التلفزيون."
        elif state.get("state") == "paired":
            line = "اتربط. من دلوقتي الأوامر بتشتغل من غير سؤال."
        elif state.get("state") in {"pair_timeout", "pair_declined"}:
            line = tv_describe.describe(
                {"status": "failed", "action": "tv.pair", "reason": state["state"],
                 "detail": {"waited_seconds": state.get("waited_seconds", 0)}},
                arabic=True,
            )
        return {"pairing": state, "reply": line}

    @router.post("/api/tv/pair/cancel")
    def tv_pair_forget() -> dict[str, Any]:
        return _http(service.forget())

    @router.post("/api/tv/command")
    def tv_command(payload: TvCommandRequest) -> dict[str, Any]:
        return _http(service.run_tool(payload.tool, payload.argument, payload.text))

    return router
