"""The search that answered a question about materials with football results.

His sentence: "ماده تنتج الكهرباء وخفيفه وهل ممكن دمجها مع مواد تانيه". It went to the
engine whole, with its question words in it, and three match reports came back. These
tests pin the three fixes: the query is built in code, results that share no term
with the question are dropped, and a dead summariser still gives him a labelled list
of the results that are actually about what he asked.
"""
from __future__ import annotations

import unittest
from unittest.mock import patch

from jarvis.intelligence import search_query
from jarvis.intelligence.ollama_provider import OllamaUnavailable
from jarvis.intelligence.web_research import (
    WebResearchError,
    WebSearchService,
    search_url_for,
)

HIS_SENTENCE = "ماده تنتج الكهرباء وخفيفه وهل ممكن دمجها مع مواد تانيه"

FOOTBALL = [
    {
        "title": "وولفرهامبتون 2 - 1 ليفربول (٠٣/٠٣): مجريات المباراة، الإحصائيات",
        "url": "https://www.365scores.com/ar/football/match/premier-league-7/liverpool-wolves-15-108-7",
        "snippet": "ملخص المباراة وأهداف وولفرهامبتون ضد ليفربول في البطولة",
    },
    {
        "title": "وولفرهامبتون 2-1 ليفربول - البطولة",
        "url": "https://www.elbotola.com/analytics/match/6ypq3nhv5wndmd7",
        "snippet": "نتيجة المباراة وتشكيل الفريقين",
    },
]
MATERIALS = [
    {
        "title": "مواد تنتج الكهرباء: المواد البيزوكهربائية",
        "url": "https://example.com/ar/piezoelectric",
        "snippet": "مادة خفيفة تنتج الكهرباء لما تتحط تحت ضغط، وممكن دمجها مع مواد تانية",
    },
    {
        "title": "lightweight materials that generate electricity",
        "url": "https://example.org/en/energy-materials",
        "snippet": "A lightweight material that generates electricity can be combined with others.",
    },
]


class QueryBuildingTests(unittest.TestCase):
    def test_his_sentence_becomes_terms_and_not_a_sentence(self):
        plan = search_query.build(HIS_SENTENCE)

        self.assertIn("الكهرباء", plan.terms)
        self.assertIn("خفيفه", plan.terms)
        self.assertIn("ماده", plan.terms)
        for filler in ("هل", "ممكن", "مع", "وهل"):
            self.assertNotIn(filler, plan.terms)
        self.assertLessEqual(len(plan.terms), search_query.MAX_TERMS)

    def test_two_queries_go_out_his_words_and_an_english_rendering(self):
        plan = search_query.build(HIS_SENTENCE)

        self.assertEqual(len(plan.queries), 2)
        self.assertEqual(plan.queries[0][0], "his words")
        self.assertEqual(plan.queries[1][0], "english")
        self.assertIn("electricity", plan.queries[1][1])
        self.assertIn("material", plan.queries[1][1])

    def test_the_terms_are_capped(self):
        plan = search_query.build("كلمة " * 40)

        self.assertLessEqual(len(plan.terms), search_query.MAX_TERMS)

    def test_a_translator_can_replace_the_term_map(self):
        plan = search_query.build("ماده خفيفه", translator=lambda terms: "custom english query")

        self.assertIn(("english", "custom english query"), plan.queries)

    def test_a_broken_translator_falls_back_to_the_map(self):
        def explode(terms):
            raise RuntimeError("translator down")

        plan = search_query.build(HIS_SENTENCE, translator=explode)

        self.assertIn("electricity", plan.queries[1][1])

    def test_the_line_names_the_queries_that_ran(self):
        line = search_query.build(HIS_SENTENCE).line()

        self.assertIn("بحثت بـ", line)
        self.assertIn("electricity", line)


class EncodingTests(unittest.TestCase):
    def test_the_arabic_query_is_encoded_and_carries_the_egypt_market(self):
        url = search_url_for("ماده تنتج الكهرباء")

        self.assertIn("q=%D9%85%D8%A7%D8%AF%D9%87", url)  # "ماده" percent-encoded
        self.assertIn("mkt=ar-EG", url)
        self.assertIn("setlang=ar", url)

    def test_an_english_query_carries_the_english_market(self):
        url = search_url_for("lightweight material")

        self.assertIn("q=lightweight+material", url)
        self.assertIn("mkt=en-US", url)

    def test_the_service_records_the_url_it_actually_sent(self):
        service = WebSearchService()
        with patch("jarvis.intelligence.web_research._open_public_url", side_effect=WebResearchError("offline")):
            with self.assertRaises(WebResearchError):
                service.search("ماده تنتج الكهرباء")

        self.assertIn("%D9%85", service.last_search_url)
        self.assertIn("mkt=ar-EG", service.last_search_url)


DOLLAR_QUESTION = "سعر الدولار النهارده"

