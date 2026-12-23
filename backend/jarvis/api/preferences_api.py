"""HTTP surface for the standing instructions he saved.

Mounted in ``main.py`` with the same ``PreferenceStore`` the chat turn writes to,
so the list the interface shows and the list the prompt carries are one list.

Three routes, all local:

* ``GET /api/preferences`` - everything saved, newest first, with the sentence he
  said and where it came from.
* ``DELETE /api/preferences/{key}`` - forget one.
* ``DELETE /api/preferences?confirm=all`` - forget all of them. The query
  parameter is required so a mistyped URL cannot wipe the list.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from jarvis.memory.preferences import PreferenceStore


def build_router(store: PreferenceStore) -> APIRouter:
    router = APIRouter()

    @router.get("/api/preferences")
    def preferences_list() -> dict[str, Any]:
        items = store.all()
        return {
            "count": len(items),
            "preferences": [item.as_dict() for item in items],
            "local_only": True,
        }

    @router.delete("/api/preferences/{preference_key}")
    def preferences_delete(preference_key: str) -> dict[str, Any]:
        if not store.delete(preference_key):
            raise HTTPException(status_code=404, detail="No saved preference has that key.")
        return {"deleted": True, "count": len(store.all())}

    @router.delete("/api/preferences")
    def preferences_clear(confirm: str = Query(default="")) -> dict[str, Any]:
        if confirm.strip().lower() != "all":
            raise HTTPException(
                status_code=400,
                detail="Pass confirm=all to forget every saved preference.",
            )
        removed = store.clear()
        return {"deleted": removed, "count": 0}

    return router
