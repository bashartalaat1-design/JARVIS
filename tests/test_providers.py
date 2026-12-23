import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from jarvis.core.config import Settings
from jarvis.intelligence.ollama_provider import OllamaProvider, OllamaUnavailable
from jarvis.intelligence.planner import TaskPlan
from jarvis.intelligence.provider_api import providers_payload
from jarvis.intelligence.providers import (
    GeminiProvider,
    GroqProvider,
    ProviderError,
    ResilientProvider,
    build_provider,
    sanitize,
    to_gemini_schema,
)

GROQ_KEY = "gsk_test_0123456789abcdef0123456789abcdef"
GEMINI_KEY = "AIzaSyTestKey0123456789abcdefghij"


def make_settings(**overrides):
    values = {"_env_file": None}
    values.update(overrides)
    return Settings(**values)


class FakeTransport:
    """Stands in for the network. Each call pops the next scripted result."""

    def __init__(self, *results):
        self.results = list(results)
        self.calls = []

    def __call__(self, url, payload, headers, timeout):
        self.calls.append({"url": url, "payload": payload, "headers": headers, "timeout": timeout})
        if not self.results:
            raise AssertionError("Unexpected extra provider call")
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


class FakeLocalProvider:
    name = "ollama"
    is_cloud = False
    model = "fake-local-model"
    timeout = 5

    def __init__(self, reply="local answer"):
        self.reply = reply
        self.calls = 0

    def chat(self, message, history=None, max_tokens=384, timeout=None):
        self.calls += 1
        return self.reply

    def structured_chat(self, messages, schema, options=None, timeout=None):
        self.calls += 1
        return {"goal": "local"}

    def status(self):
        return {
            "provider": "ollama",
            "connected": True,
            "model": self.model,
            "model_available": True,
            "available_models": [self.model],
        }


def groq_completion(text):
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


def gemini_completion(text):
    return {"candidates": [{"content": {"parts": [{"text": text}]}}]}


class ProviderSelectionTests(unittest.TestCase):
    def setUp(self):
        self._env = patch.dict(os.environ, {"GOOGLE_API_KEY": ""})
        self._env.start()
        self.addCleanup(self._env.stop)

    def test_defaults_to_local_ollama(self):
        provider = build_provider(make_settings())
        self.assertEqual(provider.name, "ollama")
        self.assertIsNone(provider.fallback)
        self.assertFalse(provider.is_cloud)

    def test_groq_is_selected_from_config_with_local_fallback(self):
        provider = build_provider(make_settings(jarvis_provider="groq", groq_api_key=GROQ_KEY))
        self.assertEqual(provider.name, "groq")
        # 0.19.1: the default model is llama-3.3-70b-versatile, because gpt-oss-20b
        # answered structured requests with empty content and took chat down with it.
        self.assertEqual(provider.model, "openai/gpt-oss-120b")
        self.assertEqual(provider.fallback.name, "ollama")
        self.assertEqual(provider.selection_notes, [])

    def test_gemini_is_selected_from_config_with_local_fallback(self):
        provider = build_provider(
            make_settings(jarvis_provider="gemini", gemini_api_key=GEMINI_KEY, gemini_model="gemini-helium")
        )
        self.assertEqual(provider.name, "gemini")
        self.assertEqual(provider.model, "gemini-helium")
        self.assertEqual(provider.fallback.name, "ollama")

    def test_legacy_model_provider_setting_still_works(self):
        provider = build_provider(make_settings(model_provider="ollama"))
        self.assertEqual(provider.name, "ollama")

    def test_jarvis_provider_wins_over_legacy_setting(self):
        provider = build_provider(
            make_settings(jarvis_provider="groq", model_provider="ollama", groq_api_key=GROQ_KEY)
        )
        self.assertEqual(provider.name, "groq")

    def test_unknown_provider_falls_back_to_local_with_a_note(self):
        provider = build_provider(make_settings(jarvis_provider="openai"))
        self.assertEqual(provider.name, "ollama")
        self.assertTrue(any("Unknown provider" in note for note in provider.selection_notes))

    def test_cloud_provider_without_key_uses_local_and_says_why(self):
        provider = build_provider(make_settings(jarvis_provider="groq"))
        self.assertEqual(provider.name, "ollama")
        self.assertIsNone(provider.fallback)
        self.assertTrue(any("GROQ_API_KEY" in note for note in provider.selection_notes))

    def test_missing_groq_key_uses_configured_gemini(self):
        provider = build_provider(
            make_settings(jarvis_provider="groq", gemini_api_key=GEMINI_KEY)
        )
        self.assertEqual(provider.name, "gemini")
        self.assertTrue(any("GROQ_API_KEY" in note for note in provider.selection_notes))

    def test_catalog_marks_configuration_without_revealing_keys(self):
        provider = build_provider(
            make_settings(jarvis_provider="groq", groq_api_key=GROQ_KEY, gemini_api_key=GEMINI_KEY)
        )
        report = providers_payload(provider)
        self.assertEqual(report["active"], "groq")
        self.assertEqual(report["fallback"], "ollama")
        roles = {item["name"]: item for item in report["providers"]}
        self.assertTrue(roles["groq"]["configured"])
        self.assertTrue(roles["gemini"]["configured"])
        self.assertEqual(roles["groq"]["role"], "primary")
        self.assertEqual(roles["ollama"]["role"], "fallback")
        serialized = json.dumps(report)
        self.assertNotIn(GROQ_KEY, serialized)
        self.assertNotIn(GEMINI_KEY, serialized)

    def test_unconfigured_cloud_provider_is_reported_as_not_configured(self):
        provider = build_provider(make_settings())
        report = providers_payload(provider)
        roles = {item["name"]: item for item in report["providers"]}
        self.assertFalse(roles["groq"]["configured"])
        self.assertFalse(roles["gemini"]["configured"])
        self.assertEqual(report["active"], "ollama")


