"""A rate limit is a wait, not a broken provider, and history has a budget.

Two failures from his machine, held here so they cannot come back:

* Groq answered 429 with "Please try again in 4.065s" and the code fell straight
  through to the local model. The hint is read now (header or body), the wait is
  capped so a turn cannot hang, the same request is retried once, and the wait and
  its outcome go to the audit log.
* One request cost about 4,400 tokens against an 8,000-tokens-a-minute limit, and
  most of it was conversation history. History is now bounded by tokens, newest
  first, dropping whole messages instead of cutting one in half.
"""

import json
import unittest

from jarvis.intelligence import providers as providers_module
from jarvis.intelligence.assistant import AssistantTurn
from jarvis.intelligence.ollama_provider import (
    CHAT_SYSTEM_PROMPT,
    HISTORY_TOKEN_BUDGET,
    bounded_history,
    estimate_tokens,
    history_messages,
)
from jarvis.intelligence.providers import (
    ProviderError,
    ResilientProvider,
    retry_after_hint,
)

# The shape a real conversation has: ten exchanges, each message a few hundred
# characters, which is what the old code sent whole and truncated at 1,200.
TWENTY_TURNS = []
for index in range(10):
    TWENTY_TURNS.append({"role": "user", "content": (f"سؤال رقم {index} عن الشغل والمذاكرة والوقت " * 34)[:1200]})
    TWENTY_TURNS.append({"role": "assistant", "content": (f"رد رقم {index} على السؤال اللي فات " * 40)[:1200]})


