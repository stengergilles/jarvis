from __future__ import annotations

import json
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parent


class BuildV8Tests(unittest.TestCase):
    def test_audit_counts(self) -> None:
        audit = json.loads((BASE / "audit" / "new_claims_audit_v8.json").read_text(encoding="utf-8"))
        self.assertEqual(audit["input_new_claims"], 27)
        self.assertEqual(audit["merged_new_claims"], 23)
        self.assertEqual(audit["quarantined_count"], 4)
        self.assertEqual(audit["facts_after"], 55)

    def test_quarantine_reasons(self) -> None:
        audit = json.loads((BASE / "audit" / "new_claims_audit_v8.json").read_text(encoding="utf-8"))
        duplicates = {item["relation"] for item in audit["duplicates"]}
        invalid = {(item["relation"], item["reason"]) for item in audit["invalid"]}
        self.assertEqual(duplicates, {"capital_of"})
        self.assertIn(("commercial_airport_count", "invalid_value_type"), invalid)
        self.assertIn(("major_railway_station_count", "invalid_value_type"), invalid)
        self.assertIn(("municipal_park_count", "invalid_value_type"), invalid)

    def test_fact_ids_are_unique_and_new_facts_have_context(self) -> None:
        facts = json.loads((BASE / "facts_claim_context_v8.json").read_text(encoding="utf-8"))["facts"]
        ids = [fact.get("id") for fact in facts]
        self.assertEqual(len(ids), len(set(ids)))
        new_facts = [fact for fact in facts if str(fact.get("id", "")) >= "f033"]
        self.assertTrue(new_facts)
        for fact in new_facts:
            self.assertIn("context", fact)
            self.assertTrue(fact.get("source", {}).get("task_id"))

    def test_population_is_not_multi_valued(self) -> None:
        contracts = json.loads((BASE / "answer_contracts_v8.json").read_text(encoding="utf-8"))["contracts"]
        by_relation = {contract["relation"]: contract for contract in contracts}
        self.assertFalse(by_relation["population"]["multi_valued"])
        self.assertTrue(by_relation["hosts_organization"]["multi_valued"])


if __name__ == "__main__":
    unittest.main()
