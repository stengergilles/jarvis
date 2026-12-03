from __future__ import annotations

import unittest

from fact_merge import merge_facts


class FactMergeTests(unittest.TestCase):
    def test_exact_duplicate_is_removed(self) -> None:
        facts = [
            {"id": "f1", "subject": "Paris", "relation": "area", "value": 105.4, "qualifiers": {}},
            {"id": "f2", "subject": "Paris", "relation": "area", "value": 105.4, "qualifiers": {}},
        ]
        merged, report = merge_facts(facts)
        self.assertEqual(len(merged), 1)
        self.assertEqual(report["duplicates_removed"], 1)

    def test_different_scopes_are_kept_separately(self) -> None:
        facts = [
            {"id": "f1", "subject": "Paris", "relation": "population", "value": 2.04, "qualifiers": {"scope": "city"}},
            {"id": "f2", "subject": "Paris", "relation": "population", "value": 13.3, "qualifiers": {"scope": "metropolitan"}},
        ]
        merged, report = merge_facts(facts)
        self.assertEqual(len(merged), 2)
        self.assertEqual(report["conflict_groups"], [])

    def test_same_scope_conflicting_values_are_flagged(self) -> None:
        facts = [
            {"id": "f1", "subject": "Paris", "relation": "population", "value": 2.04, "qualifiers": {"scope": "city"}},
            {"id": "f2", "subject": "Paris", "relation": "population", "value": 2.10, "qualifiers": {"scope": "city"}},
        ]
        merged, report = merge_facts(facts)
        self.assertEqual(len(merged), 2)
        self.assertEqual(len(report["conflict_groups"]), 1)

    def test_approximation_does_not_create_conflict_by_itself(self) -> None:
        facts = [
            {"id": "f1", "subject": "Paris", "relation": "population", "value": 2.04, "qualifiers": {"scope": "city"}},
            {"id": "f2", "subject": "Paris", "relation": "population", "value": 2.04, "qualifiers": {"scope": "city", "approximate": True}},
        ]
        merged, report = merge_facts(facts)
        self.assertEqual(len(merged), 1)
        self.assertEqual(report["conflict_groups"], [])


if __name__ == "__main__":
    unittest.main()
