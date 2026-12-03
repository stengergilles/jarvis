from __future__ import annotations

import json
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parent


class BuildV9Tests(unittest.TestCase):
    def test_v9_counts(self) -> None:
        audit = json.loads((BASE / "audit" / "new_claims_audit_v9.json").read_text(encoding="utf-8"))
        self.assertEqual(audit["accepted_input"], 2)
        self.assertEqual(audit["merged_new"], 2)
        self.assertEqual(audit["quarantined"], 0)
        self.assertEqual(audit["facts_after"], 57)

    def test_v9_contract_coverage(self) -> None:
        facts = json.loads((BASE / "facts_claim_context_v9.json").read_text(encoding="utf-8"))["facts"]
        contracts = json.loads((BASE / "answer_contracts_v9.json").read_text(encoding="utf-8"))["contracts"]
        used = {fact["relation"] for fact in facts}
        covered = {contract["relation"] for contract in contracts}
        self.assertEqual(used - covered, set())
        self.assertEqual(len(contracts), 32)

    def test_v9_media_setting(self) -> None:
        facts = json.loads((BASE / "facts_claim_context_v9.json").read_text(encoding="utf-8"))["facts"]
        values = {fact["value"] for fact in facts if fact["relation"] == "media_setting"}
        self.assertEqual(values, {"Emily in Paris", "Miraculous Ladybug"})


if __name__ == "__main__":
    unittest.main()
