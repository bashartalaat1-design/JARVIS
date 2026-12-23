"""Every turn ends, and a heavy one never lands on the small local model.

"بيفكر كتير وميرجعش" is two failures in one sentence: a turn with no upper bound,
and a fallback that hands a hard request to a 3B model on the laptop. These tests
pin both: the whole turn has a deadline that the fallback is inside of, and a
request that needs a capable provider says so in one line instead of falling back.
"""
from __future__ import annotations

import time
import unittest

from jarvis.intelligence.ollama_provider import OllamaUnavailable
from jarvis.intelligence.providers import (
    HeavyRequestUnavailable,
    ProviderError,
    ResilientProvider,
)


class RecordingProvider:
    """A provider that answers, fails, or takes its time, and records what it was asked."""

    is_cloud = True

    def __init__(self, name="cloud", *, error=None, delay=0.0, answer="answer", timeout=30):
        self.name = name
        self.model = f"{name}-model"
        self.timeout = timeout
        self.error = error
        self.delay = delay
        self.answer = answer
        self.calls: list[float | None] = []

    def chat(self, message, history=None, max_tokens=384, timeout=None):
        self.calls.append(timeout)
        if self.delay:
            time.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return self.answer

    def structured_chat(self, messages, schema, options=None, timeout=None):
        return {"reply": self.chat("", timeout=timeout)}

    def status(self):
        return {"provider": self.name, "connected": True, "model": self.model}


class HeavyTests(unittest.TestCase):
    def test_a_heavy_request_never_falls_back_to_the_local_model(self):
        primary = RecordingProvider("groq", error=ProviderError("HTTP 429", status=429))
        local = RecordingProvider("ollama", answer="local answer")
        provider = ResilientProvider(primary, local, retries=0, deadline_seconds=5)

        with self.assertRaises(HeavyRequestUnavailable) as caught:
            provider.structured_chat([{"role": "user", "content": "x"}], {}, heavy=True)

        self.assertEqual(local.calls, [], "the small local model must not be asked")
        self.assertTrue(caught.exception.heavy)
        self.assertEqual(caught.exception.provider, "groq")
        self.assertIn("groq", str(caught.exception))

    def test_the_heavy_failure_is_written_to_the_audit_log(self):
        events = []
        primary = RecordingProvider("groq", error=ProviderError("boom", status=500))
        provider = ResilientProvider(primary, RecordingProvider("ollama"), retries=0, deadline_seconds=5)
        provider.audit = lambda event, detail: events.append((event, detail))

        with self.assertRaises(HeavyRequestUnavailable):
            provider.chat("x", heavy=True)

        self.assertIn("ai_heavy_no_fallback", [event for event, _ in events])

    def test_an_ordinary_request_still_falls_back(self):
        primary = RecordingProvider("groq", error=ProviderError("boom", status=500))
        local = RecordingProvider("ollama", answer="local answer")
        provider = ResilientProvider(primary, local, retries=0, deadline_seconds=5)

        reply, meta = provider.chat_with_meta("x")

        self.assertEqual(reply, "local answer")
        self.assertTrue(meta.fallback)

    def test_the_error_is_an_ollama_unavailable_so_the_route_catches_it(self):
        self.assertTrue(issubclass(HeavyRequestUnavailable, OllamaUnavailable))


class DeadlineTests(unittest.TestCase):
    def test_the_fallback_gets_only_what_is_left_of_the_turn(self):
        primary = RecordingProvider("groq", error=ProviderError("boom", status=500))
        local = RecordingProvider("ollama", answer="local answer", timeout=120)
        provider = ResilientProvider(
            primary, local, retries=0, deadline_seconds=1, answer_deadline_seconds=3
        )

        provider.chat_with_meta("x")

        self.assertEqual(len(local.calls), 1)
        self.assertLessEqual(local.calls[0], 3.0, "the fallback may not exceed the turn deadline")
        self.assertLess(local.calls[0], 120, "the local model's own 120 s timeout is not the bound")

    def test_a_turn_that_runs_out_of_time_says_so_instead_of_waiting(self):
        # The primary eats the whole turn; the fallback is never handed a request
        # with no time left, and the error says which deadline ran out.
        # The provider layer floors a deadline at one second, so the primary has to
        # eat that second for the fallback to have no time left.
        primary = RecordingProvider("groq", error=ProviderError("boom", status=500), delay=1.2, timeout=1.2)
        local = RecordingProvider("ollama", answer="local", timeout=120)
        provider = ResilientProvider(
            primary, local, retries=0, deadline_seconds=1, answer_deadline_seconds=1,
            min_attempt_seconds=0,
        )

        started = time.monotonic()
        with self.assertRaises(OllamaUnavailable) as caught:
            provider.chat_with_meta("x")
        elapsed = time.monotonic() - started

        self.assertLess(elapsed, 3.0, "the turn must end near its deadline, not at 120 s")
        self.assertIn("No answer inside", str(caught.exception))
        self.assertNotIsInstance(caught.exception, HeavyRequestUnavailable)
        self.assertEqual(local.calls, [], "no fallback attempt with the deadline spent")

    def test_a_slow_primary_is_cut_at_its_own_timeout(self):
        primary = RecordingProvider("groq", delay=5.0, timeout=0.2)
        provider = ResilientProvider(primary, None, retries=0, deadline_seconds=0.3,
                                     min_attempt_seconds=0)

        # The provider itself honours the timeout it is handed; what is checked here
        # is that the layer passes the deadline rather than the provider's default.
        provider._run(lambda prov, timeout: prov.chat("x", timeout=timeout))
        self.assertLessEqual(primary.calls[0], 0.3)

    def test_the_app_sets_a_turn_deadline(self):
        from jarvis.core.config import Settings

        self.assertGreater(Settings().answer_deadline_seconds, 0)
        self.assertLessEqual(Settings().answer_deadline_seconds, 120)


if __name__ == "__main__":
    unittest.main()
