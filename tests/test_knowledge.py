from __future__ import annotations

import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

from jarvis import knowledge_sources as knowledge_sources_module
from jarvis.agent import Agent
from jarvis.composite_memory import CompositeMemory
from jarvis.config import Config
from jarvis.env import EnvInfo
from jarvis.facts import FactStore
from jarvis.knowledge import KnowledgeResolver, KnowledgeResult, KnowledgeTool
from jarvis.knowledge_sources import WikidataCapitalSource
from jarvis.knowledge_templates import load_knowledge_templates
from jarvis.safety import Safety
from jarvis.search import SearchResponse, SearchResult
from jarvis.tools import Tool, ToolRegistry


class _FakeWikidata:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(self, url: str, timeout: float):
        self.calls.append(url)
        parsed = urlparse(url)
        params = parse_qs(parsed.query)
        action = (params.get("action") or [""])[0]
        if action == "wbsearchentities":
            return {
                "search": [
                    {
                        "id": "Q142",
                        "label": "France",
                        "description": "pays d'Europe",
                    }
                ]
            }
        ids = (params.get("ids") or [""])[0]
        if action == "wbgetentities" and ids == "Q142":
            return {
                "entities": {
                    "Q142": {
                        "labels": {"fr": {"value": "France"}},
                        "claims": {
                            "P36": [
                                {
                                    "rank": "normal",
                                    "mainsnak": {
                                        "snaktype": "value",
                                        "datavalue": {
                                            "value": {"id": "Q456"}
                                        },
                                    },
                                },
                                {
                                    "rank": "preferred",
                                    "mainsnak": {
                                        "snaktype": "value",
                                        "datavalue": {
                                            "value": {"id": "Q90"}
                                        },
                                    },
                                },
                            ]
                        },
                    }
                }
            }
        if action == "wbgetentities" and ids == "Q90":
            return {
                "entities": {
                    "Q90": {"labels": {"fr": {"value": "Paris"}}}
                }
            }
        return {}


class _FakeCapital:
    def __init__(self, candidate) -> None:
        self.candidate = candidate
        self.calls = 0

    def lookup(self, subject: str):
        self.calls += 1
        return self.candidate


class _FakeSearch:
    def __init__(self, response: SearchResponse) -> None:
        self.response = response
        self.calls: list[str] = []

    def search(self, query: str, **kwargs):
        self.calls.append(query)
        return self.response


class _NoLLM:
    backend = "fake"

    def __init__(self) -> None:
        self.calls = 0

    def complete(self, *args, **kwargs):
        self.calls += 1
        raise AssertionError("le LLM ne doit pas être appelé")


def _candidate():
    from jarvis.knowledge_sources import FactCandidate

    return FactCandidate(
        predicate="capital",
        subject="France",
        value="Paris",
        answer="France — capitale : Paris.",
        source="Wikidata",
        source_url="https://www.wikidata.org/wiki/Q142",
        confidence=0.99,
        status="verified",
    )


class WikidataCapitalSourceTests(unittest.TestCase):
    def test_preferred_claim_and_label(self) -> None:
        fake = _FakeWikidata()
        source = WikidataCapitalSource(fetcher=fake)
        candidate = source.lookup("France")
        self.assertIsNotNone(candidate)
        assert candidate is not None
        self.assertEqual(candidate.value, "Paris")
        self.assertEqual(candidate.answer, "France — capitale : Paris.")
        self.assertEqual(candidate.source_url, "https://www.wikidata.org/wiki/Q142")
        self.assertEqual(candidate.status, "verified")
        self.assertEqual(len(fake.calls), 3)

    def test_missing_entity_returns_none(self) -> None:
        source = WikidataCapitalSource(fetcher=lambda url, timeout: {})
        self.assertIsNone(source.lookup("France"))

    def test_transport_error_is_exposed(self) -> None:
        def fetcher(url: str, timeout: float):
            raise urllib.error.URLError("certificat invalide")

        source = WikidataCapitalSource(fetcher=fetcher)
        self.assertIsNone(source.lookup("France"))
        self.assertIn("URLError", source.last_error)
        self.assertIn("certificat invalide", source.last_error)


