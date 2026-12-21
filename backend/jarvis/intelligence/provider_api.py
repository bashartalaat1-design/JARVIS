"""Read-only API surface for the AI provider layer."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter


def providers_payload(provider: Any) -> dict[str, Any]:
    """Configuration view of the provider layer: what exists, what is active, no secrets."""
    return provider.providers_report()


def build_router(provider: Any) -> APIRouter:
    router = APIRouter()

    @router.get("/api/ai/providers")
    def ai_providers() -> dict[str, Any]:
        return providers_payload(provider)

    return router