class RetryHintTests(unittest.TestCase):
    def test_the_provider_s_own_wait_is_read(self):
        text = ('HTTP 429 from the AI provider. {"error":{"message":"Rate limit reached ... '
                'Please try again in 4.065s. Need more tokens?"}}')
        self.assertAlmostEqual(retry_after_hint(text), 4.065, places=3)

    def test_other_units_and_wordings(self):
        cases = {
            "try again in 900ms": 0.9,
            "Please try again in 2 seconds": 2.0,
            "try again in 1.5 minutes": 90.0,
            "no hint here": 0.0,
            "": 0.0,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertAlmostEqual(retry_after_hint(text), expected, places=3)

    def test_a_transport_429_carries_the_status_and_the_hint(self):
        from jarvis.intelligence.providers import GroqProvider

        def transport(url, payload, headers, timeout):
            raise ProviderError("HTTP 429 from the AI provider. Please try again in 3.5s.", status=429, retry_after=3.5)

        provider = GroqProvider("gsk_test", "openai/gpt-oss-20b", transport=transport)
        with self.assertRaises(ProviderError) as caught:
            provider.chat("مرحبا")
        self.assertEqual(caught.exception.status, 429)
        self.assertAlmostEqual(caught.exception.retry_after, 3.5)


class RateLimitWaitTests(unittest.TestCase):
    def setUp(self):
        self.sleeps = []
        self.audit = []
        self.original_sleep = providers_module.time.sleep
        providers_module.time.sleep = lambda seconds: self.sleeps.append(seconds)
        self.addCleanup(setattr, providers_module.time, "sleep", self.original_sleep)

    def build(self, failures):
        calls = {"n": 0}

        class Primary:
            name = "groq"
            model = "openai/gpt-oss-20b"
            is_cloud = True
            timeout = 15

            def chat(self, message, history=None, max_tokens=384, timeout=None):
                calls["n"] += 1
                if calls["n"] <= failures:
                    raise ProviderError("HTTP 429 ... Please try again in 4.065s.", status=429, retry_after=4.065)
                return "تم."

        class Fallback:
            name = "local"
            model = "qwen2.5:3b"
            is_cloud = False
            timeout = 60

            def chat(self, message, history=None, max_tokens=384, timeout=None):
                return "من المحلي."

        provider = ResilientProvider(Primary(), Fallback(), retries=1, deadline_seconds=25)
        provider.audit = lambda event, detail: self.audit.append((event, detail))
        return provider, calls

    def test_a_429_waits_the_hint_then_retries_the_same_request(self):
        provider, calls = self.build(failures=1)
        reply, meta = provider.chat_with_meta("مرحبا")
        self.assertEqual(reply, "تم.")
        self.assertFalse(meta.fallback)
        self.assertEqual(calls["n"], 2)
        self.assertEqual(len(self.sleeps), 1)
        self.assertAlmostEqual(self.sleeps[0], 4.065, places=3)
        self.assertEqual([event for event, _ in self.audit], ["ai_rate_limit_wait"])
        self.assertAlmostEqual(self.audit[0][1]["hint_seconds"], 4.065, places=3)

    def test_the_wait_is_capped_so_a_turn_cannot_hang(self):
        provider, _ = self.build(failures=1)
        provider.MAX_RATE_LIMIT_WAIT = 10.0
        original = providers_module.ProviderError
        del original

        class Slow:
            name = "groq"
            model = "openai/gpt-oss-20b"
            is_cloud = True
            timeout = 15

            def __init__(self):
                self.calls = 0

            def chat(self, message, history=None, max_tokens=384, timeout=None):
                self.calls += 1
                if self.calls == 1:
                    raise ProviderError("HTTP 429 ... try again in 90 seconds.", status=429, retry_after=90)
                return "تم."

        class Fallback:
            name = "local"
            model = "qwen2.5:3b"
            is_cloud = False
            timeout = 60

            def chat(self, message, history=None, max_tokens=384, timeout=None):
                return "من المحلي."

        provider = ResilientProvider(Slow(), Fallback(), retries=1, deadline_seconds=25)
        provider.audit = lambda event, detail: self.audit.append((event, detail))
        reply, _ = provider.chat_with_meta("مرحبا")
        self.assertEqual(reply, "تم.")
        self.assertEqual(self.sleeps, [10.0])

    def test_a_wait_that_would_eat_the_deadline_falls_back_instead(self):
        provider, _ = self.build(failures=2)
        provider.deadline_seconds = 5
        reply, meta = provider.chat_with_meta("مرحبا")
        self.assertTrue(meta.fallback)
        self.assertEqual(reply, "من المحلي.")
        self.assertEqual(self.sleeps, [])
        # Both attempts were rate limited, and neither wait was taken: the turn
        # did not hang, it fell back to the local model.
        self.assertIn("ai_rate_limit_gave_up", {event for event, _ in self.audit})


class HistoryBudgetTests(unittest.TestCase):
    def test_a_twenty_turn_history_fits_the_budget(self):
        kept = bounded_history(TWENTY_TURNS)
        self.assertLessEqual(sum(estimate_tokens(item["content"]) for item in kept), HISTORY_TOKEN_BUDGET)
        self.assertGreater(len(kept), 0)

    def test_it_keeps_the_newest_turns_and_drops_the_oldest(self):
        kept = bounded_history(TWENTY_TURNS)
        self.assertEqual(kept[-1], TWENTY_TURNS[-1])
        self.assertNotIn(TWENTY_TURNS[0], kept)

    def test_a_message_is_never_cut_in_half_to_fit(self):
        history = [
            {"role": "user", "content": "أ" * 5000},
            {"role": "assistant", "content": "قصير"},
        ]
        kept = bounded_history(history, budget=200)
        self.assertEqual([item["content"] for item in kept], ["قصير"])

    def test_history_messages_uses_the_budget_too(self):
        kept = history_messages(TWENTY_TURNS)
        self.assertLessEqual(sum(estimate_tokens(item["content"]) for item in kept), HISTORY_TOKEN_BUDGET)

    def test_the_budget_is_the_constant_it_says(self):
        self.assertEqual(HISTORY_TOKEN_BUDGET, 1200)


class RequestSizeTests(unittest.TestCase):
    """What one structured chat request costs, before and after the budget."""

    def build_messages(self, history):
        return [
            {"role": "system", "content": CHAT_SYSTEM_PROMPT},
            {"role": "system", "content": json.dumps(AssistantTurn.model_json_schema(), ensure_ascii=False)},
            *history,
            {"role": "user", "content": "افتح يوتيوب"},
        ]

    def old_history(self, history):
        # What the code sent before: the last eight messages, each up to 1,200 chars.
        return [
            {"role": item["role"], "content": item["content"][:1200]}
            for item in (history or [])[-8:]
            if item.get("role") in {"user", "assistant"}
        ]

    def total(self, messages):
        return sum(estimate_tokens(item["content"]) for item in messages)

    def test_the_history_cut_is_what_makes_the_request_smaller(self):
        before = self.total(self.build_messages(self.old_history(TWENTY_TURNS)))
        after = self.total(self.build_messages(bounded_history(TWENTY_TURNS)))
        self.assertLess(after, before)
        # The prompt and the tool schema are untouched by this change.
        fixed = self.total(self.build_messages([]))
        self.assertLess(fixed, after)


if __name__ == "__main__":
    unittest.main()