class WikidataFetchTests(unittest.TestCase):
    def test_transient_network_error_is_retried(self) -> None:
        class _Response:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self) -> bytes:
                return json.dumps({"ok": True}).encode("utf-8")

        with (
            mock.patch.object(
                knowledge_sources_module,
                "urlopen",
                side_effect=[
                    urllib.error.URLError("réseau indisponible"),
                    _Response(),
                ],
            ) as opener,
            mock.patch.object(knowledge_sources_module.time, "sleep"),
        ):
            data = knowledge_sources_module._default_fetch_json(
                "https://example.test/api", 1.0
            )
        self.assertEqual(data, {"ok": True})
        self.assertEqual(opener.call_count, 2)

    def test_rate_limit_is_retried(self) -> None:
        class _Response:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self) -> bytes:
                return json.dumps({"ok": True}).encode("utf-8")

        rate_error = urllib.error.HTTPError(
            "https://example.test/api",
            429,
            "Too Many Requests",
            {"Retry-After": "6"},
            None,
        )
        with (
            mock.patch.object(
                knowledge_sources_module,
                "urlopen",
                side_effect=[rate_error, _Response()],
            ) as opener,
            mock.patch.object(knowledge_sources_module.time, "sleep") as sleep,
        ):
            data = knowledge_sources_module._default_fetch_json(
                "https://example.test/api", 1.0
            )
        self.assertEqual(data, {"ok": True})
        self.assertEqual(opener.call_count, 2)
        self.assertTrue(
            any(call.args and call.args[0] == 5.0 for call in sleep.call_args_list)
        )


class KnowledgeResolverTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = Config(facts_file=":memory:")
        self.store = FactStore(":memory:")
        self.addCleanup(self.store.close)

    def test_structured_result_is_cached(self) -> None:
        capital = _FakeCapital(_candidate())
        search = _FakeSearch(SearchResponse(query="x"))
        resolver = KnowledgeResolver(
            self.cfg,
            fact_store=self.store,
            capital_source=capital,
            search_service=search,
        )
        first = resolver.lookup("capital", "France")
        second = resolver.lookup("capital", "France")
        self.assertEqual(first.outcome, "ok")
        self.assertFalse(first.cached)
        self.assertTrue(second.cached)
        self.assertEqual(second.value, "Paris")
        self.assertEqual(capital.calls, 1)
        self.assertEqual(search.calls, [])

    def test_search_fallback_is_sourced(self) -> None:
        capital = _FakeCapital(None)
        search = _FakeSearch(
            SearchResponse(
                query="capitale de France",
                results=(
                    SearchResult(
                        title="Capitale de la France",
                        url="https://example.test/france",
                        snippet="La capitale de la France est Paris.",
                    ),
                ),
            )
        )
        resolver = KnowledgeResolver(
            self.cfg,
            fact_store=self.store,
            capital_source=capital,
            search_service=search,
        )
        result = resolver.lookup("capital", "France")
        self.assertEqual(result.outcome, "ok")
        self.assertEqual(result.value, "Paris")
        self.assertEqual(result.status, "sourced")
        self.assertEqual(result.source_url, "https://example.test/france")
        cached = resolver.lookup("capital", "France")
        self.assertTrue(cached.cached)
        self.assertEqual(search.calls, ["capitale de France"])

    def test_search_fallback_keeps_structured_error(self) -> None:
        capital = _FakeCapital(None)
        capital.last_error = "URLError: certificat invalide"
        search = _FakeSearch(
            SearchResponse(
                query="capitale de France",
                results=(
                    SearchResult(
                        title="Capitale de la France",
                        url="https://example.test/france",
                        snippet="La capitale de la France est Paris.",
                    ),
                ),
            )
        )
        resolver = KnowledgeResolver(
            self.cfg,
            fact_store=self.store,
            capital_source=capital,
            search_service=search,
        )
        result = resolver.lookup("capital", "France")
        self.assertEqual(result.outcome, "ok")
        self.assertEqual(result.status, "sourced")
        self.assertIn("certificat invalide", result.source_error)

    def test_missing_reports_source_errors(self) -> None:
        capital = _FakeCapital(None)
        capital.last_error = "URLError: certificat invalide"
        search = _FakeSearch(
            SearchResponse(query="x", error="DDGS indisponible")
        )
        resolver = KnowledgeResolver(
            self.cfg,
            fact_store=self.store,
            capital_source=capital,
            search_service=search,
        )
        result = resolver.lookup("capital", "France")
        self.assertEqual(result.outcome, "missing")
        self.assertTrue(result.defer_to_llm)
        self.assertIn("certificat invalide", result.source_error)
        self.assertIn("DDGS indisponible", result.source_error)
        self.assertIn("source_error", result.as_dict())

    def test_search_does_not_take_another_country_capital(self) -> None:
        capital = _FakeCapital(None)
        search = _FakeSearch(
            SearchResponse(
                query="capitale de France",
                results=(
                    SearchResult(
                        title="Capitales européennes",
                        url="https://example.test/europe",
                        snippet=(
                            "Berlin est la capitale de l'Allemagne. "
                            "La capitale de la France est Paris."
                        ),
                    ),
                ),
            )
        )
        resolver = KnowledgeResolver(
            self.cfg,
            fact_store=self.store,
            capital_source=capital,
            search_service=search,
        )
        result = resolver.lookup("capital", "France")
        self.assertEqual(result.outcome, "ok")
        self.assertEqual(result.value, "Paris")

    def test_missing_defers_to_llm(self) -> None:
        resolver = KnowledgeResolver(
            self.cfg,
            fact_store=self.store,
            capital_source=_FakeCapital(None),
            search_service=_FakeSearch(SearchResponse(query="x")),
        )
        result = resolver.lookup("capital", "France")
        self.assertEqual(result.outcome, "missing")
        self.assertTrue(result.defer_to_llm)
        self.assertEqual(result.value, "")

    def test_unsupported_predicate_is_an_error(self) -> None:
        resolver = KnowledgeResolver(
            self.cfg,
            fact_store=self.store,
            capital_source=_FakeCapital(None),
            search_service=_FakeSearch(SearchResponse(query="x")),
        )
        result = resolver.lookup("population", "France")
        self.assertEqual(result.outcome, "error")
        self.assertFalse(result.defer_to_llm)


class KnowledgeTemplateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.memory = CompositeMemory(":memory:")
        self.addCleanup(self.memory.close)

    def test_capital_question_becomes_knowledge_procedure(self) -> None:
        match = self.memory.match("Quelle est la capitale de la France ?")
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.rule.source, "knowledge_template")
        self.assertEqual(match.bindings, {"1": "france"})
        self.assertEqual(match.rule.steps[0].tool, "knowledge")
        self.assertEqual(
            match.rule.steps[0].args,
            {
                "action": "lookup",
                "predicate": "capital",
                "subject": "$1",
            },
        )

    def test_capital_surface_variants(self) -> None:
        for text in (
            "capitale actuelle de la France",
            "capitale officielle de la France",
            "chef-lieu de la France",
            "quel est le chef-lieu de la France",
            "quelle ville est la capitale de la France",
            "quel est le nom de la capitale de la France",
            "quelle est la ville capitale de la France",
            "donne-moi la capitale de la France",
            "peux-tu me dire la capitale de la France",
        ):
            with self.subTest(text=text):
                match = self.memory.match(text)
                self.assertIsNotNone(match)
                assert match is not None
                self.assertEqual(
                    match.rule.steps[0].args,
                    {
                        "action": "lookup",
                        "predicate": "capital",
                        "subject": "$1",
                    },
                )
                self.assertEqual(match.bindings, {"1": "france"})

    def test_historical_and_adjectival_questions_are_not_claimed(self) -> None:
        self.assertIsNone(self.memory.match("capitale de la France en 1800"))
        self.assertIsNone(
            self.memory.match("quelle est la capitale française")
        )
        self.assertIsNone(
            self.memory.match("capitale actuelle de la France en 2024")
        )
        self.assertIsNone(
            self.memory.match("chef-lieu de la France ou de la Belgique")
        )

    def test_template_does_not_need_spacy(self) -> None:
        # Le matching du gabarit se fait avant l'extracteur spaCy.
        self.assertIsNotNone(self.memory.match("capitale du Portugal"))

    def test_multiple_capitals_are_grouped(self) -> None:
        match = self.memory.match(
            "capitale de la France, de la Belgique et de l'Italie"
        )
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(
            match.rule.steps[0].args,
            {
                "action": "lookup_many",
                "predicate": "capital",
                "subjects": ["$1", "$2", "$3"],
            },
        )
        self.assertEqual(
            match.bindings,
            {"1": "france", "2": "belgique", "3": "italie"},
        )

    def test_alternative_capitals_are_left_to_llm(self) -> None:
        self.assertIsNone(
            self.memory.match("capitale de la France ou de la Belgique")
        )

    def test_weather_question_becomes_weather_procedure(self) -> None:
        match = self.memory.match("météo à Paris")
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.rule.steps[0].tool, "weather")
        self.assertEqual(
            match.rule.steps[0].args,
            {"action": "current", "location": "$1"},
        )
        self.assertEqual(match.bindings, {"1": "paris"})

        forecast = self.memory.match("prévisions à Marseille")
        self.assertIsNotNone(forecast)
        assert forecast is not None
        self.assertEqual(forecast.rule.steps[0].tool, "weather")
        self.assertEqual(forecast.rule.steps[0].args["action"], "forecast")

    def test_weather_surface_variants(self) -> None:
        for text in (
            "météo du jour à Paris",
            "conditions météo à Paris",
            "il fait quel temps à Paris",
            "temps à Paris",
            "températures à Paris",
            "il fait combien à Paris",
        ):
            with self.subTest(text=text):
                match = self.memory.match(text)
                self.assertIsNotNone(match)
                assert match is not None
                self.assertEqual(match.rule.steps[0].tool, "weather")
                self.assertEqual(
                    match.rule.steps[0].args,
                    {"action": "current", "location": "$1"},
                )
                self.assertEqual(match.bindings, {"1": "paris"})

        forecast = self.memory.match("prévisions météo pour Marseille")
        self.assertIsNotNone(forecast)
        assert forecast is not None
        self.assertEqual(forecast.rule.steps[0].args["action"], "forecast")
        self.assertEqual(forecast.bindings, {"1": "marseille"})

    def test_weather_relative_date_is_a_typed_slot(self) -> None:
        for text, action in (
            ("météo à Paris demain", "current"),
            ("météo demain à Paris", "current"),
            ("météo à Paris pour demain", "current"),
            ("prévisions à Marseille demain", "forecast"),
            ("prévisions demain à Marseille", "forecast"),
            ("prévisions pour demain à Marseille", "forecast"),
        ):
            with self.subTest(text=text):
                match = self.memory.match(text)
                self.assertIsNotNone(match)
                assert match is not None
                step = match.rule.steps[0]
                self.assertEqual(step.tool, "weather")
                self.assertEqual(
                    step.args,
                    {
                        "action": action,
                        "location": "$1",
                        "date": "$2",
                    },
                )
                self.assertEqual(
                    match.bindings,
                    {"1": "paris" if "Paris" in text else "marseille",
                     "2": "demain"},
                )

    def test_relative_weather_question_is_left_to_llm(self) -> None:
        self.assertIsNone(
            self.memory.match("quel temps fera-t-il à Paris demain")
        )
        self.assertIsNone(self.memory.match("météo à Paris et Lyon"))
        self.assertIsNone(self.memory.match("météo à Paris ce soir"))