# What the engine actually returned for that question: the dictionary and the company
# matched the English rendering of "سعر", and outranked the Arabic pages that answered
# it. This is the batch the fix is measured against.
DOLLAR_BATCH = [
    {
        "title": "PRICE Definition & Meaning - Merriam-Webster",
        "url": "https://www.merriam-webster.com/dictionary/price",
        "snippet": "the amount of money given or set as consideration for the sale of a thing",
    },
    {
        "title": "Price - Wikipedia",
        "url": "https://en.wikipedia.org/wiki/Price",
        "snippet": "A price is the quantity of payment or compensation given by one party to another",
    },
    {
        "title": "Home - Price Industries",
        "url": "https://priceindustries.com/",
        "snippet": "Price Industries is a manufacturer of air distribution products",
    },
    {
        "title": "سعر الدولار النهاردة في البنوك المصرية",
        "url": "https://example.com/eg/usd-banks",
        "snippet": "سعر الدولار مقابل الجنيه في البنك الأهلي وبنك مصر",
    },
    {
        "title": "سعر الدولار في السوق السوداء اليوم",
        "url": "https://example.com/eg/usd-black",
        "snippet": "الدولار استقر عند نفس السعر النهاردة",
    },
    {
        "title": "الدولار بكام؟ تحديث أسعار العملات",
        "url": "https://example.com/eg/currencies",
        "snippet": "سعر الدولار واليورو والريال مقابل الجنيه",
    },
]


class ArabicWeightingTests(unittest.TestCase):
    """A hit on his own word beats a hit on the English rendering of it."""

    def test_a_hit_on_his_own_word_outranks_a_hit_on_the_english_rendering(self):
        plan = search_query.build(DOLLAR_QUESTION)

        kept = search_query.rank(DOLLAR_BATCH, plan.terms, english_terms=plan.english_terms)

        self.assertIn("البنوك المصرية", kept[0]["title"])
        self.assertGreater(kept[0]["relevance"], 0)

    def test_a_page_that_matches_only_a_generic_english_word_is_dropped(self):
        plan = search_query.build(DOLLAR_QUESTION)

        kept = search_query.rank(DOLLAR_BATCH, plan.terms, english_terms=plan.english_terms)

        urls = [result["url"] for result in kept]
        self.assertNotIn("https://www.merriam-webster.com/dictionary/price", urls)
        self.assertNotIn("https://en.wikipedia.org/wiki/Price", urls)
        self.assertNotIn("https://priceindustries.com/", urls)

    def test_the_dictionary_and_the_company_never_come_before_the_arabic_pages(self):
        plan = search_query.build(DOLLAR_QUESTION)

        kept = search_query.rank(DOLLAR_BATCH, plan.terms, english_terms=plan.english_terms)

        titles = [str(result["title"]) for result in kept]
        first_english = next((index for index, title in enumerate(titles) if "PRICE" in title.upper()), None)
        self.assertIsNone(first_english, "an English-only match survived the filter")

    def test_his_own_words_are_enough_and_the_english_query_is_not_sent(self):
        sent: list[str] = []
        service = WebSearchService()

        def search(query, limit=8):
            sent.append(query)
            return list(DOLLAR_BATCH)

        service.search = search
        service.videos_enabled = False

        plan, results = service.search_plan(DOLLAR_QUESTION)

        self.assertEqual(len(sent), 1, "the english rendering was sent anyway")
        self.assertIn("الدولار", sent[0])
        self.assertEqual(len(plan.queries), 1)
        self.assertTrue(any("not sent" in note for note in plan.notes))
        self.assertIn("البنوك المصرية", str(results[0]["title"]))
        # The reply's line names what actually ran: one query, not two.
        self.assertNotIn("price", plan.line())
        self.assertEqual(plan.line().count("|"), 0)

    def test_the_english_query_still_runs_when_his_words_find_too_little(self):
        sent: list[str] = []
        service = WebSearchService()

        def search(query, limit=8):
            sent.append(query)
            return DOLLAR_BATCH[3:4] if len(sent) == 1 else DOLLAR_BATCH[3:]

        service.search = search
        service.videos_enabled = False

        plan, results = service.search_plan(DOLLAR_QUESTION)

        self.assertEqual(len(sent), 2)
        self.assertEqual(len(plan.queries), 2)
        self.assertTrue(results)

    def test_the_english_query_still_runs_when_his_own_query_fails(self):
        sent: list[str] = []
        service = WebSearchService()

        def search(query, limit=8):
            sent.append(query)
            if len(sent) == 1:
                raise WebResearchError("offline")
            return DOLLAR_BATCH[3:]

        service.search = search
        service.videos_enabled = False

        plan, results = service.search_plan(DOLLAR_QUESTION)

        self.assertEqual(len(sent), 2)
        self.assertTrue(results)

    def test_a_dictionary_page_is_not_an_answer_to_a_price_question(self):
        plan = search_query.build(DOLLAR_QUESTION)
        dictionary = {
            "title": "سعر - ترجمة و معنى في قاموس المعاني",
            "url": "https://www.almaany.com/ar/dict/ar-ar/سعر/",
            "snippet": "معنى كلمة سعر في القاموس",
        }

        kept = search_query.drop_definition_sites(
            search_query.rank(DOLLAR_BATCH + [dictionary], plan.terms, english_terms=plan.english_terms),
            plan.original,
        )

        self.assertTrue(kept)
        self.assertTrue(all("almaany" not in str(result["url"]) for result in kept))
        self.assertTrue(all("merriam-webster" not in str(result["url"]) for result in kept))

    def test_a_dictionary_page_is_kept_when_he_asks_about_the_word_itself(self):
        plan = search_query.build("معنى كلمة price")
        dictionary = {
            "title": "price - معنى وترجمة",
            "url": "https://www.almaany.com/ar/dict/ar-en/price/",
            "snippet": "معنى كلمة price",
        }

        kept = search_query.drop_definition_sites(
            search_query.rank([dictionary], plan.terms, english_terms=plan.english_terms),
            plan.original,
        )

        self.assertEqual(len(kept), 1)

    def test_rank_without_english_terms_counts_every_term_once_as_before(self):
        plan = search_query.build(DOLLAR_QUESTION)

        kept = search_query.rank(DOLLAR_BATCH, plan.all_terms)

        self.assertEqual(kept[0]["relevance"], 3)