class FallbackTests(unittest.TestCase):
    def test_retries_once_then_succeeds_without_fallback(self):
        transport = FakeTransport(ProviderError("HTTP 503 busy"), groq_completion("cloud answer"))
        local = FakeLocalProvider()
        provider = ResilientProvider(
            GroqProvider(GROQ_KEY, timeout=10, transport=transport), local, retries=1, deadline_seconds=25
        )
        reply, meta = provider.chat_with_meta("hello")
        self.assertEqual(reply, "cloud answer")
        self.assertFalse(meta.fallback)
        self.assertEqual(meta.provider, "groq")
        self.assertEqual(len(transport.calls), 2)
        self.assertEqual(local.calls, 0)

    def test_falls_back_to_local_after_a_persistent_cloud_failure(self):
        transport = FakeTransport(ProviderError("HTTP 429 rate limited"), ProviderError("HTTP 429 rate limited"))
        local = FakeLocalProvider("محلي")
        provider = ResilientProvider(
            GroqProvider(GROQ_KEY, timeout=10, transport=transport), local, retries=1, deadline_seconds=25
        )
        reply, meta = provider.chat_with_meta("hello")
        self.assertEqual(reply, "محلي")
        self.assertTrue(meta.fallback)
        self.assertEqual(meta.provider, "ollama")
        self.assertEqual(meta.primary_provider, "groq")
        self.assertIn("429", meta.fallback_reason)
        self.assertEqual(local.calls, 1)
        self.assertEqual(len(transport.calls), 2)

    def test_chat_returns_plain_text_for_existing_callers(self):
        transport = FakeTransport(groq_completion("text"))
        provider = ResilientProvider(GroqProvider(GROQ_KEY, transport=transport), FakeLocalProvider())
        self.assertEqual(provider.chat("hi", max_tokens=120), "text")

    def test_no_retry_when_the_deadline_is_already_spent(self):
        transport = FakeTransport(groq_completion("never used"))
        local = FakeLocalProvider("local answer")
        provider = ResilientProvider(
            GroqProvider(GROQ_KEY, timeout=10, transport=transport),
            local,
            retries=1,
            deadline_seconds=1,
            min_attempt_seconds=5,
        )
        reply, meta = provider.chat_with_meta("hello")
        self.assertEqual(reply, "local answer")
        self.assertTrue(meta.fallback)
        self.assertEqual(len(transport.calls), 0, "no cloud attempt may start without budget left")

    def test_local_only_provider_raises_when_ollama_is_down(self):
        local = OllamaProvider("http://127.0.0.1:9", "missing-model", timeout=1)
        provider = ResilientProvider(local, None)
        with self.assertRaises(OllamaUnavailable):
            provider.chat("hello")

    def test_structured_chat_falls_back_and_stays_validated(self):
        transport = FakeTransport(ProviderError("boom"), ProviderError("boom"))
        local = FakeLocalProvider()
        provider = ResilientProvider(GroqProvider(GROQ_KEY, transport=transport), local, retries=1)
        result = provider.structured_chat([{"role": "user", "content": "plan"}], {"type": "object"})
        self.assertEqual(result, {"goal": "local"})
        self.assertEqual(local.calls, 1)

    def test_status_reports_fallback_availability(self):
        provider = ResilientProvider(GroqProvider("", transport=FakeTransport()), FakeLocalProvider())
        status = provider.status()
        self.assertEqual(status["provider"], "groq")
        self.assertFalse(status["active_connected"])
        self.assertTrue(status["connected"], "the local fallback is still able to answer")
        self.assertEqual(status["fallback"]["provider"], "ollama")


