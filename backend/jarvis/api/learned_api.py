"""HTTP surface for the actions JARVIS learned from him.

Mounted with the same ``LearnedActionStore`` the chat turn writes to, so the list
the interface shows and the list that answers a later request are one list.
``GET /api/learned_actions`` lists them, ``DELETE /api/learned_actions/{key}``
forgets one, and ``DELETE /api/learned_actions?confirm=all`` forgets all of them;
the query parameter is required so a mistyped URL cannot wipe the list.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from jarvis.memory.learned import LearnedActionStore


def build_router(store: LearnedActionStore) -> APIRouter:
    router = APIRouter()

    @router.get("/api/learned_actions")
    def learned_list() -> dict[str, Any]:
        items = store.all()
        return {
            "count": len(items),
            "learned_actions": [item.as_dict() for item in items],
            "local_only": True,
        }

    @router.delete("/api/learned_actions/{action_key}")
    def learned_forget(action_key: str) -> dict[str, Any]:
        if not store.forget(action_key):
            raise HTTPException(status_code=404, detail="No learned action has that key.")
        return {"deleted": True, "count": len(store.all())}

    @router.delete("/api/learned_actions")
    def learned_clear(confirm: str = Query(default="")) -> dict[str, Any]:
        if confirm.strip().lower() != "all":
            raise HTTPException(status_code=400, detail="Pass confirm=all to forget every learned action.")
        removed = store.clear()
        return {"deleted": removed, "count": 0}

    return router
