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

# The model a structured turn uses by default. It was openai/gpt-oss-20b, which is a
# reasoning model: given a JSON schema and a 420-token budget it spent the budget
# thinking and returned an EMPTY content field ("Groq returned an empty response" in
# his log), the turn fell through to the 3B local model, and chat ended in a bare
# 503. openai/gpt-oss-120b answers the same schema with the budget it is given, and
# the chain below it means a model this key cannot see never ends the turn.
# To run a reasoning model here instead, set GROQ_MODEL: the provider now sends
# reasoning_effort=low to that family and starts at STRUCTURED_TOKEN_FLOOR.
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
# The floor for one structured turn. A reasoning model can spend everything below
# this on thinking and answer with nothing, so the floor is not a suggestion: it is
# what the request asks for whatever the caller's num_predict says.
# A model that is not on his key answers HTTP 404 / model_not_found, and that must
# never end a turn while another model on the same key works. The chain is tried in
# order, starting from the configured model: the replacement Groq's own change feed
# names, its smaller sibling, and the small fast model that has been on every key.
GROQ_MODEL_CHAIN: tuple[str, ...] = (
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
    "llama-3.1-8b-instant",
)
# The console page that lists what his key can reach, for the one reply that has to
# tell him where to look.
GROQ_CONSOLE_URL = "https://console.groq.com/keys"