class SecretHandlingTests(unittest.TestCase):
    def test_sanitize_removes_keys_from_free_text(self):
        text = f"HTTP 401 for key {GROQ_KEY} and header x-goog-api-key: {GEMINI_KEY}"
        cleaned = sanitize(text, [GROQ_KEY, GEMINI_KEY])
        self.assertNotIn(GROQ_KEY, cleaned)
        self.assertNotIn(GEMINI_KEY, cleaned)

    def test_key_never_appears_in_a_raised_error(self):
        transport = FakeTransport(ProviderError(f"Invalid API key provided: {GROQ_KEY}"))
        provider = ResilientProvider(GroqProvider(GROQ_KEY, transport=transport), None, retries=0)
        with self.assertRaises(OllamaUnavailable) as caught:
            provider.chat("hello")
        self.assertNotIn(GROQ_KEY, str(caught.exception))

    def test_key_never_appears_in_the_fallback_reason(self):
        transport = FakeTransport(
            ProviderError(f"401 unauthorized for {GROQ_KEY}"),
            ProviderError(f"401 unauthorized for {GROQ_KEY}"),
        )
        provider = ResilientProvider(GroqProvider(GROQ_KEY, transport=transport), FakeLocalProvider())
        _, meta = provider.chat_with_meta("hello")
        self.assertNotIn(GROQ_KEY, meta.fallback_reason or "")
        self.assertNotIn(GROQ_KEY, json.dumps(meta.as_dict()))

    def test_key_never_appears_in_a_log_line(self):
        transport = FakeTransport(
            ProviderError(f"401 unauthorized for {GROQ_KEY}"),
            ProviderError(f"401 unauthorized for {GROQ_KEY}"),
        )
        provider = ResilientProvider(GroqProvider(GROQ_KEY, transport=transport), FakeLocalProvider())
        with self.assertLogs("jarvis.intelligence.providers", level="WARNING") as captured:
            provider.chat_with_meta("hello")
        joined = "\n".join(captured.output)
        self.assertNotIn(GROQ_KEY, joined)
        self.assertIn("[redacted]", joined)

    def test_gemini_key_never_appears_in_a_raised_error(self):
        transport = FakeTransport(ProviderError(f"API key not valid: {GEMINI_KEY}"))
        provider = ResilientProvider(GeminiProvider(GEMINI_KEY, transport=transport), None, retries=0)
        with self.assertRaises(OllamaUnavailable) as caught:
            provider.chat("hello")
        self.assertNotIn(GEMINI_KEY, str(caught.exception))

    def test_key_is_sent_in_a_header_not_in_the_url(self):
        transport = FakeTransport(gemini_completion("ok"))
        provider = GeminiProvider(GEMINI_KEY, transport=transport)
        provider.chat("hello")
        call = transport.calls[0]
        self.assertNotIn(GEMINI_KEY, call["url"])
        self.assertEqual(call["headers"]["x-goog-api-key"], GEMINI_KEY)

    def test_groq_key_is_sent_as_a_bearer_header(self):
        transport = FakeTransport(groq_completion("ok"))
        provider = GroqProvider(GROQ_KEY, transport=transport)
        provider.chat("hello")
        self.assertEqual(transport.calls[0]["headers"]["Authorization"], f"Bearer {GROQ_KEY}")