class KnowledgeTemplateAliasTests(unittest.TestCase):
    def _load(self, payload: dict) -> tuple:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "templates.json"
            path.write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
            return load_knowledge_templates(path)

    def test_aliases_and_negatives_are_loaded(self) -> None:
        templates = self._load(
            {
                "aliases": {"thing": ["truc", "machin"]},
                "templates": [
                    {
                        "id": "test.thing",
                        "predicate": "thing",
                        "patterns": [
                            "^(?:le )?{thing} (?P<subject>.+)$"
                        ],
                        "negatives": [r"\binterdit\b"],
                    }
                ],
            }
        )
        self.assertEqual(len(templates), 1)
        template = templates[0]
        for text in ("truc France", "machin France"):
            with self.subTest(text=text):
                match = template.match(text)
                self.assertIsNotNone(match)
                assert match is not None
                self.assertEqual(match.subject, "france")
        self.assertIsNone(template.match("truc interdit France"))

    def test_unknown_alias_disables_template(self) -> None:
        templates = self._load(
            {
                "templates": [
                    {
                        "id": "test.unknown",
                        "predicate": "thing",
                        "patterns": ["{missing} (?P<subject>.+)"],
                    }
                ]
            }
        )
        self.assertEqual(templates, ())


class KnowledgeTemplateMergeTests(unittest.TestCase):
    def _load(self, payload: dict) -> tuple:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "templates.json"
            path.write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
            return load_knowledge_templates(path)

    def test_compatible_examples_are_merged(self) -> None:
        templates = self._load(
            {
                "templates": [
                    {
                        "id": "test.first",
                        "predicate": "thing",
                        "patterns": ["^alpha (?P<subject>.+)$"],
                        "negatives": [r"\binterdit\b"],
                    },
                    {
                        "id": "test.second",
                        "predicate": "thing",
                        "patterns": ["^beta (?P<subject>.+)$"],
                    },
                ]
            }
        )
        self.assertEqual(len(templates), 1)
        template = templates[0]
        self.assertEqual(template.id, "test.first")
        self.assertEqual(
            template.merged_from, ("test.first", "test.second")
        )
        for text in ("alpha France", "beta France"):
            with self.subTest(text=text):
                match = template.match(text)
                self.assertIsNotNone(match)
                assert match is not None
                self.assertEqual(match.subject, "france")
        # Le négatif du premier exemple protège tout le gabarit fusionné.
        self.assertIsNone(template.match("alpha interdit France"))
        self.assertIsNone(template.match("beta interdit France"))

    def test_different_arguments_are_not_merged(self) -> None:
        templates = self._load(
            {
                "templates": [
                    {
                        "id": "test.one",
                        "predicate": "thing",
                        "patterns": ["^one (?P<subject>.+)$"],
                        "args": {"action": "one"},
                    },
                    {
                        "id": "test.two",
                        "predicate": "thing",
                        "patterns": ["^two (?P<subject>.+)$"],
                        "args": {"action": "two"},
                    },
                ]
            }
        )
        self.assertEqual(len(templates), 2)
        self.assertEqual(
            {template.id for template in templates},
            {"test.one", "test.two"},
        )

    def test_duplicate_patterns_are_deduplicated(self) -> None:
        templates = self._load(
            {
                "templates": [
                    {
                        "id": "test.duplicate.one",
                        "predicate": "thing",
                        "patterns": ["^same (?P<subject>.+)$"],
                    },
                    {
                        "id": "test.duplicate.two",
                        "predicate": "thing",
                        "patterns": ["^same (?P<subject>.+)$"],
                    },
                ]
            }
        )
        self.assertEqual(len(templates), 1)
        self.assertEqual(len(templates[0].patterns), 1)
        self.assertEqual(
            templates[0].merged_from,
            ("test.duplicate.one", "test.duplicate.two"),
        )

    def test_seed_surface_examples_are_merged(self) -> None:
        templates = load_knowledge_templates()
        by_id = {template.id: template for template in templates}
        self.assertIn(
            "fr.capital.surface.v2",
            by_id["fr.capital.pays.v1"].merged_from,
        )
        self.assertIn(
            "fr.weather.current.surface.v2",
            by_id["fr.weather.current.v1"].merged_from,
        )
        self.assertIn(
            "fr.news.subject.surface.v2",
            by_id["fr.news.subject.v1"].merged_from,
        )


