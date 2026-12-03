from __future__ import annotations

import os
import unittest

from jarvis.config import Config
from jarvis.search import SearchService
from jarvis.tools.search import SearchTool


class _FakeDDGS:
    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows
        self.calls: list[tuple[str, dict]] = []

    def text(self, query: str, **kwargs):
        self.calls.append((query, kwargs))
        return list(self.rows)


class SearchServiceTests(unittest.TestCase):
    def test_deduplicates_and_caches(self) -> None:
        fake = _FakeDDGS(
            [
                {
                    "title": "Paris",
                    "href": "https://example.test/paris",
                    "body": "Capitale de la France.",
                },
                {
                    "title": "Paris bis",
                    "href": "https://example.test/paris#x",
                    "body": "Doublon.",
                },
                {
                    "title": "Lyon",
                    "href": "https://example.test/lyon",
                    "body": "Ville.",
                },
                {
                    "title": "Paris",
                    "href": "https://example.test/paris-copy",
                    "body": "Même titre, autre URL.",
                },
            ]
        )
        service = SearchService(
            Config(search_ttl_seconds=60),
            ddgs_factory=lambda: fake,
        )
        first = service.search("capitale France", max_results=5)
        self.assertEqual(len(first.results), 2)
        self.assertFalse(first.cached)
        second = service.search("capitale France", max_results=5)
        self.assertTrue(second.cached)
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(fake.calls[0][1]["max_results"], 5)

    def test_empty_query_is_an_error(self) -> None:
        service = SearchService(Config(), ddgs_factory=lambda: _FakeDDGS([]))
        response = service.search("")
        self.assertTrue(response.error)

    def test_no_result_is_an_error(self) -> None:
        service = SearchService(Config(), ddgs_factory=lambda: _FakeDDGS([]))
        response = service.search("inconnu")
        self.assertEqual(response.results, ())
        self.assertTrue(response.error)


class SearchToolTests(unittest.TestCase):
    def test_tool_formats_results(self) -> None:
        fake = _FakeDDGS(
            [
                {
                    "title": "Paris",
                    "href": "https://example.test/paris",
                    "body": "Capitale de la France.",
                }
            ]
        )
        tool = SearchTool(
            Config(search_ttl_seconds=0),
            service=SearchService(Config(), ddgs_factory=lambda: fake),
        )
        result = tool.execute({"query": "capitale France"})
        self.assertEqual(result["outcome"], "ok")
        self.assertIn("Paris", result["answer"])
        self.assertEqual(result["results"][0]["url"], "https://example.test/paris")

    def test_tool_rejects_empty_query(self) -> None:
        tool = SearchTool(Config(), service=SearchService(Config()))
        result = tool.execute({"query": ""})
        self.assertEqual(result["outcome"], "error")
        self.assertTrue(result["error"])

    def test_tool_is_read_only(self) -> None:
        tool = SearchTool(Config(), service=SearchService(Config()))
        risk, _reason = tool.risk({"query": "x"})
        self.assertEqual(risk, "safe")


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(
    os.environ.get("JARVIS_LIVE_TESTS") == "1",
    "test live DDGS désactivé (JARVIS_LIVE_TESTS=1 pour l'activer)",
)
class SearchLiveTests(unittest.TestCase):
    def test_live_ddgs(self) -> None:
        from jarvis.tools.search import SearchTool

        tool = SearchTool(Config(search_ttl_seconds=0))
        result = tool.execute({"query": "capitale de la France"})
        self.assertEqual(result.get("outcome"), "ok")
        self.assertTrue(result.get("results"))
