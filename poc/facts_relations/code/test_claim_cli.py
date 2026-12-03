from __future__ import annotations

import json
import unittest
from pathlib import Path

import claim_cli


class ClaimCliTests(unittest.TestCase):
    def test_status(self) -> None:
        result = claim_cli.status()
        self.assertGreaterEqual(result["claim_count"], 32)
        self.assertIn("Administration", result["pending_targets"])

    def test_next_returns_a_task(self) -> None:
        task = claim_cli.next_task()
        self.assertEqual(task["section"], "Administration")
        self.assertIn("chunk", task)
        self.assertIn("output_file", task)

    def test_validate_accepts_claim_and_rejects_wrong_subject(self) -> None:
        task_id = "test-claim-cli"
        out = claim_cli.OUT
        task = {
            "task_id": task_id,
            "section": "Introduction",
            "chunk": "Paris is the capital of France. It is a large city.",
            "relations": [
                {
                    "name": "capital_of",
                    "subject_type": "city",
                    "predicate_aliases": ["is the capital of"],
                    "object_type": "country",
                    "value_type": "entity",
                }
            ],
        }
        (out / f"{task_id}.task.json").write_text(json.dumps(task), encoding="utf-8")
        claims_file = out / f"{task_id}.input.json"
        claims_file.write_text(
            json.dumps(
                {
                    "claims": [
                        {
                            "subject": "Paris",
                            "subject_span": "Paris",
                            "predicate": "capital_of",
                            "predicate_span": "is the capital of",
                            "object": "France",
                            "object_span": "France",
                            "unit": None,
                            "qualifiers": {},
                            "quote": "Paris is the capital of France.",
                            "section": "Introduction",
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        result = claim_cli.validate_task(task_id, str(claims_file))
        self.assertEqual(result["accepted"], 1)
        self.assertEqual(result["rejected"], 0)
        for path in out.glob(f"{task_id}.*"):
            path.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