class RelevanceTests(unittest.TestCase):
    def test_the_football_reports_do_not_survive_a_question_about_materials(self):
        plan = search_query.build(HIS_SENTENCE)

        kept = search_query.rank(FOOTBALL + MATERIALS, plan.all_terms)

        titles = [result["title"] for result in kept]
        self.assertNotIn(FOOTBALL[0]["title"], titles)
        self.assertNotIn(FOOTBALL[1]["title"], titles)
        self.assertTrue(any("بيزوكهربائية" in title for title in titles))

    def test_an_english_page_about_the_same_terms_is_kept(self):
        plan = search_query.build(HIS_SENTENCE)

        kept = search_query.rank(MATERIALS, plan.all_terms)

        urls = [result["url"] for result in kept]
        self.assertIn("https://example.org/en/energy-materials", urls)

    def test_everything_unrelated_is_dropped_entirely(self):
        plan = search_query.build(HIS_SENTENCE)

        self.assertEqual(search_query.rank(FOOTBALL, plan.all_terms), [])

    def test_results_are_ordered_by_how_many_terms_they_match(self):
        plan = search_query.build(HIS_SENTENCE)

        kept = search_query.rank(MATERIALS, plan.all_terms)

        self.assertGreaterEqual(kept[0]["relevance"], kept[-1]["relevance"])


class ResearchTests(unittest.TestCase):
    def service(self, *batches):
        """A search that returns the batches in order, one per query."""
        pending = list(batches)
        service = WebSearchService()

        def search(query, limit=8):
            return list(pending.pop(0)) if pending else []

        service.search = search
        # The second source (videos) is off here: these tests stub the web search and
        # nothing else, and a live video source would put a real answer into a test
        # that is asserting there is none. Its own tests are in test_search_videos.py.
        service.videos_enabled = False
        return service

    def test_the_football_results_never_reach_the_answer(self):
        # The first query comes back with football, the second with the real thing:
        # only the material pages may be read, cited or quoted.
        service = self.service(FOOTBALL, MATERIALS)
        service.read_page = lambda url: {"title": "مواد", "url": url, "domain": "example.com", "text": "نص"}
        provider = type("P", (), {"chat": lambda self, prompt, max_tokens=220: "إجابة عن المواد [1]."})()

        result = service.research(HIS_SENTENCE, provider)

        self.assertIn("المواد", result["answer"])
        self.assertTrue(all("365scores" not in source["url"] for source in result["sources"]))

    def test_a_search_with_nothing_relevant_says_so_and_offers_another_try(self):
        service = self.service(FOOTBALL, FOOTBALL)

        with self.assertRaises(WebResearchError) as caught:
            service.research(HIS_SENTENCE, provider=None)

        self.assertIn("nothing relevant", str(caught.exception))

    def test_a_dead_summariser_still_returns_the_relevant_results_labelled(self):
        service = self.service(MATERIALS, [])

        class Dead:
            def chat(self, prompt, max_tokens=220):
                raise OllamaUnavailable("groq returned an empty answer")

        service.read_page = lambda url: {
            "title": "مواد تنتج الكهرباء", "url": url, "domain": "example.com", "text": "نص الصفحة",
        }

        result = service.research(HIS_SENTENCE, Dead())

        self.assertTrue(result["degraded"])
        self.assertEqual(result["answer"], "")
        self.assertIn("empty answer", result["summary_error"])
        self.assertTrue(result["results"])
        self.assertTrue(all("365scores" not in str(item["url"]) for item in result["results"]))
        self.assertTrue(result["query_line"])

    def test_the_plan_is_reported_back_with_the_result(self):
        service = self.service(MATERIALS, [])
        service.read_page = lambda url: {"title": "t", "url": url, "domain": "d", "text": "x"}
        provider = type("P", (), {"chat": lambda self, prompt, max_tokens=220: "إجابة [1]."})()

        result = service.research(HIS_SENTENCE, provider)

        self.assertEqual(len(result["queries"]), 2)
        self.assertIn("electricity", result["queries"][1])


if __name__ == "__main__":
    unittest.main()