class KnowledgeAgentTests(unittest.TestCase):
    def _agent(self, resolver) -> tuple[Agent, _NoLLM]:
        cfg = Config(
            memory_file=":memory:",
            facts_file=":memory:",
            response_verification=False,
                    )
        memory = CompositeMemory(":memory:")
        self.addCleanup(memory.close)
        tool = KnowledgeTool(cfg, resolver=resolver)
        registry = ToolRegistry()
        registry.register(
            Tool(
                name=tool.name,
                description=tool.description,
                parameters=tool.parameters,
                risk=tool.risk,
                execute=tool.execute,
            )
        )
        client = _NoLLM()
        agent = Agent(
            cfg,
            client,
            registry,
            Safety(cfg),
            EnvInfo.desktop(),
            composite=memory,
        )
        return agent, client

    def test_memory_path_answers_without_llm(self) -> None:
        class Resolver:
            def lookup(self, predicate, subject):
                return KnowledgeResult(
                    outcome="ok",
                    predicate=predicate,
                    subject="France",
                    value="Paris",
                    answer="France — capitale : Paris.",
                    source="test",
                    status="verified",
                )

            def lookup_many(self, predicate, subjects):
                return KnowledgeResult(
                    outcome="ok",
                    predicate=predicate,
                    subject="",
                    answer="",
                )

        agent, client = self._agent(Resolver())
        answer = agent.run_turn("capitale de la France")
        self.assertEqual(answer, "France — capitale : Paris.")
        self.assertEqual(client.calls, 0)
        self.assertEqual(agent.last_meta["kind"], "memory")

    def test_capital_synonym_uses_memory_without_llm(self) -> None:
        class Resolver:
            def lookup(self, predicate, subject):
                return KnowledgeResult(
                    outcome="ok",
                    predicate=predicate,
                    subject="France",
                    value="Paris",
                    answer="France — capitale : Paris.",
                    source="test",
                    status="verified",
                )

            def lookup_many(self, predicate, subjects):
                return KnowledgeResult(
                    outcome="ok",
                    predicate=predicate,
                    subject="",
                    answer="",
                )

        agent, client = self._agent(Resolver())
        answer = agent.run_turn("chef-lieu de la France")
        self.assertEqual(answer, "France — capitale : Paris.")
        self.assertEqual(client.calls, 0)
        self.assertEqual(agent.last_meta["kind"], "memory")

    def test_multiple_capitals_use_lookup_many_without_llm(self) -> None:
        class Resolver:
            def __init__(self) -> None:
                self.subjects = []

            def lookup(self, predicate, subject):
                return KnowledgeResult(
                    outcome="ok",
                    predicate=predicate,
                    subject=subject,
                    answer="",
                )

            def lookup_many(self, predicate, subjects):
                self.subjects = list(subjects)
                return KnowledgeResult(
                    outcome="ok",
                    predicate=predicate,
                    subject=", ".join(subjects),
                    answer="\n".join(
                        f"{subject.title()} — capitale : test."
                        for subject in subjects
                    ),
                )

        resolver = Resolver()
        agent, client = self._agent(resolver)
        answer = agent.run_turn(
            "capitale de la France, de la Belgique et de l'Italie"
        )
        self.assertIn("France — capitale", answer)
        self.assertIn("Belgique — capitale", answer)
        self.assertEqual(resolver.subjects, ["france", "belgique", "italie"])
        self.assertEqual(client.calls, 0)
        self.assertEqual(agent.last_meta["kind"], "memory")

    def test_missing_fact_returns_none_for_llm_fallback(self) -> None:
        class Resolver:
            def lookup(self, predicate, subject):
                return KnowledgeResult(
                    outcome="missing",
                    predicate=predicate,
                    subject=subject,
                    defer_to_llm=True,
                )

            def lookup_many(self, predicate, subjects):
                return KnowledgeResult(
                    outcome="missing",
                    predicate=predicate,
                    subject="",
                    defer_to_llm=True,
                )

        agent, client = self._agent(Resolver())
        match = agent.composite_match("capitale de la France")
        assert match is not None
        self.assertIsNone(
            agent._run_memory_decision(match, lambda *args: None)
        )
        self.assertEqual(client.calls, 0)
        self.assertFalse(
            any(
                message.get("role") == "assistant"
                for message in agent.messages
            )
        )


if __name__ == "__main__":
    unittest.main()
