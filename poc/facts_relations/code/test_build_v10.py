from __future__ import annotations

import json
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parent


class BuildV10Tests(unittest.TestCase):
    def test_v10_counts(self) -> None:
        audit = json.loads((BASE / "audit" / "new_claims_audit_v10.json").read_text(encoding="utf-8"))
        self.assertEqual(audit["facts_before"], 57)
        self.assertEqual(audit["facts_after"], 59)
        self.assertEqual(len(audit["normalized"]), 2)
        self.assertEqual(len(audit["ignored_duplicates"]), 1)
        self.assertEqual(audit["quarantined_count"], 1)
        self.assertEqual(audit["used_relations"], 34)
        self.assertEqual(audit["contracts"], 34)

    def test_v10_numeric_recovery(self) -> None:
        facts = json.loads((BASE / "facts_claim_context_v10.json").read_text(encoding="utf-8"))["facts"]
        by_relation = {fact["relation"]: fact for fact in facts}
        self.assertEqual(by_relation["commercial_airport_count"]["value"], 3)
        self.assertEqual(by_relation["major_railway_station_count"]["value"], 6)
        self.assertEqual(by_relation["commercial_airport_count"]["normalization"]["method"], "qualifiers.count")
        self.assertEqual(by_relation["major_railway_station_count"]["normalization"]["from"], "six")

    def test_v10_contract_coverage(self) -> None:
        facts = json.loads((BASE / "facts_claim_context_v10.json").read_text(encoding="utf-8"))["facts"]
        contracts = json.loads((BASE / "answer_contracts_v10.json").read_text(encoding="utf-8"))["contracts"]
        used = {fact["relation"] for fact in facts}
        covered = {contract["relation"] for contract in contracts}
        self.assertEqual(used - covered, set())
        self.assertEqual(len(contracts), 34)


if __name__ == "__main__":
    unittest.main()
