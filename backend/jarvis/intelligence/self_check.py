"""One structured request with the real schema, so a bad model is caught in a second.

The failure this exists for: the configured model changed under the app, every
structured turn came back empty, and the first person to find out was the user at
his desk. This sends the exact schema the chat route sends, through the exact
provider chain, and answers in one line: which provider, which model, how long, and
what came back.

It is deliberately small and side-effect free: no conversation is written, no tool
runs, and the question it asks is one that cannot be mistaken for his.
"""
from __future__ import annotations

import time
from typing import Any

SELF_CHECK_MESSAGE = "Reply with one short sentence saying the connection works."
SELF_CHECK_OPTIONS = {"num_ctx": 2048, "num_predict": 900, "temperature": 0.0}


def run(provider: Any, *, timeout: float | None = None) -> dict[str, Any]:
    """Send one structured request with the real schema, and report what happened."""
    from jarvis.intelligence.assistant import AssistantTurn  # noqa: PLC0415 - lazy, avoids a cycle

    started = time.monotonic()
    name = str(getattr(provider, "name", "") or "")
    model = str(getattr(provider, "model", "") or "")
    try:
        raw = provider.structured_chat(
            messages=[
                {"role": "system", "content": "You are a self-check. Answer in one short sentence."},
                {"role": "user", "content": SELF_CHECK_MESSAGE},
            ],
            schema=AssistantTurn.model_json_schema(),
            options=dict(SELF_CHECK_OPTIONS),
            timeout=timeout,
        )
        turn = AssistantTurn.model_validate(raw)
    except Exception as exc:  # noqa: BLE001 - the failure is the report
        return {
            "ok": False,
            "provider": str(getattr(exc, "provider", "") or name),
            "model": model,
            "seconds": round(time.monotonic() - started, 2),
            "empty": bool(getattr(exc, "empty", False)),
            "error": str(exc)[:300],
        }
    return {
        "ok": True,
        "provider": name,
        "model": model,
        "seconds": round(time.monotonic() - started, 2),
        "reply_chars": len(turn.reply),
        "tool": turn.tool,
        "structured": True,
    }


def run_chain(provider: Any, *, timeout: float | None = None) -> dict[str, Any]:
    """Every model in the provider's chain, one structured request each.

    One GET then says what his key can actually reach, instead of one model at a
    time and a guess. A provider without a chain is just itself.
    """
    models = list(getattr(provider, "model_chain", ()) or [getattr(provider, "model", "")])
    rows: list[dict[str, Any]] = []
    for model in [name for name in models if name]:
        single = provider
        try:
            with_model = getattr(provider, "with_model", None)
            if callable(with_model):
                single = with_model(model)
        except Exception:  # noqa: BLE001 - a provider that cannot be copied is checked as-is
            single = provider
        result = run(single, timeout=timeout)
        rows.append({**result, "model": model})
    usable = [row for row in rows if row.get("ok")]
    return {
        "ok": bool(usable),
        "provider": str(getattr(provider, "name", "")),
        "configured_model": str(getattr(provider, "model", "")),
        "usable_model": str(usable[0]["model"]) if usable else "",
        "models": rows,
    }


def line(result: dict[str, Any], *, arabic: bool = True) -> str:
    """The report as one sentence, for a route that returns text."""
    if result.get("ok"):
        if arabic:
            return f"تمام: {result.get('provider')} ({result.get('model')}) رد بـJSON سليم في {result.get('seconds')} ثانية."
        return f"OK: {result.get('provider')} ({result.get('model')}) answered valid JSON in {result.get('seconds')}s."
    reason = str(result.get("error") or "")
    if arabic:
        return f"فشل: {result.get('provider')} ({result.get('model')}) — {reason}"
    return f"Failed: {result.get('provider')} ({result.get('model')}) - {reason}"
