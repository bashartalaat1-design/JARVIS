from __future__ import annotations

import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from jarvis.intelligence.prompts import CHAT_SYSTEM_PROMPT, build_system_prompt

__all__ = [
    "CHAT_SYSTEM_PROMPT",
    "OllamaProvider",
    "OllamaUnavailable",
    "history_messages",
]


# What the conversation history may cost, in tokens, on one request.
#
# The prompt and the tool schema are fixed and already close to the whole of a
# small model's budget; history is the part that grows without limit, and it was
# costing about 3,200 tokens on a twenty-turn conversation. Groq's free tier is
# 8,000 tokens a minute, so one request was most of a minute's allowance. 1,200
# leaves room for the answer and keeps two or three real turns of context.
HISTORY_TOKEN_BUDGET = 1200
# One message is never cut in half: a truncated sentence is worse context than a
# message that was left out. This is only the ceiling for a single message.
MAX_HISTORY_MESSAGE_CHARS = 1800
# Tokens are estimated, not counted: Arabic runs about three characters to a
# token and English about four, and three is the safe side of both.
CHARS_PER_TOKEN = 3


def estimate_tokens(text: str) -> int:
    """A deliberate over-estimate of what a piece of text costs the model."""
    return max(1, len(str(text or "")) // CHARS_PER_TOKEN)


def bounded_history(
    history: list[dict[str, str]] | None,
    budget: int = HISTORY_TOKEN_BUDGET,
) -> list[dict[str, str]]:
    """The newest turns of the conversation that fit in ``budget`` tokens.

    Whole messages only, newest first, and the order is restored before they are
    sent: the oldest turn is dropped rather than a message being cut in half.
    """
    kept: list[dict[str, str]] = []
    spent = 0
    for item in reversed(list(history or [])):
        role = item.get("role")
        content = item.get("content", "")
        if role not in {"user", "assistant"} or not isinstance(content, str) or not content.strip():
            continue
        cost = estimate_tokens(content)
        if kept and spent + cost > budget:
            break
        if cost > budget:
            # One message bigger than the whole budget: it goes alone, bounded.
            kept.append({"role": role, "content": content[:MAX_HISTORY_MESSAGE_CHARS]})
            break
        kept.append({"role": role, "content": content[:MAX_HISTORY_MESSAGE_CHARS]})
        spent += cost
    kept.reverse()
    return kept


def history_messages(history: list[dict[str, str]] | None) -> list[dict[str, str]]:
    """Normalize stored conversation history into provider-safe chat messages."""
    return bounded_history(history)


class OllamaUnavailable(RuntimeError):
    """Raised when the local Ollama service or requested model is unavailable."""


class OllamaProvider:
    name = "ollama"
    is_cloud = False

    def __init__(self, base_url: str, model: str, timeout: int = 120):
        self.base_url = base_url.rstrip("/")
        self.model = model.strip() or "qwen2.5:3b"
        self.timeout = timeout

    def _request(
        self,
        path: str,
        payload: dict[str, Any] | None = None,
        timeout: int | float | None = None,
    ) -> dict[str, Any]:
        data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = Request(
            f"{self.base_url}{path}",
            data=data,
            headers={"Content-Type": "application/json"} if data is not None else {},
            method="POST" if data is not None else "GET",
        )
        try:
            with urlopen(request, timeout=timeout or self.timeout) as response:
                result = json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise OllamaUnavailable(f"Could not reach local Ollama: {exc}") from exc
        if not isinstance(result, dict):
            raise OllamaUnavailable("Ollama returned an unexpected response.")
        return result

    def status(self) -> dict[str, Any]:
        try:
            result = self._request("/api/tags", timeout=4)
            models = [
                item.get("name", "")
                for item in result.get("models", [])
                if isinstance(item, dict) and item.get("name")
            ]
            return {
                "provider": "ollama",
                "connected": True,
                "model": self.model,
                "model_available": self.model in models,
                "available_models": models,
            }
        except OllamaUnavailable as exc:
            return {
                "provider": "ollama",
                "connected": False,
                "model": self.model,
                "model_available": False,
                "available_models": [],
                "error": str(exc),
            }

    @staticmethod
    def _history_messages(history: list[dict[str, str]] | None) -> list[dict[str, str]]:
        return history_messages(history)

    def chat(
        self,
        message: str,
        history: list[dict[str, str]] | None = None,
        max_tokens: int = 384,
        system_prompt: str | None = None,
        timeout: float | None = None,
    ) -> str:
        """Single-turn chat. /api/chat uses AssistantBrain instead, which supplies its own prompt."""
        prompt = system_prompt or CHAT_SYSTEM_PROMPT
        messages = [{"role": "system", "content": prompt}]
        messages.extend(self._history_messages(history))
        messages.append({"role": "user", "content": message})
        result = self._request(
            "/api/chat",
            {
                "model": self.model,
                "stream": False,
                "messages": messages,
                "options": {"num_ctx": 4096, "num_predict": max(64, min(max_tokens, 512)), "temperature": 0.5},
            },
            timeout=int(timeout) if timeout else None,
        )
        message_data = result.get("message")
        reply = message_data.get("content") if isinstance(message_data, dict) else None
        if not isinstance(reply, str) or not reply.strip():
            raise OllamaUnavailable("Ollama returned an empty response.")
        return reply.strip()

    def structured_chat(
        self,
        messages: list[dict[str, str]],
        schema: dict[str, Any],
        options: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        result = self._request(
            "/api/chat",
            {
                "model": self.model,
                "stream": False,
                "messages": messages,
                "format": schema,
                "options": options or {"num_ctx": 4096, "num_predict": 700, "temperature": 0.1},
            },
            timeout=int(timeout) if timeout else None,
        )
        message_data = result.get("message")
        content = message_data.get("content") if isinstance(message_data, dict) else None
        if not isinstance(content, str) or not content.strip():
            raise OllamaUnavailable("Ollama returned an empty structured response.")
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError as exc:
            raise OllamaUnavailable("Ollama returned invalid JSON for a structured response.") from exc
        if not isinstance(parsed, dict):
            raise OllamaUnavailable("Ollama returned a structured response that was not an object.")
        return parsed