class CloudRequestShapeTests(unittest.TestCase):
    def test_groq_structured_output_uses_json_schema_mode(self):
        transport = FakeTransport(groq_completion('{"goal": "test"}'))
        provider = GroqProvider(GROQ_KEY, transport=transport)
        result = provider.structured_chat(
            [{"role": "user", "content": "plan it"}], TaskPlan.model_json_schema()
        )
        self.assertEqual(result, {"goal": "test"})
        payload = transport.calls[0]["payload"]
        self.assertEqual(payload["response_format"]["type"], "json_schema")
        self.assertEqual(payload["response_format"]["json_schema"]["name"], "jarvis_response")
        self.assertEqual(payload["model"], "openai/gpt-oss-120b")

    def test_groq_json_object_mode_is_available(self):
        transport = FakeTransport(groq_completion('{"goal": "test"}'))
        provider = GroqProvider(GROQ_KEY, transport=transport, structured_mode="json_object")
        provider.structured_chat([{"role": "user", "content": "plan it"}], {"type": "object"})
        self.assertEqual(transport.calls[0]["payload"]["response_format"], {"type": "json_object"})

    def test_groq_invalid_json_fails_safe(self):
        transport = FakeTransport(groq_completion("this is not json"))
        provider = ResilientProvider(GroqProvider(GROQ_KEY, transport=transport), None, retries=0)
        with self.assertRaises(OllamaUnavailable):
            provider.structured_chat([{"role": "user", "content": "plan"}], {"type": "object"})

    def test_gemini_structured_output_uses_response_schema(self):
        transport = FakeTransport(gemini_completion('{"goal": "test"}'))
        provider = GeminiProvider(GEMINI_KEY, transport=transport)
        result = provider.structured_chat(
            [
                {"role": "system", "content": "You plan."},
                {"role": "user", "content": "plan it"},
            ],
            TaskPlan.model_json_schema(),
        )
        self.assertEqual(result, {"goal": "test"})
        call = transport.calls[0]
        self.assertTrue(call["url"].endswith(":generateContent"))
        self.assertIn("models/gemini-helium", call["url"])
        generation = call["payload"]["generationConfig"]
        self.assertEqual(generation["responseMimeType"], "application/json")
        self.assertEqual(generation["responseSchema"]["type"], "OBJECT")
        self.assertNotIn("temperature", generation)
        self.assertEqual(call["payload"]["systemInstruction"]["parts"][0]["text"], "You plan.")
        self.assertEqual(call["payload"]["contents"][-1]["role"], "user")

    def test_gemini_chat_maps_history_roles(self):
        transport = FakeTransport(gemini_completion("ok"))
        provider = GeminiProvider(GEMINI_KEY, transport=transport)
        provider.chat(
            "and now?",
            history=[{"role": "user", "content": "hello"}, {"role": "assistant", "content": "hi"}],
        )
        contents = transport.calls[0]["payload"]["contents"]
        self.assertEqual([item["role"] for item in contents], ["user", "model", "user"])

    def test_gemini_thinking_level_can_be_disabled(self):
        transport = FakeTransport(gemini_completion("ok"))
        provider = GeminiProvider(GEMINI_KEY, transport=transport, thinking_level="")
        provider.chat("hello")
        self.assertNotIn("thinkingConfig", transport.calls[0]["payload"]["generationConfig"])

    def test_gemini_retries_without_the_schema_after_a_400(self):
        transport = FakeTransport(
            ProviderError("HTTP 400 from the AI provider. Unknown name responseSchema"),
            gemini_completion('{"goal": "test"}'),
        )
        provider = GeminiProvider(GEMINI_KEY, transport=transport)
        result = provider.structured_chat([{"role": "user", "content": "plan"}], TaskPlan.model_json_schema())
        self.assertEqual(result, {"goal": "test"})
        self.assertEqual(len(transport.calls), 2)
        retry_generation = transport.calls[1]["payload"]["generationConfig"]
        self.assertNotIn("responseSchema", retry_generation)
        self.assertNotIn("thinkingConfig", retry_generation)
        self.assertLessEqual(transport.calls[1]["timeout"], transport.calls[0]["timeout"])

    def test_gemini_does_not_retry_on_non_400_errors(self):
        transport = FakeTransport(ProviderError("HTTP 429 rate limited"))
        provider = GeminiProvider(GEMINI_KEY, transport=transport)
        with self.assertRaises(OllamaUnavailable):
            provider.chat("hello")
        self.assertEqual(len(transport.calls), 1)

    def test_gemini_chat_retries_without_thinking_after_a_400(self):
        transport = FakeTransport(
            ProviderError("HTTP 400 from the AI provider. thinkingLevel not supported"),
            gemini_completion("ok"),
        )
        provider = GeminiProvider(GEMINI_KEY, transport=transport)
        self.assertEqual(provider.chat("hello"), "ok")
        self.assertIn("thinkingConfig", transport.calls[0]["payload"]["generationConfig"])
        self.assertNotIn("thinkingConfig", transport.calls[1]["payload"]["generationConfig"])

    def test_groq_retries_in_json_object_mode_after_a_400(self):
        transport = FakeTransport(
            ProviderError("HTTP 400 from the AI provider. json_schema is not supported for this model"),
            groq_completion('{"goal": "test"}'),
        )
        provider = GroqProvider(GROQ_KEY, transport=transport)
        result = provider.structured_chat([{"role": "user", "content": "plan"}], {"type": "object"})
        self.assertEqual(result, {"goal": "test"})
        self.assertEqual(transport.calls[0]["payload"]["response_format"]["type"], "json_schema")
        self.assertEqual(transport.calls[1]["payload"]["response_format"], {"type": "json_object"})


