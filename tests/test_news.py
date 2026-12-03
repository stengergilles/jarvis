from __future__ import annotations

import os
import unittest

from jarvis.config import Config
from jarvis.env import EnvInfo
from jarvis.news import NewsAnswer, NewsItem, NewsService, detect_news_request
from jarvis.tools import build_registry
from jarvis.tools.news import NewsTool


class _FakeService:
    enabled = True

    def __init__(self) -> None:
        self.calls: list[str] = []

    def search(self, subject: str = "") -> NewsAnswer:
        self.calls.append(subject)
        return NewsAnswer(
            answer="Actualités de test",
            items=(
                NewsItem(
                    title="Titre",
                    source="Source",
                    url="https://example.test/article",
                    published_at="09/11/2026",
                ),
            ),
            source="Source",
        )


class NewsDetectionTests(unittest.TestCase):
    def test_general_news(self) -> None:
        request = detect_news_request("lis les actualités")
        self.assertIsNotNone(request)
        assert request is not None
        self.assertEqual(request.key, "news/general")

    def test_subject_news(self) -> None:
        request = detect_news_request("les dernières news sur l'élection")
        self.assertIsNotNone(request)
        assert request is not None
        self.assertIn("election", request.subject)

    def test_bare_news_forms(self) -> None:
        for text in (
            "actualité",
            "actualités",
            "les actualités",
            "les infos",
            "les actus",
            "tu as des news",
        ):
            with self.subTest(text=text):
                request = detect_news_request(text)
                self.assertIsNotNone(request)
                assert request is not None
                self.assertEqual(request.key, "news/general")


class _FakeDDGS:
    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows

    def news(self, query: str, **kwargs):
        return list(self.rows)


class NewsServiceTests(unittest.TestCase):
    def test_results_are_grouped_deduplicated_and_limited(self) -> None:
        rows = [
            {
                "title": "La France adopte un budget",
                "url": "https://example.test/a",
                "body": "Résumé A",
                "source": "Source A",
                "date": "Thu, 19 Nov 2026 08:00:00 GMT",
            },
            {
                "title": "La France adopte un budget (doublon)",
                "url": "https://example.test/a#x",
                "body": "Résumé A bis",
                "source": "Source A",
                "date": "Thu, 19 Nov 2026 08:00:00 GMT",
            },
            {
                "title": "La France présente son budget",
                "url": "https://example.test/b",
                "body": "Résumé B",
                "source": "Source B",
                "date": "Thu, 19 Nov 2026 09:00:00 GMT",
            },
        ]
        service = NewsService(
            Config(news_limit=5, news_max_per_source=1),
            ddgs_factory=lambda: _FakeDDGS(rows),
        )
        answer = service.search("France")
        self.assertIsNotNone(answer)
        assert answer is not None
        self.assertEqual(len(answer.items), 2)
        self.assertIn("Actualités", answer.answer)
        self.assertIn("France", answer.answer)
        self.assertEqual(
            {item.url for item in answer.items},
            {"https://example.test/a", "https://example.test/b"},
        )
        self.assertEqual(answer.backend, "ddgs")
        self.assertTrue(answer.is_live)
        self.assertTrue(answer.fetched_at)

    def test_rss_fallback_is_used_when_ddgs_results_are_stale(self) -> None:
        rss = b"""<?xml version="1.0"?>
        <rss><channel><item>
          <title>La France en direct</title>
          <link>https://example.test/rss-fresh</link>
          <description>Un titre de test.</description>
          <pubDate>Thu, 19 Nov 2026 08:00:00 GMT</pubDate>
        </item></channel></rss>"""
        service = NewsService(
            Config(
                news_rss_feeds=("https://example.test/feed.rss",),
                news_max_age_hours=72,
            ),
            ddgs_factory=lambda: _FakeDDGS([
                {
                    "title": "La France en retard",
                    "url": "https://example.test/old",
                    "body": "Vieux résultat.",
                    "source": "Source A",
                    "date": "Thu, 01 Jan 2026 08:00:00 GMT",
                }
            ]),
            fetcher=lambda url, timeout: (rss, "application/rss+xml", url),
        )
        answer = service.search("France")
        self.assertIsNotNone(answer)
        assert answer is not None
        self.assertEqual(answer.items[0].url, "https://example.test/rss-fresh")
        self.assertEqual(answer.backend, "rss")

    def test_rss_fallback_is_used_when_ddgs_is_empty(self) -> None:
        rss = b"""<?xml version="1.0"?>
        <rss><channel><item>
          <title>La France en direct</title>
          <link>https://example.test/rss</link>
          <description>Un titre de test.</description>
          <pubDate>Thu, 19 Nov 2026 08:00:00 GMT</pubDate>
        </item></channel></rss>"""
        service = NewsService(
            Config(news_rss_feeds=("https://example.test/feed.rss",)),
            ddgs_factory=lambda: _FakeDDGS([]),
            fetcher=lambda url, timeout: (rss, "application/rss+xml", url),
        )
        answer = service.search("France")
        self.assertIsNotNone(answer)
        assert answer is not None
        self.assertEqual(answer.items[0].url, "https://example.test/rss")
        self.assertIn("France", answer.answer)
        self.assertEqual(answer.backend, "rss")
        self.assertTrue(answer.is_live)


