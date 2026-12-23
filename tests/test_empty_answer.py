"""An empty answer from Groq, and why it must never reach him as a bare 503.

His log: "Groq rejected the structured request; retrying in JSON object mode" then
"Groq returned an empty response" twice, then the fallback to a 3B local model, then
503. The cause was a reasoning model with a 420-token budget: it spent the budget
thinking and returned empty content. These tests hold the fix: a token floor, the
right effort setting for that model family, one immediate retry with a bigger
budget, and a named line instead of a 503 when a capable provider is configured.
"""
from __future__ import annotations

import json
import unittest

from jarvis.intelligence import self_check
from jarvis.intelligence.assistant import AssistantTurn
from jarvis.intelligence.providers import (
    REASONING_EFFORT,
    STRUCTURED_RETRY_TOKENS,
    STRUCTURED_TOKEN_FLOOR,
    EmptyAnswerUnavailable,
    EmptyResponseError,
    GroqProvider,
    ProviderError,
    ResilientProvider,
)

KEY = "gsk_test_key"


class Transport:
    def __init__(self, *results):
        self.results = list(results)
        self.calls = []

    def __call__(self, url, payload, headers, timeout):
        self.calls.append({"payload": payload, "timeout": timeout})
        if not self.results:
            raise AssertionError("Unexpected extra provider call")
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def completion(text):
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


EMPTY = completion("")
GOOD = completion(json.dumps({"reply": "تمام.", "tool": "none"}))


class EmptyAnswerTests(unittest.TestCase):
    def test_empty_content_is_its_own_failure_class(self):
        # Two empties: the provider's own retry, then the error.
        provider = GroqProvider(KEY, "llama-3.3-70b-versatile", transport=Transport(EMPTY, EMPTY))

        with self.assertRaises(EmptyResponseError) as caught:
            provider.structured_chat([{"role": "user", "content": "x"}], AssistantTurn.model_json_schema())

        self.assertTrue(caught.exception.empty)
        self.assertEqual(caught.exception.provider, "groq")
        self.assertIn("empty", str(caught.exception))

    def test_the_structured_request_asks_for_at_least_the_floor(self):
        transport = Transport(GOOD)
        provider = GroqProvider(KEY, "llama-3.3-70b-versatile", transport=transport)

        # The assistant asks for 420 tokens; the floor is what actually goes out.
        provider.structured_chat(
            [{"role": "user", "content": "x"}], AssistantTurn.model_json_schema(), {"num_predict": 420}
        )

        self.assertEqual(transport.calls[0]["payload"]["max_tokens"], STRUCTURED_TOKEN_FLOOR)
        self.assertGreaterEqual(STRUCTURED_TOKEN_FLOOR, 900)

    def test_a_reasoning_model_is_asked_to_think_less(self):
        transport = Transport(GOOD)
        provider = GroqProvider(KEY, "openai/gpt-oss-20b", transport=transport)

        provider.structured_chat([{"role": "user", "content": "x"}], AssistantTurn.model_json_schema())

        self.assertEqual(transport.calls[0]["payload"]["reasoning_effort"], REASONING_EFFORT)

    def test_a_non_reasoning_model_is_not_sent_the_field_it_would_reject(self):
        transport = Transport(GOOD)
        provider = GroqProvider(KEY, "llama-3.3-70b-versatile", transport=transport)

        provider.structured_chat([{"role": "user", "content": "x"}], AssistantTurn.model_json_schema())

        self.assertNotIn("reasoning_effort", transport.calls[0]["payload"])

    def test_an_empty_answer_is_retried_once_with_a_bigger_budget(self):
        transport = Transport(EMPTY, GOOD)
        provider = GroqProvider(KEY, "openai/gpt-oss-20b", transport=transport)

        result = provider.structured_chat([{"role": "user", "content": "x"}], AssistantTurn.model_json_schema())

        self.assertEqual(result["reply"], "تمام.")
        self.assertEqual(len(transport.calls), 2)
        self.assertGreaterEqual(transport.calls[1]["payload"]["max_tokens"], STRUCTURED_RETRY_TOKENS)

    def test_two_empty_answers_raise_and_are_not_retried_a_third_time(self):
        transport = Transport(EMPTY, EMPTY)
        provider = GroqProvider(KEY, "openai/gpt-oss-20b", transport=transport)

        with self.assertRaises(EmptyResponseError):
            provider.structured_chat([{"role": "user", "content": "x"}], AssistantTurn.model_json_schema())
        self.assertEqual(len(transport.calls), 2)

    def test_a_json_schema_rejection_still_falls_back_to_json_object_mode(self):
        transport = Transport(ProviderError("HTTP 400 from the provider"), GOOD)
        provider = GroqProvider(KEY, "llama-3.3-70b-versatile", transport=transport)

        result = provider.structured_chat([{"role": "user", "content": "x"}], AssistantTurn.model_json_schema())

        self.assertEqual(result["reply"], "تمام.")
        self.assertEqual(transport.calls[1]["payload"]["response_format"], {"type": "json_object"})


