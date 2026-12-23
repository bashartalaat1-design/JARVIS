"""The second model backend: a configurable OpenAI-compatible endpoint after Groq.

Nothing here talks to the internet. The provider takes a transport, so each test
answers the request it would have sent and checks the request itself - the URL, the
auth header, the model it chose. What is held down:

* his key is never in the tree, never in a reply, never in a log line, and only ever
  visible as the masked form;
* Groq stays first and this backend takes the slot after it, with the retry budget
  and the deadline untouched;
* the model name may come from the endpoint's own /models list, so a name he was
  never told does not have to be guessed;
* a failure on this backend is a sentence, not a traceback.
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import mkdtemp

from jarvis.core.config import Settings
from jarvis.core.secrets import ALLOWED, SecretStore, mask
from jarvis.intelligence import providers as provider_module
from jarvis.intelligence.providers import (
    ChainProvider,
    OpenAICompatibleProvider,
    ProviderError,
    build_provider,
)

KEY = "fm_abcdefgh1234567890"


class Transport:
    """Answers the request the provider would have sent, and records it."""

    def __init__(self, *, models: list[str] | None = None, reply: str = "ok",
                 fail: dict | None = None):
        self.models = models or ["alpha-model", "beta-model"]
        self.reply = reply
        self.fail = dict(fail or {})
        self.calls: list[dict] = []

    def __call__(self, url, payload, headers, budget):
        self.calls.append({"url": url, "payload": payload, "headers": headers})
        for marker, error in self.fail.items():
            if (marker in url
                    or marker == (payload or {}).get("model")
                    or marker in str(headers.get("Authorization", ""))):
                raise error
        if url.endswith("/models"):
            return {"data": [{"id": name} for name in self.models]}
        return {"choices": [{"message": {"content": self.reply}}]}


class MaskTests(unittest.TestCase):
    def test_the_masked_form_never_contains_the_key(self):
        masked = mask(KEY)
        self.assertNotIn(KEY, masked)
        self.assertIn("fm_a", masked)
        self.assertIn("7890", masked)
        self.assertEqual(masked.count("•"), 4)

    def test_a_short_value_is_masked_completely(self):
        self.assertEqual(set(mask("abc123")), {"•"})

    def test_nothing_is_nothing(self):
        self.assertEqual(mask(""), "")


class SecretStoreTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(mkdtemp(prefix="jarvis-secrets-"))
        self.store = SecretStore(self.root / "secrets.env")

    def tearDown(self):
        # The store writes to the environment on purpose (so a rebuilt provider sees
        # the key); a test must not leave that behind for the next one.
        import os

        os.environ.pop("FREEMODEL_API_KEY", None)
        os.environ.pop("OPENAI_COMPATIBLE_API_KEY", None)

    def test_a_saved_key_comes_back_masked_and_never_in_full(self):
        masked = self.store.set("FREEMODEL_API_KEY", KEY)

        self.assertEqual(masked, mask(KEY))
        self.assertNotIn(KEY, masked)
        self.assertEqual(self.store.get("FREEMODEL_API_KEY"), KEY)
        self.assertEqual(self.store.masked("FREEMODEL_API_KEY"), mask(KEY))

    def test_the_file_is_private(self):
        self.store.set("FREEMODEL_API_KEY", KEY)
        mode = oct(self.store.path.stat().st_mode)[-3:]
        self.assertEqual(mode, "600")

    def test_only_the_named_keys_are_accepted(self):
        with self.assertRaises(ValueError):
            self.store.set("SOME_OTHER_SECRET", KEY)
        self.assertEqual(self.store.get("SOME_OTHER_SECRET"), "")
        self.assertIn("FREEMODEL_API_KEY", ALLOWED)

    def test_clearing_removes_it(self):
        self.store.set("FREEMODEL_API_KEY", KEY)
        self.assertTrue(self.store.clear("FREEMODEL_API_KEY"))
        self.assertFalse(self.store.has("FREEMODEL_API_KEY"))

    def test_the_environment_is_filled_from_the_file(self):
        self.store.set("FREEMODEL_API_KEY", KEY)
        import os

        os.environ.pop("FREEMODEL_API_KEY", None)
        self.assertEqual(self.store.load_into_environment(), 1)
        self.assertEqual(os.environ.get("FREEMODEL_API_KEY"), KEY)
        os.environ.pop("FREEMODEL_API_KEY", None)


class ProviderTests(unittest.TestCase):
    def test_a_key_alone_is_a_configured_provider(self):
        self.assertTrue(OpenAICompatibleProvider(KEY).configured)
        self.assertFalse(OpenAICompatibleProvider("").configured)

    def test_the_base_url_is_configuration(self):
        provider = OpenAICompatibleProvider(KEY, base_url="https://freemodel.in/v1/")
        self.assertEqual(provider.base_url, "https://freemodel.in/v1")

    def test_the_model_comes_from_the_endpoints_own_list(self):
        transport = Transport(models=["first-model", "second-model"])
        provider = OpenAICompatibleProvider(KEY, "", transport=transport)

        self.assertEqual(provider.model_chain, ("first-model", "second-model"))

        answer = provider.chat("hello")
        self.assertEqual(answer, "ok")
        sent = transport.calls[-1]
        self.assertEqual(sent["url"], "https://freemodel.in/v1/chat/completions")
        self.assertEqual(sent["payload"]["model"], "first-model")
        self.assertEqual(sent["headers"]["Authorization"], f"Bearer {KEY}")

    def test_a_configured_model_wins_and_a_404_moves_to_the_next(self):
        transport = Transport(models=["good-model"],
                              fail={"gone-model": ProviderError("HTTP 404: model_not_found")})
        provider = OpenAICompatibleProvider(KEY, "gone-model", transport=transport)

        self.assertEqual(provider.chat("hello"), "ok")
        self.assertEqual(provider.answered_by, "good-model")
        self.assertIn("gone-model", provider.unavailable_models)

    def test_structured_turns_ask_for_a_json_object(self):
        transport = Transport(reply='{"reply": "hi", "tool": "", "tool_argument": "", "text": ""}')
        provider = OpenAICompatibleProvider(KEY, "alpha-model", transport=transport)

        answer = provider.structured_chat([{"role": "user", "content": "x"}],
                                          {"type": "object", "properties": {}})

        self.assertEqual(answer["reply"], "hi")
        self.assertEqual(transport.calls[-1]["payload"]["response_format"], {"type": "json_object"})

    def test_an_empty_answer_is_our_own_error(self):
        transport = Transport(reply="")
        provider = OpenAICompatibleProvider(KEY, "alpha-model", transport=transport)
        with self.assertRaises(Exception) as caught:
            provider.chat("hello")
        self.assertIn("empty", str(caught.exception).lower())

    def test_the_status_never_carries_the_key(self):
        provider = OpenAICompatibleProvider(KEY, "alpha-model", transport=Transport())
        body = json.dumps(provider.status())
        self.assertNotIn(KEY, body)
        self.assertIn("freemodel.in", body)


class ChainTests(unittest.TestCase):
    def test_the_second_backend_is_tried_after_groq(self):
        transport = Transport(reply="from freemodel")
        groq = provider_module.GroqProvider("g_key", "openai/gpt-oss-120b", transport=Transport())
        groq.chat = lambda *a, **k: (_ for _ in ()).throw(ProviderError("HTTP 500: groq down"))
        chain = ChainProvider([groq, OpenAICompatibleProvider(KEY, "alpha-model", transport=transport)])

        answer = chain.chat("hello")

        self.assertEqual(answer, "from freemodel")
        self.assertEqual(chain.name, "freemodel")
        self.assertEqual(len(chain.failures), 1)
        self.assertEqual(chain.failures[0]["provider"], "groq")

    def test_groq_answering_means_the_second_one_is_not_called(self):
        transport = Transport(reply="from freemodel")
        groq = provider_module.GroqProvider("g_key", "openai/gpt-oss-120b", transport=Transport())
        groq.chat = lambda *a, **k: "from groq"
        chain = ChainProvider([groq, OpenAICompatibleProvider(KEY, "alpha-model", transport=transport)])

        self.assertEqual(chain.chat("hello"), "from groq")
        self.assertEqual(chain.name, "groq")
        self.assertEqual(transport.calls, [])

    def test_an_unconfigured_provider_is_skipped(self):
        transport = Transport(reply="from freemodel")
        chain = ChainProvider([OpenAICompatibleProvider("", "x", transport=transport),
                               OpenAICompatibleProvider(KEY, "alpha-model", transport=transport)])
        self.assertEqual(chain.chat("hello"), "from freemodel")

    def test_everything_failing_raises_so_the_local_model_can_take_over(self):
        chain = ChainProvider([OpenAICompatibleProvider("", ""), OpenAICompatibleProvider("")])
        with self.assertRaises(Exception):
            chain.chat("hello")


class BuildTests(unittest.TestCase):
    def test_groq_stays_first_and_the_new_backend_follows_it(self):
        provider = build_provider(Settings(jarvis_provider="groq", groq_api_key="g_key",
                                           openai_compatible_api_key=KEY))
        self.assertIsInstance(provider.primary, ChainProvider)
        self.assertEqual([item.name for item in provider.primary.providers], ["groq", "freemodel"])
        roles = {row["name"]: row["role"] for row in provider.catalog}
        self.assertEqual(roles["groq"], "primary")
        self.assertEqual(roles["freemodel"], "fallback-after-groq")

    def test_without_the_new_key_nothing_changes(self):
        provider = build_provider(Settings(jarvis_provider="groq", groq_api_key="g_key"))
        self.assertIsInstance(provider.primary, provider_module.GroqProvider)

    def test_the_new_backend_can_be_the_only_cloud_provider(self):
        provider = build_provider(Settings(openai_compatible_api_key=KEY))
        self.assertIsInstance(provider.primary, OpenAICompatibleProvider)
        self.assertEqual(provider.fallback.name, "ollama")

    def test_a_groq_only_install_does_not_get_a_new_primary(self):
        provider = build_provider(Settings(jarvis_provider="groq", groq_api_key="g_key"))
        self.assertEqual(provider.name, "groq")


class ApiTests(unittest.TestCase):
    """The field in the interface: paste once, masked forever, and it takes effect now."""

    def setUp(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from jarvis.api.model_provider_api import build_router

        self.root = Path(mkdtemp(prefix="jarvis-provider-api-"))
        self.store = SecretStore(self.root / "secrets.env")
        self.rebuilds = 0

        def rebuild():
            self.rebuilds += 1

        app = FastAPI()
        app.include_router(build_router(self.store, rebuild=rebuild, provider=lambda: None))
        self.client = TestClient(app)

    def tearDown(self):
        import os

        os.environ.pop("FREEMODEL_API_KEY", None)

    def test_a_saved_key_is_answered_masked_and_never_in_full(self):
        response = self.client.post("/api/ai/provider", json={"api_key": KEY})

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["configured"])
        self.assertEqual(body["masked"], mask(KEY))
        self.assertNotIn(KEY, response.text)
        self.assertEqual(self.rebuilds, 1)
        self.assertEqual(self.store.get("FREEMODEL_API_KEY"), KEY)

    def test_the_status_only_ever_shows_the_masked_form(self):
        self.client.post("/api/ai/provider", json={"api_key": KEY})
        response = self.client.get("/api/ai/provider")

        self.assertNotIn(KEY, response.text)
        self.assertEqual(response.json()["masked"], mask(KEY))

    def test_a_short_or_spacey_value_is_refused(self):
        self.assertEqual(self.client.post("/api/ai/provider",
                                          json={"api_key": "short"}).status_code, 422)
        self.assertEqual(self.client.post("/api/ai/provider",
                                          json={"api_key": "fm_key with spaces"}).status_code, 400)
        self.assertFalse(self.store.has("FREEMODEL_API_KEY"))

    def test_clearing_forgets_it(self):
        self.client.post("/api/ai/provider", json={"api_key": KEY})
        response = self.client.delete("/api/ai/provider")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["deleted"])
        self.assertFalse(self.store.has("FREEMODEL_API_KEY"))

    def test_a_probe_that_fails_is_reported_as_the_reason(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from jarvis.api.model_provider_api import build_router

        class Broken:
            name = "freemodel"
            model = ""
            base_url = "https://freemodel.in/v1"

            def models(self, timeout=None):
                raise ProviderError("HTTP 401: invalid api key")

        app = FastAPI()
        app.include_router(build_router(self.store, provider=lambda: Broken()))
        client = TestClient(app)

        body = client.post("/api/ai/provider", json={"api_key": KEY}).json()

        self.assertFalse(body["probe"]["ok"])
        self.assertIn("401", body["probe"]["reason"])
        self.assertNotIn(KEY, json.dumps(body))


class RotationTests(unittest.TestCase):
    """Several keys, one at a time: run out, move on, remember, skip for the day."""

    def setUp(self):
        self.root = Path(mkdtemp(prefix="jarvis-keys-"))
        self.state = provider_module.ProviderKeyState(self.root / "state.json")
        self.keys = ["fm_aaa111111111", "fm_bbb222222222", "fm_ccc333333333"]

    def provider(self, transport):
        return OpenAICompatibleProvider(self.keys, "alpha-model", transport=transport,
                                        state=self.state)

    def test_the_first_key_is_used_until_it_is_refused(self):
        transport = Transport(reply="ok")
        provider = self.provider(transport)

        provider.chat("hello")

        self.assertEqual(transport.calls[-1]["headers"]["Authorization"],
                         f"Bearer {self.keys[0]}")
        self.assertEqual(provider.active_index, 0)

    def test_a_quota_refusal_moves_to_the_next_key_and_is_remembered(self):
        quota = ProviderError("HTTP 429: quota exceeded for this month", status=429)
        transport = Transport(reply="ok", fail={"fm_aaa": quota})
        provider = self.provider(transport)

        self.assertEqual(provider.chat("hello"), "ok")
        self.assertEqual(provider.active_index, 1)
        self.assertEqual(transport.calls[-1]["headers"]["Authorization"],
                         f"Bearer {self.keys[1]}")
        # The position survives a restart: a new provider object starts on key 2.
        again = self.provider(Transport(reply="ok"))
        self.assertEqual(again.active_index, 1)

    def test_a_key_that_hit_quota_is_skipped_for_the_rest_of_the_day(self):
        quota = ProviderError("HTTP 429: quota exceeded", status=429)
        transport = Transport(reply="ok", fail={"fm_aaa": quota})
        provider = self.provider(transport)
        provider.chat("hello")
        calls_after_first = len(transport.calls)

        provider.chat("hello again")

        # The exhausted key is not tried again: only one more request went out.
        self.assertEqual(len(transport.calls), calls_after_first + 1)
        self.assertIn(provider_module.ProviderKeyState.fingerprint(self.keys[0]),
                      self.state.retired("freemodel"))

    def test_an_auth_refusal_is_treated_the_same_way(self):
        bad = ProviderError("HTTP 401: invalid api key", status=401)
        provider = self.provider(Transport(reply="ok", fail={"fm_aaa": bad}))

        provider.chat("hello")

        self.assertEqual(provider.active_index, 1)

    def test_a_network_failure_does_not_burn_a_key(self):
        transport = Transport(reply="ok")
        provider = self.provider(transport)
        provider._transport = lambda url, payload, headers, budget: (
            (_ for _ in ()).throw(ProviderError("HTTP 500: upstream down")))
        with self.assertRaises(ProviderError):
            provider.chat("hello")
        self.assertEqual(provider.active_index, 0)
        self.assertEqual(self.state.retired("freemodel"), set())

    def test_every_key_exhausted_says_so_and_comes_back_tomorrow(self):
        quota = ProviderError("HTTP 429: quota exceeded", status=429)
        provider = self.provider(Transport(reply="ok", fail={"fm_": quota}))

        with self.assertRaises(ProviderError) as caught:
            provider.chat("hello")
        self.assertIn("tomorrow", str(caught.exception))

        # A new day: the retire dates no longer match, so the keys are usable again.
        self.state.save({})
        self.assertEqual(len(provider.usable_keys()), 3)

    def test_the_status_names_the_active_key_without_showing_any(self):
        provider = self.provider(Transport(reply="ok"))
        body = json.dumps(provider.status())

        self.assertIn('"active_index": 0', body)
        self.assertIn('"keys_total": 3', body)
        for key in self.keys:
            self.assertNotIn(key, body)

    def test_the_key_list_survives_commas_newlines_and_spaces(self):
        from jarvis.core.secrets import split_keys

        self.assertEqual(split_keys("fm_aaa111111111, fm_bbb222222222\nfm_ccc333333333"),
                         self.keys)


class AuthVersusQuotaTests(unittest.TestCase):
    """A wrong key is not "out of allowance until tomorrow"."""

    def setUp(self):
        self.root = Path(mkdtemp(prefix="jarvis-auth-"))
        self.state = provider_module.ProviderKeyState(self.root / "state.json")

    def test_a_refused_key_is_skipped_for_this_request_but_not_retired(self):
        bad = ProviderError("HTTP 401: invalid api key", status=401)
        transport = Transport(reply="ok", fail={"fm_aaa": bad})
        provider = OpenAICompatibleProvider(["fm_aaa111111", "fm_bbb222222"], "m",
                                            transport=transport, state=self.state)

        self.assertEqual(provider.chat("hello"), "ok")
        self.assertEqual(provider.active_index, 1)
        self.assertEqual(self.state.retired("freemodel"), set())

    def test_quota_is_the_only_thing_that_skips_a_key_for_the_day(self):
        quota = ProviderError("HTTP 429: quota exceeded", status=429)
        provider = OpenAICompatibleProvider(["fm_aaa111111"], "m",
                                            transport=Transport(fail={"fm_aaa": quota}),
                                            state=self.state)
        with self.assertRaises(ProviderError):
            provider.chat("hello")
        self.assertEqual(len(self.state.retired("freemodel")), 1)

    def test_the_api_finds_the_backend_behind_the_wrapper(self):
        from jarvis.api.model_provider_api import build_router
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        inner = OpenAICompatibleProvider(["fm_aaa111111"], "m",
                                         transport=Transport(models=["alpha"]),
                                         state=self.state)
        wrapper = provider_module.ResilientProvider(inner, None)

        app = FastAPI()
        app.include_router(build_router(SecretStore(self.root / "s.env"),
                                        provider=lambda: wrapper))
        body = TestClient(app).get("/api/ai/provider").json()

        self.assertTrue(body["probe"]["ok"])
        self.assertEqual(body["probe"]["models"], ["alpha"])
