"""A model that is not on his key must never take the chat down.

Groq answered 404 model_not_found for the model we had pinned, and every structured
turn became a failure. What is pinned here: the default is the replacement Groq names,
a 404 moves to the next model instead of ending the turn, the audit and the reply say
which model answered, the self-check lists the whole chain, and a key with no usable
model at all says so and names the console page.
"""
from __future__ import annotations

import unittest
from unittest.mock import patch

from jarvis.intelligence.providers import (
    DEFAULT_GROQ_MODEL,
    GROQ_MODEL_CHAIN,
    GroqProvider,
    ModelUnavailable,
    ProviderError,
)
from jarvis.intelligence import self_check

SCHEMA = {"type": "object", "properties": {"reply": {"type": "string"}}, "required": ["reply"]}
OK = {"choices": [{"message": {"content": '{"reply": "تمام"}'}}]}


class ChainTests(unittest.TestCase):
    def provider(self, **kwargs):
        return GroqProvider("key", **kwargs)

    def test_the_default_is_the_model_groq_names_as_the_replacement(self):
        self.assertEqual(DEFAULT_GROQ_MODEL, "openai/gpt-oss-120b")
        self.assertIn(DEFAULT_GROQ_MODEL, GROQ_MODEL_CHAIN)
        self.assertIn("llama-3.1-8b-instant", GROQ_MODEL_CHAIN)

    def test_the_configured_model_is_tried_first_and_each_model_once(self):
        provider = self.provider(model="openai/gpt-oss-20b")

        chain = provider.model_chain

        self.assertEqual(chain[0], "openai/gpt-oss-20b")
        self.assertEqual(len(chain), len(set(chain)))
        self.assertIn("openai/gpt-oss-120b", chain)

    def test_a_404_moves_to_the_next_model_instead_of_ending_the_turn(self):
        provider = self.provider(model="gone-model")
        calls: list[str] = []

        def call(url, payload, headers, timeout=None):
            calls.append(payload["model"])
            if payload["model"] == "gone-model":
                raise ProviderError("Groq returned HTTP 404: model_not_found", status=404)
            return OK

        provider._call = call

        answer = provider.structured_chat([{"role": "user", "content": "hi"}], SCHEMA)

        self.assertEqual(answer, {"reply": "تمام"})
        self.assertEqual(calls[0], "gone-model")
        self.assertEqual(calls[1], GROQ_MODEL_CHAIN[0])
        self.assertEqual(provider.answered_by, GROQ_MODEL_CHAIN[0])
        self.assertIn("gone-model", provider.unavailable_models)

    def test_a_rate_limit_is_not_a_reason_to_change_model(self):
        provider = self.provider()

        def call(url, payload, headers, timeout=None):
            raise ProviderError("Groq returned HTTP 429: rate limited", status=429)

        provider._call = call

        with self.assertRaises(ProviderError) as caught:
            provider.chat("hi")

        self.assertEqual(getattr(caught.exception, "status", 0), 429)

    def test_every_model_missing_is_one_named_failure(self):
        provider = self.provider(model="gone-model")

        def call(url, payload, headers, timeout=None):
            raise ProviderError("Groq returned HTTP 404: model_not_found", status=404)

        provider._call = call

        with self.assertRaises(ModelUnavailable) as caught:
            provider.chat("hi")

        self.assertEqual(caught.exception.reason, "model_unavailable")
        self.assertIn("no usable model", str(caught.exception))

    def test_the_reasoning_handling_follows_the_model_that_is_tried(self):
        provider = self.provider(model="llama-3.1-8b-instant")
        seen: list[dict] = []

        def call(url, payload, headers, timeout=None):
            seen.append(dict(payload))
            return OK

        provider._call = call
        provider.structured_chat([{"role": "user", "content": "hi"}], SCHEMA)

        self.assertNotIn("reasoning_effort", seen[0])
        self.assertGreaterEqual(seen[0]["max_tokens"], 900)

    def test_a_gpt_oss_model_gets_the_low_reasoning_effort(self):
        provider = self.provider(model="openai/gpt-oss-120b")
        seen: list[dict] = []

        def call(url, payload, headers, timeout=None):
            seen.append(dict(payload))
            return OK

        provider._call = call
        provider.structured_chat([{"role": "user", "content": "hi"}], SCHEMA)

        self.assertEqual(seen[0]["reasoning_effort"], "low")


class StatusTests(unittest.TestCase):
    def test_the_status_lists_every_model_in_the_chain_with_its_own_answer(self):
        provider = GroqProvider("key", model="gone-model")
        provider._call = lambda url, payload, headers, timeout=None: {
            "data": [{"id": "openai/gpt-oss-20b"}, {"id": "llama-3.1-8b-instant"}]
        }

        status = provider.status()

        chain = {row["model"]: row["available"] for row in status["chain"]}
        self.assertFalse(chain["gone-model"])
        self.assertTrue(chain["openai/gpt-oss-20b"])
        self.assertEqual(status["usable_model"], "openai/gpt-oss-20b")


class SelfCheckChainTests(unittest.TestCase):
    def test_the_self_check_reports_every_model_in_the_chain(self):
        provider = GroqProvider("key", model="gone-model")

        def call(instance, url, payload, headers, timeout=None):
            if instance.model == "gone-model":
                raise ProviderError("Groq returned HTTP 404: model_not_found", status=404)
            return OK

        with patch.object(GroqProvider, "_call", call):
            report = self_check.run_chain(provider)

        self.assertEqual(len(report["models"]), len(provider.model_chain))
        self.assertTrue(report["ok"])
        self.assertEqual(report["usable_model"], GROQ_MODEL_CHAIN[0])

    def test_a_key_with_no_usable_model_reports_no_usable_model(self):
        provider = GroqProvider("key", model="gone-model")

        def call(instance, url, payload, headers, timeout=None):
            raise ProviderError("Groq returned HTTP 404: model_not_found", status=404)

        with patch.object(GroqProvider, "_call", call):
            report = self_check.run_chain(provider)

        self.assertFalse(report["ok"])
        self.assertEqual(report["usable_model"], "")


if __name__ == "__main__":
    unittest.main()