class Local:
    name = "ollama"
    is_cloud = False
    model = "qwen2.5:3b"
    timeout = 5

    def __init__(self, reply="local answer", error=None):
        self.reply = reply
        self.error = error
        self.calls = 0

    def structured_chat(self, messages, schema, options=None, timeout=None, **kwargs):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return {"reply": self.reply, "tool": "none"}

    def chat(self, message, history=None, max_tokens=384, timeout=None, **kwargs):
        return self.reply


class ResilientEmptyTests(unittest.TestCase):
    def provider(self, local=None, **kwargs):
        groq = GroqProvider(KEY, "openai/gpt-oss-20b", transport=Transport(EMPTY, EMPTY))
        return ResilientProvider(groq, local, retries=0, deadline_seconds=5, **kwargs)

    def test_a_heavy_request_with_an_empty_answer_does_not_reach_the_local_model(self):
        local = Local()
        provider = self.provider(local)

        with self.assertRaises(EmptyAnswerUnavailable) as caught:
            provider.structured_chat([{"role": "user", "content": "x"}], {}, heavy=True)

        self.assertEqual(local.calls, 0)
        self.assertTrue(caught.exception.empty)
        self.assertEqual(caught.exception.provider, "groq")

    def test_an_ordinary_request_may_still_be_answered_locally(self):
        local = Local()
        provider = self.provider(local)

        result = provider.structured_chat([{"role": "user", "content": "x"}], {})

        self.assertEqual(result["reply"], "local answer")
        self.assertEqual(local.calls, 1)

    def test_the_empty_answer_is_written_to_the_audit_log(self):
        events = []
        provider = self.provider(Local(), )
        provider.audit = lambda event, detail: events.append((event, detail))

        with self.assertRaises(EmptyAnswerUnavailable):
            provider.structured_chat([{"role": "user", "content": "x"}], {}, heavy=True)

        self.assertIn("ai_empty_answer", [event for event, _ in events])


class SelfCheckTests(unittest.TestCase):
    class Good:
        name = "groq"
        model = "llama-3.3-70b-versatile"

        def structured_chat(self, messages, schema, options=None, timeout=None):
            self.options = options
            self.schema = schema
            return {"reply": "الاتصال شغال.", "tool": "none"}

    class Empty:
        name = "groq"
        model = "openai/gpt-oss-20b"

        def structured_chat(self, messages, schema, options=None, timeout=None):
            raise EmptyResponseError("Groq returned an empty answer", provider="groq")

    def test_a_working_provider_reports_ok_with_the_real_schema(self):
        provider = self.Good()

        result = self_check.run(provider)

        self.assertTrue(result["ok"])
        self.assertEqual(result["provider"], "groq")
        self.assertIn("reply", provider.schema["properties"])

    def test_an_empty_provider_reports_the_failure_and_marks_it_empty(self):
        result = self_check.run(self.Empty())

        self.assertFalse(result["ok"])
        self.assertTrue(result["empty"])
        self.assertIn("empty", result["error"])
        self.assertIn("groq", self_check.line(result, arabic=False))

    def test_the_line_says_which_model_answered(self):
        line = self_check.line(self_check.run(self.Good()), arabic=False)

        self.assertIn("llama-3.3-70b-versatile", line)


if __name__ == "__main__":
    unittest.main()