class GeminiSchemaTests(unittest.TestCase):
    def test_task_plan_schema_is_convertible(self):
        converted = to_gemini_schema(TaskPlan.model_json_schema())
        serialized = json.dumps(converted)
        for forbidden in ("$defs", "$ref", "additionalProperties"):
            self.assertNotIn(forbidden, serialized)
        self.assertEqual(converted["type"], "OBJECT")
        self.assertIn("steps", converted["properties"])
        steps = converted["properties"]["steps"]
        self.assertEqual(steps["type"], "ARRAY")
        self.assertEqual(steps["items"]["type"], "OBJECT")
        self.assertIn("title", steps["items"]["properties"])
        self.assertEqual(steps["items"]["properties"]["risk"]["enum"], ["low", "medium", "high"])

    def test_nullable_and_union_types_are_folded(self):
        converted = to_gemini_schema(
            {"type": "object", "properties": {"note": {"type": ["string", "null"]}}}
        )
        self.assertEqual(converted["properties"]["note"]["type"], "STRING")
        self.assertTrue(converted["properties"]["note"]["nullable"])

    def test_unsupported_keywords_are_dropped(self):
        converted = to_gemini_schema(
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {"name": {"type": "string", "maxLength": 10, "examples": ["a"]}},
            }
        )
        self.assertNotIn("additionalProperties", converted)
        self.assertNotIn("examples", converted["properties"]["name"])
        self.assertEqual(converted["properties"]["name"]["maxLength"], 10)


class LocalProviderContractTests(unittest.TestCase):
    def test_chat_accepts_a_timeout_override(self):
        provider = OllamaProvider("http://127.0.0.1:9", "qwen2.5:3b", timeout=120)
        with self.assertRaises(OllamaUnavailable):
            provider.chat("hello", timeout=1)

    def test_shared_system_prompt_is_used_by_every_provider(self):
        from jarvis.intelligence.ollama_provider import CHAT_SYSTEM_PROMPT

        transport = FakeTransport(groq_completion("ok"))
        GroqProvider(GROQ_KEY, transport=transport).chat("hello")
        messages = transport.calls[0]["payload"]["messages"]
        self.assertEqual(messages[0], {"role": "system", "content": CHAT_SYSTEM_PROMPT})


if __name__ == "__main__":
    unittest.main()
