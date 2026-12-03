from __future__ import annotations

import json
import unittest
from collections import Counter
from pathlib import Path

BASE = Path(__file__).resolve().parent


class CleanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.facts = json.loads((BASE / "facts_full_clean.json").read_text(encoding="utf-8"))["facts"]
        cls.relations = json.loads((BASE / "relations_full_clean.json").read_text(encoding="utf-8"))["relations"]
        cls.report = json.loads((BASE / "cleaning_report.json").read_text(encoding="utf-8"))
        cls.verification = json.loads((BASE / "verification_clean.json").read_text(encoding="utf-8"))

    def test_clean_removes_rejected_and_keeps_relations(self) -> None:
        self.assertEqual(len(self.facts), 42)
        self.assertEqual(len(self.relations), 16)
        self.assertEqual(self.report["rejected_facts"], 10)
        self.assertFalse(any(fact.get("status") == "rejected" for fact in self.facts))
        relation_names = {item["name"] for item in self.relations}
        self.assertTrue(all(fact["relation"] in relation_names for fact in self.facts))

    def test_nickname_and_region_are_cleaned(self) -> None:
        counts = Counter(fact["relation"] for fact in self.facts)
        self.assertEqual(counts["nickname"], 2)
        self.assertEqual(counts["region"], 4)
        nickname_values = [fact["value"] for fact in self.facts if fact["relation"] == "nickname"]
        self.assertNotIn("Beaubourg", nickname_values)
        self.assertNotIn("Cluny Museum", nickname_values)
        self.assertEqual(counts["alternate_name"], 4)

    def test_population_scopes_are_preserved(self) -> None:
        population = next(item for item in self.relations if item["name"] == "population")
        self.assertEqual(sorted(population["scopes"]), ["city", "metropolitan"])
        self.assertEqual(self.verification["warning_count"], 0)


if __name__ == "__main__":
    unittest.main()
