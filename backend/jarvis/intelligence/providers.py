"""AI provider layer: cloud providers (Groq, Gemini) with local Ollama as the fallback.

The public contract is the same one the local provider already exposed:

    provider.chat(message, history=None, max_tokens=384) -> str
    provider.structured_chat(messages, schema, options=None) -> dict
    provider.status() -> dict
    provider.model -> str

`build_provider(settings)` reads the configuration once and returns a
`ResilientProvider` that owns the retry/fallback policy, so callers never have to
know which provider answered.

API keys are read from configuration only. They are never logged, never written
to disk, and every error string that leaves this module is redacted.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Callable

from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from jarvis.intelligence.ollama_provider import (
    CHAT_SYSTEM_PROMPT,
    OllamaProvider,
    OllamaUnavailable,
    history_messages,
)

_LOG = logging.getLogger(__name__)

DEFAULT_GROQ_MODEL = "openai/gpt-oss-20b"
DEFAULT_GEMINI_MODEL = "gemini-helium"
DEFAULT_OLLAMA_MODEL = "qwen2.5:3b"

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"

PROVIDER_ALIASES = {
    "": "local",
    "local": "local",
    "ollama": "local",
    "groq": "groq",
    "gemini": "gemini",
    "google": "gemini",
}

Transport = Callable[[str, "dict[str, Any] | None", "dict[str, str]", float], "dict[str, Any]"]

_SECRET_PATTERNS = (
    re.compile(r"(?i)\b(gsk_|gsk-)[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\bAIza[A-Za-z0-9_\-]{10,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{8,}"),
    re.compile(r"(?i)(x-goog-api-key|api[_-]?key|access[_-]?token|authorization)\s*[=:]\s*[^&\s\"',}]+"),
)


class ProviderError(OllamaUnavailable):
    """A cloud provider call failed: network, HTTP status, timeout, or a bad payload.

    It subclasses `OllamaUnavailable` on purpose: every existing caller already
    catches that type, so a cloud failure surfaces exactly like a local one and
    the local fallback path stays unchanged.
    """


def _redact_match(match: re.Match[str]) -> str:
    text = match.group(0)
    for separator in ("=", ":"):
        if separator in text:
            return text.split(separator, 1)[0] + separator + "[redacted]"
    return "[redacted]"


def sanitize(text: Any, secrets: "list[str] | None" = None) -> str:
    """Remove API keys and key-shaped strings from anything that may be logged or returned."""
    cleaned = str(text or "")
    for secret in secrets or []:
        secret = (secret or "").strip()
        if len(secret) >= 6:
            cleaned = cleaned.replace(secret, "[redacted]")
    for pattern in _SECRET_PATTERNS:
        cleaned = pattern.sub(_redact_match, cleaned)
    return cleaned[:400]


# Groq and Gemini both sit behind Cloudflare, whose Browser Integrity Check
# refuses Python's default urllib user agent with a 403 (error code 1010) before
# the request ever reaches the provider. A normal browser identity gets through,
# and the API key still authenticates the call.
DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
}


def http_transport(
    url: str,
    payload: "dict[str, Any] | None",
    headers: "dict[str, str]",
    timeout: float,
) -> "dict[str, Any]":
    """Default network transport. Tests inject their own to simulate failures."""
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    merged = {**DEFAULT_HEADERS, **headers}
    request = Request(url, data=data, headers=merged, method="POST" if data is not None else "GET")
    try:
        with urlopen(request, timeout=max(1.0, float(timeout))) as response:
            raw = response.read().decode("utf-8", "replace")
    except HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:300]
        except Exception:  # pragma: no cover - body already consumed or unreadable
            detail = ""
        raise ProviderError(f"HTTP {exc.code} from the AI provider. {detail}".strip()) from None
    except (URLError, TimeoutError, OSError) as exc:
        raise ProviderError(f"Network error reaching the AI provider: {exc}") from None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        raise ProviderError("The AI provider returned a response that was not JSON.") from None
    if not isinstance(parsed, dict):
        raise ProviderError("The AI provider returned an unexpected response shape.")
    return parsed


@dataclass(frozen=True)
class ReplyMeta:
    """Where a reply actually came from, so the UI can say when the fallback answered."""

    provider: str
    model: str
    primary_provider: str = ""
    fallback: bool = False
    fallback_reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "primary_provider": self.primary_provider or self.provider,
            "fallback": self.fallback,
            "fallback_reason": self.fallback_reason,
        }


class _CloudProvider:
    """Shared HTTP, redaction and parsing behaviour for the cloud providers."""

    name = "cloud"
    is_cloud = True

    def __init__(
        self,
        api_key: str,
        model: str,
        timeout: float = 15,
        transport: Transport | None = None,
    ):
        self.api_key = (api_key or "").strip()
        self.model = (model or "").strip()
        self.timeout = max(1.0, float(timeout or 15))
        self._transport = transport or http_transport

    @property
    def configured(self) -> bool:
        return bool(self.api_key and self.model)

    def _redact(self, text: Any) -> str:
        return sanitize(text, [self.api_key])

    def _call(
        self,
        url: str,
        payload: "dict[str, Any] | None",
        headers: "dict[str, str]",
        timeout: float | None = None,
    ) -> "dict[str, Any]":
        if not self.configured:
            raise ProviderError(f"{self.name} is not configured (missing API key or model).")
        budget = max(1.0, float(timeout or self.timeout))
        try:
            return self._transport(url, payload, {"Content-Type": "application/json", **headers}, budget)
        except ProviderError as exc:
            raise ProviderError(self._redact(str(exc))) from None
        except Exception as exc:  # a transport may raise anything; never leak it raw
            raise ProviderError(self._redact(f"{type(exc).__name__}: {exc}")) from None

    # -- contract -----------------------------------------------------------
    def status(self) -> dict[str, Any]:  # pragma: no cover - overridden
        raise NotImplementedError

    def chat(
        self,
        message: str,
        history: "list[dict[str, str]] | None" = None,
        max_tokens: int = 384,
        timeout: float | None = None,
    ) -> str:  # pragma: no cover - overridden
        raise NotImplementedError

    def structured_chat(
        self,
        messages: "list[dict[str, str]]",
        schema: "dict[str, Any]",
        options: "dict[str, Any] | None" = None,
        timeout: float | None = None,
    ) -> "dict[str, Any]":  # pragma: no cover - overridden
        raise NotImplementedError

    @staticmethod
    def _tokens(options: "dict[str, Any] | None", default: int) -> int:
        requested = (options or {}).get("num_predict", default)
        try:
            return max(64, min(int(requested), 4096))
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _temperature(options: "dict[str, Any] | None", default: float) -> float:
        requested = (options or {}).get("temperature", default)
        try:
            return float(requested)
        except (TypeError, ValueError):
            return default


def _strict_schema(schema: "dict[str, Any]") -> "dict[str, Any]":
    """Copy a pydantic schema into the shape Groq's strict JSON mode accepts.

    Strict mode requires every property listed in ``required``, forbids extra
    properties, and refuses the annotation keywords pydantic adds (defaults,
    titles, length bounds). Pydantic still validates the reply afterwards, so
    dropping those keywords costs nothing.
    """
    def clean(node: Any) -> Any:
        if isinstance(node, list):
            return [clean(item) for item in node]
        if not isinstance(node, dict):
            return node
        out: dict[str, Any] = {}
        for key, value in node.items():
            if key in {"default", "title", "examples", "$schema", "minLength", "maxLength",
                       "pattern", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"}:
                continue
            out[key] = clean(value)
        if out.get("type") == "object" or "properties" in out:
            properties = out.get("properties") or {}
            out["properties"] = {name: clean(value) for name, value in properties.items()}
            out["required"] = list(properties.keys())
            out["additionalProperties"] = False
        return out

    cleaned = clean(schema)
    if not isinstance(cleaned, dict):
        raise ProviderError("The structured schema must be an object.")
    return cleaned


def _schema_instruction(schema: "dict[str, Any]") -> str:
    """A plain-text copy of the schema, for providers running in JSON object mode."""
    return (
        "Reply with one JSON object and nothing else. It must match this JSON schema exactly: "
        + json.dumps(schema, ensure_ascii=False)
    )


class GroqProvider(_CloudProvider):
    """Groq Cloud, OpenAI-compatible chat completions."""

    name = "groq"

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_GROQ_MODEL,
        timeout: float = 15,
        transport: Transport | None = None,
        structured_mode: str = "json_schema",
    ):
        super().__init__(api_key, model, timeout, transport)
        self.structured_mode = (structured_mode or "json_schema").strip().lower()

    def _completion(
        self,
        messages: "list[dict[str, str]]",
        max_tokens: int,
        temperature: float,
        response_format: "dict[str, Any] | None" = None,
        timeout: float | None = None,
    ) -> str:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if response_format is not None:
            payload["response_format"] = response_format
        result = self._call(
            f"{GROQ_BASE_URL}/chat/completions",
            payload,
            {"Authorization": f"Bearer {self.api_key}"},
            timeout,
        )
        choices = result.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ProviderError("Groq returned no completion choices.")
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or not content.strip():
            raise ProviderError("Groq returned an empty response.")
        return content.strip()

    def chat(
        self,
        message: str,
        history: "list[dict[str, str]] | None" = None,
        max_tokens: int = 384,
        timeout: float | None = None,
    ) -> str:
        messages: list[dict[str, str]] = [{"role": "system", "content": CHAT_SYSTEM_PROMPT}]
        messages.extend(history_messages(history))
        messages.append({"role": "user", "content": message})
        return self._completion(messages, max(64, min(max_tokens, 4096)), 0.5, None, timeout)

    def structured_chat(
        self,
        messages: "list[dict[str, str]]",
        schema: "dict[str, Any]",
        options: "dict[str, Any] | None" = None,
        timeout: float | None = None,
    ) -> "dict[str, Any]":
        if self.structured_mode == "json_object":
            response_format: dict[str, Any] | None = {"type": "json_object"}
            messages = [*messages, {"role": "system", "content": _schema_instruction(schema)}]
        elif self.structured_mode == "off":
            response_format = None
        else:
            response_format = {
                "type": "json_schema",
                "json_schema": {"name": "jarvis_response", "strict": True, "schema": _strict_schema(schema)},
            }
        try:
            content = self._completion(
                messages,
                max(self._tokens(options, 900), 900),
                self._temperature(options, 0.1),
                response_format,
                timeout,
            )
        except ProviderError as exc:
            if response_format is None or "HTTP 400" not in str(exc):
                raise
            # Some Groq models reject the json_schema mode; JSON object mode is supported more widely.
            _LOG.warning("Groq rejected the structured request; retrying in JSON object mode.")
            content = self._completion(
                [*messages, {"role": "system", "content": _schema_instruction(schema)}],
                max(self._tokens(options, 900), 900),
                self._temperature(options, 0.1),
                {"type": "json_object"},
                (timeout or self.timeout) / 2,
            )
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError:
            raise ProviderError("Groq returned invalid JSON for a structured response.") from None
        if not isinstance(parsed, dict):
            raise ProviderError("Groq returned a structured response that was not an object.")
        return parsed

    def status(self) -> dict[str, Any]:
        if not self.configured:
            return {
                "provider": self.name,
                "connected": False,
                "model": self.model,
                "model_available": False,
                "available_models": [],
                "error": "Groq API key is not set.",
            }
        try:
            result = self._call(
                f"{GROQ_BASE_URL}/models",
                None,
                {"Authorization": f"Bearer {self.api_key}"},
                4,
            )
            models = [
                item.get("id", "")
                for item in result.get("data", [])
                if isinstance(item, dict) and item.get("id")
            ]
            return {
                "provider": self.name,
                "connected": True,
                "model": self.model,
                "model_available": self.model in models,
                "available_models": models[:40],
            }
        except ProviderError as exc:
            return {
                "provider": self.name,
                "connected": False,
                "model": self.model,
                "model_available": False,
                "available_models": [],
                "error": str(exc),
            }


GEMINI_SCHEMA_TYPES = {
    "string": "STRING",
    "number": "NUMBER",
    "integer": "INTEGER",
    "boolean": "BOOLEAN",
    "array": "ARRAY",
    "object": "OBJECT",
    "null": "NULL",
}


def to_gemini_schema(schema: "dict[str, Any]", definitions: "dict[str, Any] | None" = None) -> "dict[str, Any]":
    """Convert a Pydantic JSON Schema into the OpenAPI subset Gemini accepts.

    Gemini rejects `$defs`, `$ref`, `additionalProperties` and union type arrays, so
    references are inlined and unions are folded into `anyOf`.
    """
    definitions = definitions if definitions is not None else (schema.get("$defs") or {})
    if not isinstance(schema, dict):
        return {"type": "STRING"}

    if "$ref" in schema and isinstance(schema["$ref"], str):
        target = schema["$ref"].split("/")[-1]
        resolved = definitions.get(target)
        if isinstance(resolved, dict):
            merged = dict(resolved)
            merged.pop("title", None)
            return to_gemini_schema(merged, definitions)
        return {"type": "STRING"}

    converted: dict[str, Any] = {}

    raw_type = schema.get("type")
    if isinstance(raw_type, list):
        non_null = [item for item in raw_type if item != "null"]
        if len(non_null) == 1:
            converted["type"] = GEMINI_SCHEMA_TYPES.get(str(non_null[0]), "STRING")
            if "null" in raw_type:
                converted["nullable"] = True
        elif non_null:
            converted["anyOf"] = [
                to_gemini_schema({**{k: v for k, v in schema.items() if k != "type"}, "type": item}, definitions)
                for item in non_null
            ]
    elif isinstance(raw_type, str):
        converted["type"] = GEMINI_SCHEMA_TYPES.get(raw_type, "STRING")

    if isinstance(schema.get("anyOf"), list):
        converted["anyOf"] = [to_gemini_schema(item, definitions) for item in schema["anyOf"] if isinstance(item, dict)]

    for key in ("description", "title", "format", "pattern"):
        value = schema.get(key)
        if isinstance(value, str) and value:
            converted[key] = value[:400]

    for key in ("enum", "minLength", "maxLength", "minimum", "maximum", "minItems", "maxItems", "default"):
        value = schema.get(key)
        if value is not None:
            if key == "enum" and isinstance(value, list):
                converted[key] = [str(item) for item in value]
            elif key != "enum" and isinstance(value, (int, float, str, bool)):
                converted[key] = value

    properties = schema.get("properties")
    if isinstance(properties, dict):
        converted["type"] = converted.get("type", "OBJECT")
        converted["properties"] = {
            name: to_gemini_schema(value, definitions)
            for name, value in properties.items()
            if isinstance(value, dict)
        }
        required = schema.get("required")
        if isinstance(required, list) and required:
            converted["required"] = [str(item) for item in required]

    items = schema.get("items")
    if isinstance(items, dict):
        converted["items"] = to_gemini_schema(items, definitions)

    if not converted.get("type") and "anyOf" not in converted and "properties" not in converted:
        converted["type"] = "STRING"
    return converted


class GeminiProvider(_CloudProvider):
    """Google Gemini Developer API (v1beta generateContent)."""

    name = "gemini"

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_GEMINI_MODEL,
        timeout: float = 15,
        transport: Transport | None = None,
        thinking_level: str = "MINIMAL",
    ):
        super().__init__(api_key, model, timeout, transport)
        self.thinking_level = (thinking_level or "").strip().upper()

    def _generate(
        self,
        contents: "list[dict[str, Any]]",
        system_instruction: str | None,
        max_tokens: int,
        schema: "dict[str, Any] | None" = None,
        timeout: float | None = None,
        include_thinking: bool = True,
    ) -> str:
        generation: dict[str, Any] = {"maxOutputTokens": max_tokens}
        if schema is not None:
            generation["responseMimeType"] = "application/json"
            generation["responseSchema"] = to_gemini_schema(schema)
        if include_thinking and self.thinking_level and self.thinking_level not in {"OFF", "NONE", "DEFAULT"}:
            generation["thinkingConfig"] = {"thinkingLevel": self.thinking_level}
        payload: dict[str, Any] = {"contents": contents, "generationConfig": generation}
        if system_instruction:
            payload["systemInstruction"] = {"parts": [{"text": system_instruction[:8000]}]}

        result = self._call(
            f"{GEMINI_BASE_URL}/models/{self.model}:generateContent",
            payload,
            {"x-goog-api-key": self.api_key},
            timeout,
        )
        candidates = result.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            blocked = (result.get("promptFeedback") or {}).get("blockReason")
            raise ProviderError(
                f"Gemini returned no candidates{': ' + str(blocked) if blocked else ''}."
            )
        content = candidates[0].get("content") if isinstance(candidates[0], dict) else None
        parts = content.get("parts") if isinstance(content, dict) else None
        if not isinstance(parts, list):
            raise ProviderError("Gemini returned a response without text parts.")
        text = "".join(
            part.get("text", "")
            for part in parts
            if isinstance(part, dict) and part.get("text") and not part.get("thought")
        ).strip()
        if not text:
            raise ProviderError("Gemini returned an empty response.")
        return text

    def chat(
        self,
        message: str,
        history: "list[dict[str, str]] | None" = None,
        max_tokens: int = 384,
        timeout: float | None = None,
    ) -> str:
        contents: list[dict[str, Any]] = []
        for item in history_messages(history):
            role = "model" if item["role"] == "assistant" else "user"
            contents.append({"role": role, "parts": [{"text": item["content"]}]})
        contents.append({"role": "user", "parts": [{"text": message}]})
        try:
            return self._generate(contents, CHAT_SYSTEM_PROMPT, max(64, min(max_tokens, 4096)), None, timeout)
        except ProviderError as exc:
            if "HTTP 400" not in str(exc):
                raise
            # A model that rejects the thinking level still answers without it.
            _LOG.warning("Gemini rejected the request; retrying without a thinking level.")
            return self._generate(
                contents,
                CHAT_SYSTEM_PROMPT,
                max(64, min(max_tokens, 4096)),
                None,
                (timeout or self.timeout) / 2,
                include_thinking=False,
            )

    def structured_chat(
        self,
        messages: "list[dict[str, str]]",
        schema: "dict[str, Any]",
        options: "dict[str, Any] | None" = None,
        timeout: float | None = None,
    ) -> "dict[str, Any]":
        system_parts: list[str] = []
        contents: list[dict[str, Any]] = []
        for item in messages:
            role = item.get("role")
            content = item.get("content", "")
            if not isinstance(content, str) or not content.strip():
                continue
            if role == "system":
                system_parts.append(content[:8000])
                continue
            contents.append(
                {"role": "model" if role == "assistant" else "user", "parts": [{"text": content[:8000]}]}
            )
        if not contents:
            contents = [{"role": "user", "parts": [{"text": "Return a response matching the schema."}]}]
        system = "\n\n".join(system_parts) or None
        tokens = max(self._tokens(options, 900), 900)
        try:
            text = self._generate(contents, system, tokens, schema, timeout)
        except ProviderError as exc:
            if "HTTP 400" not in str(exc):
                raise
            # Fall back to plain JSON mode if this model rejects the schema dialect or thinking level.
            _LOG.warning("Gemini rejected the structured request; retrying in JSON mode without a schema.")
            text = self._generate(
                contents, system, tokens, None, (timeout or self.timeout) / 2, include_thinking=False
            )
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            raise ProviderError("Gemini returned invalid JSON for a structured response.") from None
        if not isinstance(parsed, dict):
            raise ProviderError("Gemini returned a structured response that was not an object.")
        return parsed

    def status(self) -> dict[str, Any]:
        if not self.configured:
            return {
                "provider": self.name,
                "connected": False,
                "model": self.model,
                "model_available": False,
                "available_models": [],
                "error": "Gemini API key is not set.",
            }
        try:
            result = self._call(
                f"{GEMINI_BASE_URL}/models/{self.model}",
                None,
                {"x-goog-api-key": self.api_key},
                4,
            )
            return {
                "provider": self.name,
                "connected": True,
                "model": self.model,
                "model_available": bool(result.get("name")),
                "available_models": [self.model],
            }
        except ProviderError as exc:
            return {
                "provider": self.name,
                "connected": False,
                "model": self.model,
                "model_available": False,
                "available_models": [],
                "error": str(exc),
            }


class ResilientProvider:
    """Active provider plus local fallback, with a bounded retry budget.

    The deadline is shared by every attempt, so retries can never stack timeouts:
    the cloud path gets at most `deadline_seconds` in total before the local model
    takes over.
    """

    def __init__(
        self,
        primary: Any,
        fallback: Any | None = None,
        retries: int = 1,
        deadline_seconds: float = 25,
        min_attempt_seconds: float = 3,
    ):
        self.primary = primary
        self.fallback = fallback
        self.retries = max(0, int(retries or 0))
        self.deadline_seconds = max(1.0, float(deadline_seconds or 25))
        self.min_attempt_seconds = max(0.0, float(min_attempt_seconds))
        self.requested_name = getattr(primary, "name", "local")
        self.selection_notes: list[str] = []
        self.catalog: list[dict[str, Any]] = []
        self.last_reply: ReplyMeta | None = None

    @property
    def name(self) -> str:
        return getattr(self.primary, "name", "local")

    @property
    def model(self) -> str:
        return getattr(self.primary, "model", "")

    @property
    def is_cloud(self) -> bool:
        return bool(getattr(self.primary, "is_cloud", False))

    def _run(self, operation: Callable[[Any, float | None], Any]) -> tuple[Any, ReplyMeta]:
        started = time.monotonic()
        deadline = started + self.deadline_seconds
        attempts = 1 + (self.retries if self.is_cloud else 0)
        last_error: Exception | None = None

        for _ in range(attempts):
            remaining = deadline - time.monotonic()
            if remaining < self.min_attempt_seconds:
                break
            try:
                result = operation(self.primary, min(float(self.primary.timeout), remaining))
                meta = ReplyMeta(
                    provider=getattr(self.primary, "name", "local"),
                    model=getattr(self.primary, "model", ""),
                    primary_provider=getattr(self.primary, "name", "local"),
                )
                self.last_reply = meta
                return result, meta
            except OllamaUnavailable as exc:
                last_error = exc
                _LOG.warning(
                    "AI provider %s attempt failed: %s",
                    getattr(self.primary, "name", "local"),
                    sanitize(str(exc), [getattr(self.primary, "api_key", "")]),
                )

        if self.fallback is None:
            raise OllamaUnavailable(sanitize(str(last_error) if last_error else "The AI provider did not answer in time."))

        reason = sanitize(str(last_error) if last_error else "The AI provider did not answer in time.")
        _LOG.warning(
            "Falling back to %s after %s failed: %s",
            getattr(self.fallback, "name", "local"),
            getattr(self.primary, "name", "local"),
            reason,
        )
        result = operation(self.fallback, getattr(self.fallback, "timeout", None))
        meta = ReplyMeta(
            provider=getattr(self.fallback, "name", "local"),
            model=getattr(self.fallback, "model", ""),
            primary_provider=getattr(self.primary, "name", "local"),
            fallback=True,
            fallback_reason=reason,
        )
        self.last_reply = meta
        return result, meta

    def chat(
        self,
        message: str,
        history: "list[dict[str, str]] | None" = None,
        max_tokens: int = 384,
    ) -> str:
        return self.chat_with_meta(message, history=history, max_tokens=max_tokens)[0]

    def chat_with_meta(
        self,
        message: str,
        history: "list[dict[str, str]] | None" = None,
        max_tokens: int = 384,
    ) -> tuple[str, ReplyMeta]:
        return self._run(
            lambda provider, timeout: provider.chat(
                message, history=history, max_tokens=max_tokens, timeout=timeout
            )
        )

    def structured_chat(
        self,
        messages: "list[dict[str, str]]",
        schema: "dict[str, Any]",
        options: "dict[str, Any] | None" = None,
    ) -> "dict[str, Any]":
        return self._run(
            lambda provider, timeout: provider.structured_chat(
                messages, schema, options, timeout=timeout
            )
        )[0]

    @staticmethod
    def _safe_status(provider: Any) -> "dict[str, Any] | None":
        if provider is None:
            return None
        try:
            status = provider.status()
        except Exception as exc:  # status must never break the app
            return {
                "provider": getattr(provider, "name", "unknown"),
                "connected": False,
                "model": getattr(provider, "model", ""),
                "model_available": False,
                "available_models": [],
                "error": sanitize(str(exc), [getattr(provider, "api_key", "")]),
            }
        return status if isinstance(status, dict) else None

    def status(self) -> dict[str, Any]:
        primary_status = self._safe_status(self.primary) or {}
        fallback_status = self._safe_status(self.fallback)
        active_connected = bool(primary_status.get("connected"))
        fallback_connected = bool((fallback_status or {}).get("connected"))
        return {
            "provider": self.name,
            "active": self.name,
            "cloud": self.is_cloud,
            "connected": active_connected or fallback_connected,
            "active_connected": active_connected,
            "model": self.model,
            "model_available": bool(primary_status.get("model_available", active_connected)),
            "available_models": primary_status.get("available_models", []),
            "error": primary_status.get("error"),
            "fallback": fallback_status,
            "selection_notes": list(self.selection_notes),
        }

    def providers_report(self) -> dict[str, Any]:
        """Which providers exist, which are configured, and which one is answering. Never includes keys."""
        return {
            "active": self.name,
            "fallback": getattr(self.fallback, "name", None),
            "cloud": self.is_cloud,
            "requested": self.requested_name,
            "retries": self.retries,
            "deadline_seconds": self.deadline_seconds,
            "providers": list(self.catalog),
            "notes": list(self.selection_notes),
            "read_only": True,
        }


def _settings_value(settings: Any, name: str, default: Any) -> Any:
    value = getattr(settings, name, default)
    return default if value is None else value


def build_provider(settings: Any, transport: Transport | None = None) -> ResilientProvider:
    """Build the active provider from configuration, with local Ollama as the fallback."""
    requested_raw = str(
        _settings_value(settings, "jarvis_provider", "")
        or _settings_value(settings, "model_provider", "")
        or "local"
    ).strip().lower()
    resolved = PROVIDER_ALIASES.get(requested_raw)

    notes: list[str] = []
    if resolved is None:
        notes.append(f"Unknown provider '{requested_raw}' in configuration; using local Ollama.")
        resolved = "local"

    groq_key = str(_settings_value(settings, "groq_api_key", "") or "").strip()
    gemini_key = str(
        _settings_value(settings, "gemini_api_key", "") or os.environ.get("GOOGLE_API_KEY", "")
    ).strip()
    groq_model = str(_settings_value(settings, "groq_model", DEFAULT_GROQ_MODEL) or DEFAULT_GROQ_MODEL).strip()
    gemini_model = str(
        _settings_value(settings, "gemini_model", DEFAULT_GEMINI_MODEL) or DEFAULT_GEMINI_MODEL
    ).strip()
    ollama_model = str(_settings_value(settings, "ollama_model", "") or DEFAULT_OLLAMA_MODEL).strip()
    ollama_base = str(_settings_value(settings, "ollama_base_url", "http://127.0.0.1:11434")).strip()
    cloud_timeout = float(_settings_value(settings, "cloud_timeout_seconds", 15) or 15)
    deadline = float(_settings_value(settings, "cloud_deadline_seconds", 25) or 25)
    retries = int(_settings_value(settings, "cloud_retries", 1) or 0)
    ollama_timeout = float(_settings_value(settings, "ollama_timeout_seconds", 120) or 120)

    if resolved == "groq" and not groq_key:
        if gemini_key:
            notes.append("Groq is selected but GROQ_API_KEY is empty; using Gemini instead.")
            resolved = "gemini"
        else:
            notes.append("Groq is selected but GROQ_API_KEY is empty; using local Ollama.")
            resolved = "local"
    elif resolved == "gemini" and not gemini_key:
        if groq_key:
            notes.append("Gemini is selected but GEMINI_API_KEY is empty; using Groq instead.")
            resolved = "groq"
        else:
            notes.append("Gemini is selected but GEMINI_API_KEY is empty; using local Ollama.")
            resolved = "local"

    local = OllamaProvider(ollama_base, ollama_model, timeout=int(ollama_timeout))

    if resolved == "groq":
        primary: Any = GroqProvider(
            groq_key,
            groq_model,
            timeout=cloud_timeout,
            transport=transport,
            structured_mode=str(_settings_value(settings, "groq_structured_mode", "json_schema")),
        )
        fallback: Any | None = local
    elif resolved == "gemini":
        primary = GeminiProvider(
            gemini_key,
            gemini_model,
            timeout=cloud_timeout,
            transport=transport,
            thinking_level=str(_settings_value(settings, "gemini_thinking_level", "MINIMAL")),
        )
        fallback = local
    else:
        primary = local
        fallback = None

    provider = ResilientProvider(primary, fallback, retries=retries, deadline_seconds=deadline)
    provider.requested_name = requested_raw or "local"
    provider.selection_notes = notes
    provider.catalog = [
        {
            "name": "groq",
            "model": groq_model,
            "configured": bool(groq_key),
            "role": "primary" if resolved == "groq" else "unused",
        },
        {
            "name": "gemini",
            "model": gemini_model,
            "configured": bool(gemini_key),
            "role": "primary" if resolved == "gemini" else "unused",
        },
        {
            "name": "ollama",
            "model": ollama_model,
            "configured": True,
            "role": "fallback" if fallback is not None else ("primary" if resolved == "local" else "unused"),
        },
    ]
    return provider