STRUCTURED_TOKEN_FLOOR = 900
# The budget for the one immediate retry after an empty answer.
STRUCTURED_RETRY_TOKENS = 1800
# Only these model families accept reasoning_effort; sending it to the others is a 400.
REASONING_MODEL_MARKERS = ("gpt-oss",)
REASONING_EFFORT = "low"
DEFAULT_GEMINI_MODEL = "gemini-helium"
DEFAULT_OLLAMA_MODEL = "qwen2.5:3b"

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
# The second backend he added. The address is configuration, not a constant: the
# provider reads the real one from settings and only falls back to this.
DEFAULT_OPENAI_COMPATIBLE_BASE_URL = "https://freemodel.in/v1"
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

    ``status`` and ``retry_after`` carry what the provider itself said about the
    failure: a 429 is a "wait, then try again", not a broken provider, and the
    provider usually says for how long.
    """

    def __init__(self, message: str, *, status: int = 0, retry_after: float = 0.0):
        super().__init__(message)
        self.status = int(status or 0)
        self.retry_after = max(0.0, float(retry_after or 0.0))


class ModelUnavailable(ProviderError):
    """Every model in the chain answered 404: this key has no usable model.

    Its own class because it needs a different sentence from a rate limit: nothing
    will work until he picks a model the key can actually reach, and the reply names
    the console page where he can see which those are.
    """

    reason = "model_unavailable"


class EmptyResponseError(ProviderError):
    """The provider answered, and the answer was empty.

    A different failure from a 429: the request was accepted and cost its tokens,
    and a reasoning model that spent the whole budget thinking returns exactly this.
    It is its own class so the caller can retry once with a bigger budget instead of
    waiting out a rate limit, and so a chat turn can name it rather than 503.
    """

    def __init__(self, message: str, *, provider: str = ""):
        super().__init__(message)
        self.provider = provider
        self.empty = True


class EmptyAnswerUnavailable(ProviderError):
    """An empty answer that survived the retry: named, not a bare 503."""

    def __init__(self, message: str, *, provider: str = "", reason: str = ""):
        super().__init__(message)
        self.provider = provider
        self.reason = reason
        self.empty = True


class HeavyRequestUnavailable(ProviderError):
    """A request a small local model cannot do, when the capable provider failed.

    A deck, a document or a piece of research needs the cloud model. Falling back
    to a 3B model on the laptop is how a turn "thinks" for two minutes and comes
    back with something wrong, so the fallback is refused and the caller says so
    in one line instead.
    """

    def __init__(self, message: str, *, provider: str = "", reason: str = ""):
        super().__init__(message)
        self.provider = provider
        self.reason = reason
        self.heavy = True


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


# A rate limit answers "wait, then ask again", and it says how long. Both the
# header and the body are read, because Groq sends the body hint and the header
# is not always there.
_RETRY_IN_SECONDS = re.compile(
    r"try again in\s*([0-9]+(?:\.[0-9]+)?)\s*(ms|milliseconds?|s|secs?|seconds?|m|mins?|minutes?)",
    re.IGNORECASE,
)


def retry_after_hint(text: str) -> float:
    """"Please try again in 4.065s" -> 4.065 seconds, in whatever unit it used."""
    match = _RETRY_IN_SECONDS.search(str(text or ""))
    if match is None:
        return 0.0
    try:
        value = float(match.group(1))
    except (TypeError, ValueError):
        return 0.0
    unit = match.group(2).lower()
    if unit.startswith("ms") or unit.startswith("milli"):
        return max(0.0, value / 1000.0)
    if unit in {"m", "min", "mins", "minute", "minutes"}:
        return max(0.0, value * 60.0)
    return max(0.0, value)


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
        header_hint = 0.0
        try:
            header_hint = float(str(exc.headers.get("Retry-After") or "").strip() or 0)
        except (TypeError, ValueError, AttributeError):
            header_hint = 0.0
        raise ProviderError(
            f"HTTP {exc.code} from the AI provider. {detail}".strip(),
            status=exc.code,
            retry_after=header_hint or retry_after_hint(detail),
        ) from None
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
            # Redaction keeps the status and the wait: a 429 is still a 429, and
            # the caller decides whether to wait based on them.
            raise ProviderError(
                self._redact(str(exc)),
                status=getattr(exc, "status", 0),
                retry_after=getattr(exc, "retry_after", 0.0),
            ) from None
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
        # Which model actually answered, and which ones this key refused.
        self.answered_by = model
        self.unavailable_models: tuple[str, ...] = ()

    @property
    def is_reasoning_model(self) -> bool:
        name = (self.model or "").lower()
        return any(marker in name for marker in REASONING_MODEL_MARKERS)

    def with_model(self, model: str) -> "GroqProvider":
        """The same key, pointed at one model: what the chain check needs."""
        return type(self)(
            self.api_key,
            str(model or self.model),
            getattr(self, "timeout", 15),
            getattr(self, "transport", None),
            getattr(self, "structured_mode", "json_schema"),
        )

    @property
    def model_chain(self) -> tuple[str, ...]:
        """The configured model first, then the rest of the chain, each once."""
        ordered: list[str] = []
        for name in (self.model, *GROQ_MODEL_CHAIN):
            clean = str(name or "").strip()
            if clean and clean not in ordered:
                ordered.append(clean)
        return tuple(ordered)

    @staticmethod
    def is_model_missing(exc: Exception) -> bool:
        """A 404 or a model_not_found: this key cannot see that model, the next may work."""
        text = str(exc).lower()
        return "404" in text or "model_not_found" in text or "does not exist" in text

    def _reasoning_for(self, model: str) -> bool:
        return any(marker in (model or "").lower() for marker in REASONING_MODEL_MARKERS)

    def _completion(
        self,
        messages: "list[dict[str, str]]",
        max_tokens: int,
        temperature: float,
        response_format: "dict[str, Any] | None" = None,
        timeout: float | None = None,
    ) -> str:
        result = None
        last: Exception | None = None
        for model in self.model_chain:
            payload: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "max_tokens": max_tokens,
                "temperature": temperature,
            }
            if response_format is not None:
                payload["response_format"] = response_format
            if self._reasoning_for(model):
                # Spend the thinking budget on the answer, not on deliberation.
                payload["reasoning_effort"] = REASONING_EFFORT
            try:
                result = self._call(
                    f"{GROQ_BASE_URL}/chat/completions",
                    payload,
                    {"Authorization": f"Bearer {self.api_key}"},
                    timeout,
                )
            except ProviderError as exc:
                last = exc
                if self.is_model_missing(exc):
                    # Not on this key. The next model in the chain may be, and a
                    # missing model must never end the turn on its own.
                    _LOG.warning("Groq has no model %s on this key; trying the next in the chain.", model)
                    self.unavailable_models = tuple(sorted({*self.unavailable_models, model}))
                    continue
                raise
            if model != self.model:
                self.answered_by = model
                _LOG.warning("Groq answered with the fallback model %s (configured: %s).", model, self.model)
            else:
                self.answered_by = model
            break
        if result is None:
            raise ModelUnavailable(
                f"no usable model on this key: tried {', '.join(self.model_chain)}"
            ) from last
        choices = result.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ProviderError("Groq returned no completion choices.")
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or not content.strip():
            raise EmptyResponseError(
                "Groq returned an empty answer" + (" (it spent the budget thinking)" if self.is_reasoning_model else ""),
                provider=self.name,
            )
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
        tokens = max(STRUCTURED_TOKEN_FLOOR, self._tokens(options, 700))
        try:
            content = self._completion(
                messages,
                tokens,
                self._temperature(options, 0.1),
                response_format,
                timeout,
            )
        except EmptyResponseError:
            # One immediate retry with a budget a reasoning model cannot eat. This is
            # not a rate limit: waiting would not help, and a bigger budget does.
            _LOG.warning(
                "Groq returned an empty structured answer from %s; retrying once with %d tokens.",
                self.model,
                max(STRUCTURED_RETRY_TOKENS, tokens * 2),
            )
            content = self._completion(
                messages,
                max(STRUCTURED_RETRY_TOKENS, tokens * 2),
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
                tokens,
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
            chain = [
                {"model": name, "available": name in models} for name in self.model_chain
            ]
            usable = next((row["model"] for row in chain if row["available"]), "")
            return {
                "provider": self.name,
                "connected": True,
                "model": self.model,
                "model_available": self.model in models,
                "chain": chain,
                "usable_model": usable,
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


class ProviderKeyState:
    """Where the key rotation got to, and which keys are done for today.

    He has several keys and a metered allowance on each. A key that runs out should
    not be tried again until tomorrow, and the position should survive a restart, so
    this is one small JSON file in the data folder - state, not a secret, and it
    holds the key's position and a short fingerprint, never the key itself.
    """

    def __init__(self, path: "Path | None" = None):
        from pathlib import Path as _Path

        from jarvis.core.config import settings as _settings

        self.path = _Path(path or (_settings.data_dir / "provider_state.json"))

    def load(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return raw if isinstance(raw, dict) else {}

    def save(self, data: dict[str, Any]) -> None:
        import os

        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    @staticmethod
    def fingerprint(key: str) -> str:
        """A stable, useless-on-its-own label for one key: never the key."""
        import hashlib

        return hashlib.sha256(str(key or "").encode("utf-8")).hexdigest()[:12]

    @staticmethod
    def today() -> str:
        from datetime import date

        return date.today().isoformat()

    def active_index(self, name: str) -> int:
        return int(self.load().get(f"{name}_active", 0) or 0)

    def set_active(self, name: str, index: int) -> None:
        data = self.load()
        data[f"{name}_active"] = int(index)
        self.save(data)

    def retired(self, name: str) -> set[str]:
        """The fingerprints that are out of allowance today."""
        data = self.load().get(f"{name}_retired") or {}
        today = self.today()
        return {key for key, day in data.items() if str(day) == today}

    def retire(self, name: str, key: str) -> None:
        data = self.load()
        block = dict(data.get(f"{name}_retired") or {})
        today = self.today()
        # Yesterday's entries are dropped here, which is what "for the rest of the
        # day" means: tomorrow the key is simply available again.
        block = {fingerprint: day for fingerprint, day in block.items() if str(day) == today}
        block[self.fingerprint(key)] = today
        data[f"{name}_retired"] = block
        self.save(data)

    def reset(self, name: str) -> None:
        data = self.load()
        data.pop(f"{name}_active", None)
        data.pop(f"{name}_retired", None)
        self.save(data)


class OpenAICompatibleProvider(GroqProvider):
    """A second OpenAI-compatible endpoint, tried after Groq.

    Nothing about this provider is specific to one vendor: it speaks OpenAI's chat
    completions, so the same code covers the endpoint he added and any other. Two
    differences from Groq are deliberate:

    * the base URL is configured, not a constant, and the key is read from .env or
      from the field in the interface (``jarvis.core.secrets``), never from the tree;
    * the model name may be empty, in which case the endpoint's own ``/models`` list
      decides - a name nobody told him should not have to be guessed or typed.

    JSON-object mode is the default for structured turns: a third-party compatible
    endpoint is much less likely to support Groq's strict json_schema mode, and the
    plain mode is the one that degrades to "reply with this JSON" instead of a 400.
    """

    name = "freemodel"
    CONSOLE_URL = "https://freemodel.in"

    def __init__(
        self,
        api_key: "str | list[str]" = "",
        model: str = "",
        timeout: float = 15,
        transport: "Transport | None" = None,
        structured_mode: str = "json_object",
        base_url: str = "",
        state: "ProviderKeyState | None" = None,
    ):
        keys = [api_key] if isinstance(api_key, str) else list(api_key or [])
        keys = [str(item).strip() for item in keys if str(item or "").strip()]
        super().__init__(keys[0] if keys else "", model, timeout, transport, structured_mode)
        self.base_url = (base_url or DEFAULT_OPENAI_COMPATIBLE_BASE_URL).rstrip("/")
        # Several keys, used in order: one runs out of allowance, the next takes over
        # and the position is remembered, so he never swaps keys by hand.
        self.api_keys = keys
        self.state = state or ProviderKeyState()
        # Start where the last attempt got to, so a restart does not send traffic back
        # to a key that already ran out today.
        self.active_index = self.state.active_index(self.name) if keys else 0
        if self.active_index >= len(keys):
            self.active_index = 0
        self.discovered_model = ""
        self._models_cache: tuple[float, tuple[str, ...]] = (0.0, ())

    @property
    def api_key(self) -> str:
        """The key in use now: the one that answered last, or the remembered one."""
        if not self.api_keys:
            return ""
        usable = self.usable_keys()
        if self.active_index < len(self.api_keys) and self.api_keys[self.active_index] in usable:
            return self.api_keys[self.active_index]
        return usable[0] if usable else self.api_keys[self.active_index]

    @api_key.setter
    def api_key(self, value: str) -> None:
        # _CloudProvider's constructor assigns this once; the list is the real store.
        self._api_key_ignored = value

    def usable_keys(self) -> list[str]:
        """Every key that is not out of allowance today, in his order."""
        retired = self.state.retired(self.name)
        fresh = [key for key in self.api_keys
                 if ProviderKeyState.fingerprint(key) not in retired]
        return fresh or []

    def _rotate_from(self) -> list[int]:
        """The indexes to try, starting at the remembered one."""
        retired = self.state.retired(self.name)
        usable = [index for index, key in enumerate(self.api_keys)
                  if ProviderKeyState.fingerprint(key) not in retired]
        if not usable:
            return []
        start = self.active_index if self.active_index in usable else usable[0]
        ordered = [index for index in usable if index >= start] + [index for index in usable if index < start]
        return ordered

    @staticmethod
    def is_key_exhausted(exc: BaseException) -> bool:
        """An auth or quota refusal: this key will not answer, the next one may."""
        status = int(getattr(exc, "status", 0) or 0)
        text = str(exc).lower()
        if status in {401, 402, 403, 429}:
            return True
        markers = ("quota", "insufficient", "credit", "exceeded", "rate limit",
                   "invalid api key", "unauthorized", "forbidden", "no tokens",
                   "limit reached", "balance")
        return any(marker in text for marker in markers)

    @staticmethod
    def is_quota_failure(exc: BaseException) -> bool:
        """Out of allowance, as opposed to a key that is simply wrong.

        Only this one is worth skipping for the rest of the day: a mistyped key
        should still be tried again after he fixes it, and a wrong key must not be
        reported as "out of allowance until tomorrow".
        """
        status = int(getattr(exc, "status", 0) or 0)
        text = str(exc).lower()
        if status in {402, 429}:
            return True
        markers = ("quota", "insufficient", "credit", "no tokens", "limit reached",
                   "balance", "exceeded your")
        return any(marker in text for marker in markers)

    def _call(
        self,
        url: str,
        payload: "dict[str, Any] | None",
        headers: "dict[str, str]",
        timeout: float | None = None,
    ) -> "dict[str, Any]":
        """One request, with the keys tried in order until one answers."""
        if not self.api_keys:
            raise ProviderError(f"{self.name} is not configured (missing API key).")
        budget = max(1.0, float(timeout or self.timeout))
        order = self._rotate_from()
        if not order:
            raise ProviderError(
                f"every {self.name} key is out of allowance today "
                f"({len(self.api_keys)} keys); they come back tomorrow.",
                status=429,
            )
        last: Exception | None = None
        for index in order:
            key = self.api_keys[index]
            try:
                answer = self._transport(
                    url, payload,
                    {"Content-Type": "application/json", **headers,
                     "Authorization": f"Bearer {key}"},
                    budget,
                )
            except Exception as exc:  # noqa: BLE001 - every failure is classified
                redacted = ProviderError(
                    sanitize(str(exc), self.api_keys),
                    status=getattr(exc, "status", 0),
                    retry_after=getattr(exc, "retry_after", 0.0),
                )
                if self.is_quota_failure(exc):
                    self.state.retire(self.name, key)
                    _LOG.warning("%s key %d is out of allowance today; moving to the next.",
                                 self.name, index + 1)
                    last = redacted
                    continue
                if self.is_key_exhausted(exc):
                    # A refused key (401/403): move on for this request, but do not
                    # retire it for the day - he may fix or replace it.
                    _LOG.warning("%s key %d was refused; trying the next key.", self.name,
                                 index + 1)
                    last = redacted
                    continue
                raise redacted from None
            if index != self.active_index:
                _LOG.warning("%s is now using key %d of %d.", self.name, index + 1,
                             len(self.api_keys))
            self.active_index = index
            self.state.set_active(self.name, index)
            return answer
        raise last if last is not None else ProviderError(f"{self.name} refused every key")

    @property
    def configured(self) -> bool:
        # The model name is optional here: with none configured, the endpoint's own
        # /models list decides, so a key alone is a working provider.
        return bool(self.api_key)

    # -- discovery --------------------------------------------------------
    def models(self, timeout: float | None = None) -> tuple[str, ...]:
        """The model ids this endpoint lists, newest answer cached for a minute."""
        import time as _time

        stamped, cached = self._models_cache
        if cached and _time.monotonic() - stamped < 60:
            return cached
        if not self.api_key:
            return ()
        answer = self._call(f"{self.base_url}/models", None,
                            {"Authorization": f"Bearer {self.api_key}"}, timeout)
        rows = answer.get("data") if isinstance(answer.get("data"), list) else []
        names = tuple(str(row.get("id")) for row in rows
                      if isinstance(row, dict) and row.get("id"))
        self._models_cache = (_time.monotonic(), names)
        return names

    @property
    def model_chain(self) -> tuple[str, ...]:
        """The configured model first, then whatever the endpoint lists, each once.

        A configured name that this endpoint does not have must not end the turn: the
        list it does have is the fallback, and a 404 on one model moves to the next.
        """
        ordered: list[str] = []
        for name in (self.model, self.discovered_model):
            clean = str(name or "").strip()
            if clean and clean not in ordered:
                ordered.append(clean)
        try:
            for name in self.models():
                if name and name not in ordered:
                    ordered.append(name)
        except Exception:  # noqa: BLE001 - discovery is best effort
            pass
        return tuple(ordered)

    def with_model(self, model: str) -> "OpenAICompatibleProvider":
        return type(self)(
            self.api_key,
            str(model or self.model),
            getattr(self, "timeout", 15),
            getattr(self, "transport", None),
            getattr(self, "structured_mode", "json_object"),
            self.base_url,
        )

    def _completion(
        self,
        messages: "list[dict[str, str]]",
        max_tokens: int,
        temperature: float,
        response_format: "dict[str, Any] | None" = None,
        timeout: float | None = None,
    ) -> str:
        chain = self.model_chain
        if not chain:
            raise ModelUnavailable(
                f"{self.name} lists no models at {self.base_url}/models"
            )
        result = None
        last: Exception | None = None
        for model in chain:
            payload: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "max_tokens": max_tokens,
                "temperature": temperature,
            }
            if response_format is not None:
                payload["response_format"] = response_format
            try:
                result = self._call(
                    f"{self.base_url}/chat/completions",
                    payload,
                    {"Authorization": f"Bearer {self.api_key}"},
                    timeout,
                )
            except ProviderError as exc:
                last = exc
                if self.is_model_missing(exc):
                    _LOG.warning("%s has no model %s; trying the next.", self.name, model)
                    self.unavailable_models = tuple(sorted({*self.unavailable_models, model}))
                    continue
                raise
            self.answered_by = model
            break
        if result is None:
            raise ModelUnavailable(
                f"no usable model on {self.name}: tried {', '.join(chain)}"
            ) from last
        choices = result.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ProviderError(f"{self.name} returned no completion choices.")
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or not content.strip():
            raise EmptyResponseError(f"{self.name} returned an empty answer", provider=self.name)
        return content.strip()

    def structured_chat(
        self,
        messages: "list[dict[str, str]]",
        schema: "dict[str, Any]",
        options: "dict[str, Any] | None" = None,
        timeout: float | None = None,
    ) -> "dict[str, Any]":
        tokens = max(STRUCTURED_TOKEN_FLOOR, self._tokens(options, 700))
        instruction = {"role": "system", "content": _schema_instruction(schema)}
        try:
            content = self._completion(
                [*messages, instruction], tokens, self._temperature(options, 0.1),
                {"type": "json_object"}, timeout,
            )
        except ProviderError as exc:
            if "HTTP 400" not in str(exc):
                raise
            # Some endpoints refuse response_format entirely; the instruction alone
            # is enough for a model that can follow it.
            _LOG.warning("%s refused json_object mode; asking for JSON in the prompt.", self.name)
            content = self._completion(
                [*messages, instruction], tokens, self._temperature(options, 0.1), None, timeout,
            )
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError:
            raise ProviderError(f"{self.name} returned invalid JSON for a structured response.") from None
        if not isinstance(parsed, dict):
            raise ProviderError(f"{self.name} returned a structured response that was not an object.")
        return parsed

    def status(self) -> dict[str, Any]:
        from jarvis.core.secrets import mask as _mask

        usable = self.usable_keys()
        return {
            "name": self.name,
            "model": self.model or self.discovered_model,
            "configured": self.configured,
            "base_url": self.base_url,
            "structured_mode": self.structured_mode,
            "answered_by": getattr(self, "answered_by", ""),
            "unavailable_models": list(getattr(self, "unavailable_models", ())),
            # Which key is in use, and how many are left today. The keys themselves
            # are never here: only their masked forms.
            "active_index": self.active_index,
            "keys_total": len(self.api_keys),
            "keys_usable": len(usable),
            "keys_masked": [_mask(key) for key in self.api_keys],
        }


class ChainProvider:
    """Several cloud providers behind one, tried in the order they are given.

    This is how a second backend gets a slot in the fallback order without touching
    the retry budget, the deadline or the reply metadata: it looks like one provider
    to :class:`ResilientProvider`, and it passes each call to the first backend that
    answers. Only the two operations the turn uses are forwarded (``chat`` and
    ``structured_chat``); everything else is reported from the one that last answered,
    which is also what the reply says and what the audit row records.
    """

    is_cloud = True

    def __init__(self, providers: "list[Any]"):
        self.providers = [item for item in providers if item is not None]
        self.answered_by = ""
        self.failures: list[dict[str, str]] = []

    # -- what the caller reads --------------------------------------------
    @property
    def name(self) -> str:
        return self.answered_by or (getattr(self.providers[0], "name", "cloud") if self.providers else "cloud")

    @property
    def model(self) -> str:
        for item in self.providers:
            if getattr(item, "name", "") == self.answered_by:
                return str(getattr(item, "model", "") or getattr(item, "answered_by", ""))
        return str(getattr(self.providers[0], "model", "") if self.providers else "")

    @property
    def api_key(self) -> str:
        return ""

    @property
    def timeout(self) -> float:
        values = [float(getattr(item, "timeout", 15) or 15) for item in self.providers]
        return max(values) if values else 15.0

    @property
    def configured(self) -> bool:
        return any(bool(getattr(item, "configured", False)) for item in self.providers)

    @property
    def model_chain(self) -> tuple[str, ...]:
        chain: list[str] = []
        for item in self.providers:
            for name in getattr(item, "model_chain", ()) or ():
                if name and name not in chain:
                    chain.append(name)
        return tuple(chain)

    def with_model(self, model: str) -> "ChainProvider":
        """A chain of the same providers, each pointed at one model."""
        copies = []
        for item in self.providers:
            copy_with_model = getattr(item, "with_model", None)
            copies.append(copy_with_model(model) if callable(copy_with_model) else item)
        return type(self)(copies)

    # -- the two operations ------------------------------------------------
    def _first_that_answers(self, operation: str, *args: Any, **kwargs: Any) -> Any:
        last: Exception | None = None
        self.failures = []
        for item in self.providers:
            name = str(getattr(item, "name", "cloud"))
            if not bool(getattr(item, "configured", True)):
                self.failures.append({"provider": name, "reason": "not configured"})
                continue
            call = getattr(item, operation, None)
            if not callable(call):
                continue
            try:
                answer = call(*args, **kwargs)
            except OllamaUnavailable as exc:
                last = exc
                self.failures.append({"provider": name, "reason": str(exc)[:200]})
                _LOG.warning("%s failed; trying the next provider in the chain: %s",
                             name, sanitize(str(exc), [getattr(item, "api_key", "")])[:200])
                continue
            self.answered_by = name
            return answer
        if last is not None:
            raise last
        raise ProviderError("no configured provider answered")

    def chat(self, *args: Any, **kwargs: Any) -> str:
        return self._first_that_answers("chat", *args, **kwargs)

    def structured_chat(self, *args: Any, **kwargs: Any) -> "dict[str, Any]":
        return self._first_that_answers("structured_chat", *args, **kwargs)

    def status(self) -> dict[str, Any]:
        return {
            "name": "chain",
            "answered_by": self.answered_by,
            "providers": [getattr(item, "status", lambda: {"name": getattr(item, "name", "")})()
                          for item in self.providers],
            "failures": list(self.failures),
        }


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
        tokens = self._tokens(options, 700)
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

    # A rate limit that says "try again in 90s" is not something a chat turn can
    # wait for, so the wait is capped and the deadline still decides.
    MAX_RATE_LIMIT_WAIT = 10.0

    def __init__(
        self,
        primary: Any,
        fallback: Any | None = None,
        retries: int = 1,
        deadline_seconds: float = 25,
        min_attempt_seconds: float = 3,
        answer_deadline_seconds: float = 0,
    ):
        self.primary = primary
        self.fallback = fallback
        self.retries = max(0, int(retries or 0))
        self.deadline_seconds = max(1.0, float(deadline_seconds or 25))
        self.min_attempt_seconds = max(0.0, float(min_attempt_seconds))
        # The whole turn, cloud plus local, is bounded by this. A turn that runs
        # past it ends with a named failure instead of a spinner: the local model's
        # own 120 s timeout used to be the only limit, and two minutes of nothing
        # is the "thinks a lot and never comes back" he reported.
        self.answer_deadline_seconds = max(
            self.deadline_seconds,
            float(answer_deadline_seconds or self.deadline_seconds),
        )
        self.requested_name = getattr(primary, "name", "local")
        # Set by the app to the audit log's record(), so a wait and its outcome are
        # written where every other action is written.
        self.audit: Any = None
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

    def _audit(self, event: str, detail: "dict[str, Any]") -> None:
        record = self.audit
        if callable(record):
            try:
                record(event, detail)
            except Exception:  # noqa: BLE001 - the audit never breaks a reply
                pass

    def _run(self, operation: Callable[[Any, float | None], Any], *, heavy: bool = False) -> tuple[Any, ReplyMeta]:
        started = time.monotonic()
        deadline = started + self.deadline_seconds
        attempts = 1 + (self.retries if self.is_cloud else 0)
        last_error: Exception | None = None
        waited_for_rate_limit = False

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
                if getattr(exc, "empty", False):
                    # The provider accepted the request and answered with nothing. The
                    # provider already retried once with a bigger budget; a second
                    # round here would just burn the turn, and a small local model
                    # must not answer a heavy request at all.
                    self._audit(
                        "ai_empty_answer",
                        {"provider": getattr(self.primary, "name", "local"),
                         "model": getattr(self.primary, "model", ""), "heavy": bool(heavy)},
                    )
                    if heavy or self.fallback is None:
                        raise EmptyAnswerUnavailable(
                            f"{getattr(self.primary, 'name', 'local')} returned an empty answer",
                            provider=getattr(self.primary, "name", "local"),
                            reason=str(exc)[:200],
                        ) from None
                hint = float(getattr(exc, "retry_after", 0.0) or 0.0)
                status = int(getattr(exc, "status", 0) or 0)
                # A rate limit is the one failure worth waiting out: the provider
                # said how long, and the request itself is fine. Wait once, then
                # let the loop's next attempt be the retry; if the wait would eat
                # the deadline, fall back now rather than hang the turn.
                if hint > 0 and status == 429 and not waited_for_rate_limit:
                    wait = min(hint, self.MAX_RATE_LIMIT_WAIT)
                    remaining = deadline - time.monotonic()
                    if wait > 0 and remaining > wait + self.min_attempt_seconds:
                        self._audit(
                            "ai_rate_limit_wait",
                            {"provider": getattr(self.primary, "name", "local"),
                             "hint_seconds": round(hint, 3), "waited_seconds": round(wait, 3)},
                        )
                        _LOG.warning(
                            "Rate limited by %s; waiting %.1fs of the %.1fs it asked for, then retrying once.",
                            getattr(self.primary, "name", "local"), wait, hint,
                        )
                        time.sleep(wait)
                        waited_for_rate_limit = True
                    else:
                        self._audit(
                            "ai_rate_limit_gave_up",
                            {"provider": getattr(self.primary, "name", "local"),
                             "hint_seconds": round(hint, 3), "remaining_seconds": round(max(0.0, remaining), 3)},
                        )

        primary_name = getattr(self.primary, "name", "local")
        reason = sanitize(str(last_error) if last_error else "The AI provider did not answer in time.")

        if self.fallback is None:
            raise OllamaUnavailable(reason)

        if heavy:
            # The local model cannot do this one, so it is not asked. One line now
            # beats a wrong answer two minutes from now.
            self._audit(
                "ai_heavy_no_fallback",
                {"provider": primary_name, "fallback": getattr(self.fallback, "name", "local"),
                 "reason": reason[:200]},
            )
            raise HeavyRequestUnavailable(
                f"{primary_name} failed ({reason[:160]}) and the local model cannot do this request.",
                provider=primary_name,
                reason=reason[:200],
            )
        _LOG.warning(
            "Falling back to %s after %s failed: %s",
            getattr(self.fallback, "name", "local"),
            getattr(self.primary, "name", "local"),
            reason,
        )
        # The fallback gets whatever is left of the turn's own deadline, never its
        # own long timeout, so the whole turn still ends inside the bound.
        left = self.answer_deadline_seconds - (time.monotonic() - started)
        # The fallback is the last chance, so it runs while there is any time at
        # all: min_attempt_seconds is about not starting another cloud attempt.
        if left <= 0.05:
            self._audit(
                "ai_answer_deadline",
                {"provider": primary_name, "elapsed_seconds": round(time.monotonic() - started, 2),
                 "deadline_seconds": round(self.answer_deadline_seconds, 2)},
            )
            raise OllamaUnavailable(
                f"No answer inside {self.answer_deadline_seconds:.0f}s: {primary_name} failed and "
                f"{getattr(self.fallback, 'name', 'local')} had no time left."
            )
        fallback_timeout = min(float(getattr(self.fallback, "timeout", left) or left), left)
        result = operation(self.fallback, fallback_timeout)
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
        heavy: bool = False,
    ) -> str:
        return self.chat_with_meta(message, history=history, max_tokens=max_tokens, heavy=heavy)[0]

    def chat_with_meta(
        self,
        message: str,
        history: "list[dict[str, str]] | None" = None,
        max_tokens: int = 384,
        heavy: bool = False,
    ) -> tuple[str, ReplyMeta]:
        return self._run(
            lambda provider, timeout: provider.chat(
                message, history=history, max_tokens=max_tokens, timeout=timeout
            ),
            heavy=heavy,
        )

    def structured_chat(
        self,
        messages: "list[dict[str, str]]",
        schema: "dict[str, Any]",
        options: "dict[str, Any] | None" = None,
        heavy: bool = False,
    ) -> "dict[str, Any]":
        return self._run(
            lambda provider, timeout: provider.structured_chat(
                messages, schema, options, timeout=timeout
            ),
            heavy=heavy,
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
    # The second backend: a key from .env or from the field in the interface, and a
    # base URL that is configuration. Empty key means the slot is simply unused.
    # One field, several keys: commas or newlines separate them, and the provider
    # rotates through them in the order he pasted them.
    from jarvis.core.secrets import split_keys as _split_keys

    compatible_key = str(
        _settings_value(settings, "openai_compatible_api_key", "")
        or os.environ.get("FREEMODEL_API_KEY", "")
        or os.environ.get("OPENAI_COMPATIBLE_API_KEY", "")
    ).strip()
    compatible_keys = _split_keys(compatible_key)
    compatible_base = str(
        _settings_value(settings, "openai_compatible_base_url", "")
        or DEFAULT_OPENAI_COMPATIBLE_BASE_URL
    ).strip()
    compatible_model = str(_settings_value(settings, "openai_compatible_model", "") or "").strip()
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
    answer_deadline = float(_settings_value(settings, "answer_deadline_seconds", 60) or 60)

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
        groq = GroqProvider(
            groq_key,
            groq_model,
            timeout=cloud_timeout,
            transport=transport,
            structured_mode=str(_settings_value(settings, "groq_structured_mode", "json_schema")),
        )
        # Groq first, the second backend after it, both inside one cloud slot: the
        # retry budget and the deadline stay exactly what they were, and the reply
        # metadata names whichever provider actually answered.
        if compatible_key:
            primary: Any = ChainProvider([
                groq,
                OpenAICompatibleProvider(compatible_keys, compatible_model,
                                         timeout=cloud_timeout, transport=transport,
                                         base_url=compatible_base),
            ])
        else:
            primary = groq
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
    elif resolved == "local" and compatible_key and not groq_key:
        # No Groq key at all: the second backend is still better than the small local
        # model, so it takes the cloud slot and Ollama stays the fallback.
        notes.append("No Groq key; the OpenAI-compatible backend is the cloud provider.")
        primary = OpenAICompatibleProvider(compatible_keys, compatible_model,
                                           timeout=cloud_timeout, transport=transport,
                                           base_url=compatible_base)
        fallback = local
    else:
        primary = local
        fallback = None

    provider = ResilientProvider(
        primary,
        fallback,
        retries=retries,
        deadline_seconds=deadline,
        answer_deadline_seconds=answer_deadline,
    )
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
            "name": "freemodel",
            "model": compatible_model,
            "base_url": compatible_base,
            "configured": bool(compatible_keys),
            "keys": len(compatible_keys),
            "role": ("fallback-after-groq" if resolved == "groq" and compatible_key
                     else "primary" if resolved != "groq" and compatible_key
                     else "unused"),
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
