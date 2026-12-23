"""The second model backend, set from the interface instead of a file.

He pastes the key once here. It is stored in ``data/secrets.env`` (mode 0600), never in
the tree, and every answer this module gives carries the masked form only - four
characters, four bullets, four characters - which is enough to tell two keys apart and
useless for anything else. The key is never echoed, never logged, and never included in
a status body.

Two routes plus one that clears it:

* ``GET /api/ai/provider`` - is it configured, which endpoint, masked key, and the
  models the endpoint lists (the same call the self-check makes).
* ``POST /api/ai/provider`` - save a key, rebuild the provider, and answer with the
  masked form and whether the endpoint answers.
* ``DELETE /api/ai/provider`` - forget it.

The rebuild matters: a key saved here has to take effect in the running app, not on the
next start, or he would paste it and see no change.
"""
from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from jarvis.core.secrets import ALLOWED, SecretStore, mask_list, split_keys

KEY_NAME = "FREEMODEL_API_KEY"


class ProviderRequest(BaseModel):
    # One key, or several separated by commas or newlines. Long enough to be a key,
    # short enough that a pasted file is refused rather than stored.
    api_key: str = Field(min_length=8, max_length=4000)
    base_url: str = Field(default="", max_length=200)


def build_router(store: SecretStore, *, rebuild: Callable[[], Any] | None = None,
                 provider: Callable[[], Any] | None = None) -> APIRouter:
    router = APIRouter()

    def _current() -> Any:
        return provider() if callable(provider) else None

    def _compatible(current: Any) -> Any:
        """The compatible backend inside whatever shape the app is running.

        It can be the provider itself, a ChainProvider behind Groq, or either of those
        wrapped by the resilient provider - so every level is looked at instead of
        assuming one.
        """
        if current is None:
            return None
        candidates: list[Any] = [current]
        primary = getattr(current, "primary", None)
        if primary is not None:
            candidates.append(primary)
        for item in list(getattr(current, "providers", []) or []) + list(
                getattr(primary, "providers", []) or []):
            candidates.append(item)
        for item in candidates:
            # A wrapper reports its primary's name too: the one that matters is the
            # one that can list models and hold keys.
            if getattr(item, "name", "") == "freemodel" and hasattr(item, "models"):
                return item
        return None

    def _probe() -> dict[str, Any]:
        """Ask the configured backend what it lists, so the answer is a fact."""
        target = _compatible(_current())
        if target is None or not hasattr(target, "models"):
            return {"ok": False, "reason": "not_configured"}
        try:
            models = tuple(target.models(timeout=8.0))
        except Exception as exc:  # noqa: BLE001 - the failure is the answer
            return {"ok": False, "reason": str(exc)[:200]}
        return {"ok": True, "models": list(models[:12]), "count": len(models),
                "model_in_use": str(getattr(target, "model", "") or (models[0] if models else ""))}

    def _target() -> Any:
        return _compatible(_current())

    @router.get("/api/ai/provider")
    def provider_status() -> dict[str, Any]:
        keys = store.keys(KEY_NAME)
        target = _target()
        base_url = str(getattr(target, "base_url", "") or "")
        # The provider may hold keys that came from .env rather than from this store,
        # so "configured" is the union of the two, and the probe follows it.
        live = target is not None and bool(getattr(target, "configured", False))
        return {
            "configured": bool(keys) or live,
            "masked": mask_list(",".join(keys)),
            "keys": [mask_list(key) for key in keys],
            "count": len(keys),
            "active_index": int(getattr(target, "active_index", 0) or 0),
            "keys_usable": (len(target.usable_keys())
                            if target is not None and hasattr(target, "usable_keys") else 0),
            "base_url": base_url,
            "probe": _probe() if (keys or live) else {"ok": False, "reason": "no_key"},
            "local_only": True,
        }

    @router.post("/api/ai/provider")
    def provider_save(payload: ProviderRequest) -> dict[str, Any]:
        keys = split_keys(payload.api_key)
        if not keys:
            raise HTTPException(status_code=400, detail="An API key is required.")
        if any(len(key) < 8 for key in keys):
            raise HTTPException(status_code=400,
                                detail="One of those does not look like an API key.")
        store.set(KEY_NAME, ",".join(keys))
        if payload.base_url.strip():
            # A different OpenAI-compatible endpoint: the address is configuration too,
            # so it is stored beside the key rather than in the tree.
            try:
                store.set("FREEMODEL_BASE_URL", payload.base_url.strip())
            except ValueError:
                pass
        if callable(rebuild):
            rebuild()
        # The masked form only: the key he pasted is never sent back.
        answer = provider_status()
        answer["saved"] = True
        answer["line"] = (
            "اتخزن {} مفتاح ({}). الشغال دلوقتي: {} من {}. {}".format(
                answer["count"], answer["masked"],
                answer["active_index"] + 1, answer["count"],
                "الموديل بيرد." if (answer.get("probe") or {}).get("ok")
                else "بس لسه مش بيرد: " + str((answer.get("probe") or {}).get("reason", ""))[:120],
            )
        )
        return answer

    @router.delete("/api/ai/provider")
    def provider_clear() -> dict[str, Any]:
        removed = store.clear(KEY_NAME)
        if callable(rebuild):
            rebuild()
        return {"deleted": bool(removed), "configured": bool(store.get(KEY_NAME)),
                "allowed": list(ALLOWED), "local_only": True}

    return router
