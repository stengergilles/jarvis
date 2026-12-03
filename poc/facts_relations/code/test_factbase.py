from __future__ import annotations

import json
import unittest
from pathlib import Path

from factbase import load_bundle, load_catalog
from wikipedia_fetch import read_wikipedia

BASE = Path(__file__).resolve().parent


class FactBaseTests(unittest.TestCase):
    def test_paris_is_migrated_with_namespaced_ids(self) -> None:
        catalog = load_catalog()
        self.assertIn("paris", catalog["documents"])
        self.assertIn("lyon", catalog["documents"])
        bundle = load_bundle("paris")
        self.assertEqual(bundle.document_id, "paris")
        self.assertEqual(bundle.subject, "Paris")
        self.assertEqual(len(bundle.facts), 59)
        self.assertEqual(len(bundle.contracts), 34)
        self.assertTrue(all(fact["id"].startswith("paris:") for fact in bundle.facts))
        self.assertEqual(bundle.facts[0]["document_id"], "paris")

    def test_lyon_is_document_scoped(self) -> None:
        bundle = load_bundle("lyon")
        self.assertEqual(bundle.document_id, "lyon")
        self.assertEqual(bundle.subject, "Lyon")
        self.assertEqual(len(bundle.facts), 4)
        self.assertTrue(all(fact["id"].startswith("lyon:") for fact in bundle.facts))
        self.assertTrue(all(fact["document_id"] == "lyon" for fact in bundle.facts))

    def test_read_wikipedia_does_not_replace_paris_facts(self) -> None:
        before = load_bundle("paris")
        after = read_wikipedia("Paris")
        self.assertEqual(len(after.facts), len(before.facts))
        self.assertEqual(after.facts[0]["id"], before.facts[0]["id"])


if __name__ == "__main__":
    unittest.main()
