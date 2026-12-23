"""HTTP surface for the phone: the pairing form the panel needs, and the buttons.

Built with a router factory and mounted in ``main.py`` with the ``PhoneService`` the
app already built, so the pairing the panel performs is the same pairing chat
reports on, and a screenshot taken from a button lands in the same folder as one
taken from a sentence.

The pairing route is deliberately a plain request/response with its own short
timeout: the six-digit code on the phone expires in seconds, so this is one live
step in the page, not a job queued for later.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from jarvis.android import describe as phone_describe
from jarvis.android.service import PhoneService


class PhonePairRequest(BaseModel):
    host: str = Field(min_length=7, max_length=64)
    port: str = Field(default="", max_length=6)
    code: str = Field(min_length=4, max_length=12)
    # The connect port from "IP address & Port", a different number from the pairing
    # port. Optional: when it is empty the app asks the phone over mDNS and falls
    # back to 5555, and says which port it needs if none of them works.
    connect_port: str = Field(default="", max_length=6)


class PhoneConnectRequest(BaseModel):
    port: str = Field(default="", max_length=6)
    host: str = Field(default="", max_length=64)


class PhoneCommandRequest(BaseModel):
    tool: str = Field(min_length=3, max_length=32)
    argument: str = Field(default="", max_length=200)
    text: str = Field(default="", max_length=500)


def _http(result: dict[str, Any], *, arabic: bool = True) -> dict[str, Any]:
    result = dict(result)
    result["reply"] = phone_describe.describe(result, arabic=arabic)
    status = result.get("status")
    if status == "refused":
        raise HTTPException(status_code=403, detail=result["reply"])
    if status == "failed":
        raise HTTPException(status_code=409, detail=result["reply"])
    return result


def build_router(service: PhoneService) -> APIRouter:
    router = APIRouter()

    @router.get("/api/android/status")
    def phone_status() -> dict[str, Any]:
        result = service.status()
        result["reply"] = phone_describe.describe(result, arabic=True)
        result["saved"] = {key: service.store.load().get(key, "") for key in ("host", "address", "model")}
        result["pair_help"] = phone_describe.pair_help(arabic=True)
        return result

    @router.post("/api/android/pair")
    def phone_pair(payload: PhonePairRequest) -> dict[str, Any]:
        """Pair with the code the phone is showing right now, then connect."""
        result = service.pair(payload.host, payload.port or "0", payload.code, payload.connect_port)
        return _http(result)

    @router.post("/api/android/connect")
    def phone_connect(payload: PhoneConnectRequest | None = None) -> dict[str, Any]:
        body = payload or PhoneConnectRequest()
        return _http(service.connect(body.port, body.host))

    @router.post("/api/android/forget")
    def phone_forget() -> dict[str, Any]:
        return _http(service.forget())

    @router.post("/api/android/command")
    def phone_command(payload: PhoneCommandRequest) -> dict[str, Any]:
        return _http(service.run_tool(payload.tool, payload.argument, payload.text))

    return router
