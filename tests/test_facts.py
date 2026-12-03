from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from jarvis.facts import FactStore


class FactStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "facts.sqlite3"
        self.store = FactStore(self.path)
        self.addCleanup(self.store.close)

    def test_put_get_and_persist(self) -> None:
        row = self.store.put(
            "capital",
            "la France",
            "Paris",
            answer="Capitale de France : Paris.",
            source="Wikidata",
            source_url="https://www.wikidata.org/wiki/Q142",
            confidence=0.99,
            status="verified",
        )
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(row["subject_key"], "france")
        self.assertEqual(row["value"], "Paris")
        self.assertTrue(row["fresh"])

        reloaded = FactStore(self.path)
        self.addCleanup(reloaded.close)
        cached = reloaded.lookup("capital", "France")
        self.assertIsNotNone(cached)
        assert cached is not None
        self.assertEqual(cached["value"], "Paris")
        self.assertEqual(cached["source"], "Wikidata")

    def test_unverified_fact_is_not_trusted(self) -> None:
        self.store.put(
            "capital",
            "France",
            "Paris",
            status="unverified",
        )
        self.assertIsNone(self.store.lookup("capital", "France"))
        row = self.store.get("capital", "France")
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(row["status"], "unverified")

    def test_expired_fact_becomes_stale(self) -> None:
        self.store.put(
            "capital",
            "France",
            "Paris",
            status="verified",
            ttl_seconds=1,
        )
        future = datetime.now().astimezone() + timedelta(days=2)
        with mock.patch("jarvis.facts._now_dt", return_value=future):
            row = self.store.get("capital", "France")
            self.assertIsNotNone(row)
            assert row is not None
            self.assertFalse(row["fresh"])
            self.assertEqual(row["status"], "stale")
            self.assertIsNone(self.store.lookup("capital", "France"))

    def test_verify_and_delete(self) -> None:
        row = self.store.put(
            "capital",
            "France",
            "Paris",
            status="sourced",
            ttl_seconds=60,
        )
        assert row is not None
        verified = self.store.verify(int(row["id"]))
        assert verified is not None
        self.assertEqual(verified["status"], "verified")
        self.assertGreater(verified["expires_at"], row["expires_at"])
        self.assertTrue(self.store.delete(int(row["id"])))
        self.assertIsNone(self.store.get_by_id(int(row["id"])))

    def test_status_counts(self) -> None:
        self.store.put("capital", "France", "Paris", status="verified")
        self.store.put("capital", "Belgique", "Bruxelles", status="sourced")
        status = self.store.status()
        self.assertEqual(status["facts"], 2)
        self.assertEqual(status["verified"], 1)
        self.assertEqual(status["sourced"], 1)

    def test_lookup_many(self) -> None:
        self.store.put("capital", "France", "Paris", status="verified")
        self.store.put("capital", "Belgique", "Bruxelles", status="verified")
        rows = self.store.lookup_many(
            "capital", ["France", "Belgique", "Inconnu"]
        )
        self.assertEqual(set(rows), {"France", "Belgique"})


if __name__ == "__main__":
    unittest.main()