class NewsToolTests(unittest.TestCase):
    def test_cache_avoids_second_call(self) -> None:
        service = _FakeService()
        tool = NewsTool(Config(news_ttl_hours=1), service=service)
        first = tool.execute({"subject": "France"})
        second = tool.execute({"subject": "France"})
        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertEqual(service.calls, ["France"])

    def test_cache_can_be_disabled(self) -> None:
        service = _FakeService()
        tool = NewsTool(Config(news_ttl_hours=0), service=service)
        tool.execute({"subject": "France"})
        tool.execute({"subject": "France"})
        self.assertEqual(service.calls, ["France", "France"])

    def test_news_is_read_only(self) -> None:
        tool = NewsTool(Config(), service=_FakeService())
        risk, _reason = tool.risk({"subject": "France"})
        self.assertEqual(risk, "safe")

    def test_no_result_is_an_explicit_error(self) -> None:
        class EmptyService:
            enabled = True

            def search(self, subject: str = ""):
                return None

        tool = NewsTool(Config(news_ttl_hours=0), service=EmptyService())
        result = tool.execute({"subject": "France"})
        self.assertEqual(result["outcome"], "error")
        self.assertIn("Aucune", result["error"])

    def test_news_is_registered_as_a_normal_tool(self) -> None:
        registry = build_registry(Config(), EnvInfo.desktop())
        self.assertIn("news", registry.names())
        schema = registry.get("news").schema()
        self.assertEqual(schema["function"]["name"], "news")


if __name__ == "__main__":
    unittest.main()


class NewsAgentTests(unittest.TestCase):
    def _agent(self, service):
        from jarvis.agent import Agent
        from jarvis.composite_memory import CompositeMemory
        from jarvis.safety import Safety
        from jarvis.tools import Tool, ToolRegistry

        class NoLLM:
            backend = "fake"

            def __init__(self) -> None:
                self.calls = 0

            def complete(self, *args, **kwargs):
                self.calls += 1
                raise AssertionError("le LLM ne doit pas être appelé")

        cfg = Config(
            memory_file=":memory:",
            facts_file=":memory:",
            response_verification=False,
                        news_ttl_hours=0,
        )
        memory = CompositeMemory(":memory:")
        self.addCleanup(memory.close)
        tool = NewsTool(cfg, service=service)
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
        client = NoLLM()
        agent = Agent(
            cfg,
            client,
            registry,
            Safety(cfg),
            EnvInfo.desktop(),
            composite=memory,
        )
        return agent, client

    def test_general_news_uses_memory_without_llm(self) -> None:
        service = _FakeService()
        agent, client = self._agent(service)
        answer = agent.run_turn("lis les actualités")
        self.assertEqual(answer, "Actualités de test")
        self.assertEqual(client.calls, 0)
        self.assertEqual(agent.last_meta["kind"], "memory")
        self.assertEqual(service.calls, [""])

    def test_subject_news_uses_memory_without_llm(self) -> None:
        service = _FakeService()
        agent, client = self._agent(service)
        answer = agent.run_turn("actualités sur la France")
        self.assertEqual(answer, "Actualités de test")
        self.assertEqual(client.calls, 0)
        self.assertEqual(service.calls, ["france"])

    def test_bare_news_uses_memory_without_llm(self) -> None:
        service = _FakeService()
        agent, client = self._agent(service)
        answer = agent.run_turn("les actus")
        self.assertEqual(answer, "Actualités de test")
        self.assertEqual(client.calls, 0)
        self.assertEqual(service.calls, [""])

    def test_source_failure_is_explicit_without_llm(self) -> None:
        class EmptyService:
            enabled = True

            def search(self, subject: str = ""):
                return None

        agent, client = self._agent(EmptyService())
        answer = agent.run_turn("lis les actualités")
        self.assertTrue(answer.startswith("Je ne sais pas"))
        self.assertIn("actualités", answer)
        self.assertEqual(client.calls, 0)
        self.assertEqual(agent.last_meta["stage"], "memory_source_error")


class NewsTemplateTests(unittest.TestCase):
    def setUp(self) -> None:
        from jarvis.composite_memory import CompositeMemory

        self.memory = CompositeMemory(":memory:")
        self.addCleanup(self.memory.close)

    def test_general_news_template_has_no_subject(self) -> None:
        match = self.memory.match("lis les actualités")
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.rule.steps[0].tool, "news")
        self.assertEqual(match.rule.steps[0].args, {})
        self.assertEqual(match.bindings, {})

    def test_subject_news_template_binds_subject(self) -> None:
        match = self.memory.match("actualités sur la France")
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.rule.steps[0].tool, "news")
        self.assertEqual(match.rule.steps[0].args, {"subject": "$1"})
        self.assertEqual(match.bindings, {"1": "france"})

    def test_subject_news_surface_variants(self) -> None:
        for text in (
            "parle-moi des actualités sur la France",
            "informe-moi des infos sur la France",
            "quelles sont les actus sur la France",
            "je veux les infos sur la France",
        ):
            with self.subTest(text=text):
                match = self.memory.match(text)
                self.assertIsNotNone(match)
                assert match is not None
                self.assertEqual(match.rule.steps[0].tool, "news")
                self.assertEqual(
                    match.rule.steps[0].args, {"subject": "$1"}
                )
                self.assertEqual(match.bindings, {"1": "france"})

    def test_device_status_is_not_news(self) -> None:
        self.assertIsNone(self.memory.match("où en est la batterie ?"))


@unittest.skipUnless(
    os.environ.get("JARVIS_LIVE_TESTS") == "1",
    "test live actualités désactivé (JARVIS_LIVE_TESTS=1 pour l'activer)",
)
class NewsLiveTests(unittest.TestCase):
    def test_live_news(self) -> None:
        tool = NewsTool(Config(news_ttl_hours=0))
        result = tool.execute({"subject": "France"})
        self.assertEqual(result.get("outcome"), "ok")
        self.assertTrue(result.get("is_live"))
        self.assertTrue(result.get("answer"))
