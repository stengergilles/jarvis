from __future__ import annotations

import unittest

from jarvis.links import (
    SourceLink,
    extract_http_links,
    extract_source_links,
    open_external_url,
)


class LinkTests(unittest.TestCase):
    def test_extracts_http_links_without_duplicates(self) -> None:
        links = extract_http_links(
            "Sources : https://example.test/a, https://example.test/a "
            "et http://autre.test/b."
        )
        self.assertEqual(
            links,
            [
                ("example.test", "https://example.test/a"),
                ("autre.test", "http://autre.test/b"),
            ],
        )

    def test_rejects_non_http_schemes(self) -> None:
        self.assertEqual(
            extract_http_links("javascript:alert(1) file:///tmp/x"),
            [],
        )
        self.assertFalse(open_external_url("javascript:alert(1)"))
        self.assertFalse(open_external_url("file:///tmp/x"))

    def test_limits_number_of_links(self) -> None:
        links = extract_http_links(
            " ".join(f"https://example.test/{i}" for i in range(10)),
            limit=3,
        )
        self.assertEqual(len(links), 3)

    def test_extracts_news_title_and_source(self) -> None:
        text = (
            "Actualités · 05/11/2026\n\n"
            "1. Grève des lycéens — L'Est Républicain · 05/11/2026\n"
            "   Manifestations et blocages.\n"
            "   https://example.test/news/1\n"
            "2. Budget — Le Monde · 04/11/2026\n"
            "   https://example.test/news/2\n"
        )
        self.assertEqual(
            extract_source_links(text),
            [
                SourceLink(
                    label="L'Est Républicain",
                    title="Grève des lycéens",
                    url="https://example.test/news/1",
                ),
                SourceLink(
                    label="Le Monde",
                    title="Budget",
                    url="https://example.test/news/2",
                ),
            ],
        )

    def test_generic_link_uses_domain_as_label(self) -> None:
        links = extract_source_links("Source : https://www.example.test/x")
        self.assertEqual(
            links,
            [
                SourceLink(
                    label="example.test",
                    title="",
                    url="https://www.example.test/x",
                )
            ],
        )

    def test_loopback_url_is_not_a_source(self) -> None:
        text = (
            "server_url: http://127.0.0.1:8081\n"
            "Source : https://www.example.test/x\n"
        )
        self.assertEqual(
            extract_source_links(text),
            [
                SourceLink(
                    label="example.test",
                    title="",
                    url="https://www.example.test/x",
                )
            ],
        )
        self.assertEqual(
            extract_source_links("http://localhost:8081"),
            [],
        )


if __name__ == "__main__":
    unittest.main()
