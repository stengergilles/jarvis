from __future__ import annotations

import unittest

from factbase import DocumentBundle, load_bundle
from query_factbase import answer_question


def lyon_bundle(paris: DocumentBundle) -> DocumentBundle:
    return DocumentBundle(
        document_id="lyon",
        subject="Lyon",
        title="Lyon",
        language="en",
        revid=123456,
        facts=[
            {
                "id": "lyon:f001",
                "local_id": "f001",
                "document_id": "lyon",
                "subject": "Lyon",
                "relation": "population",
                "value": 522000,
                "unit": "people",
                "qualifiers": {"scope": "city", "date": "2023"},
                "status": "validated",
            }
        ],
        relations=paris.relations,
        contracts=[item for item in paris.contracts if item["relation"] == "population"],
        metadata={"aliases": ["Lyon"]},
    )


class MultiDocumentQueryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.paris = load_bundle("paris")
        self.lyon = lyon_bundle(self.paris)
        self.bundles = [self.paris, self.lyon]

    def test_paris_question_stays_on_paris(self) -> None:
        result = answer_question("What is the population of Paris?", bundles=self.bundles)
        self.assertEqual(result["subject"], "Paris")
        self.assertTrue(all(fid.startswith("paris:") for fid in result["facts"]))

    def test_lyon_question_stays_on_lyon(self) -> None:
        result = answer_question("What is the population of Lyon?", bundles=self.bundles)
        self.assertEqual(result["subject"], "Lyon")
        self.assertIn("522000", result["answer"])
        self.assertEqual(result["facts"], ["lyon:f001"])

    def test_two_subjects_are_compared_without_cross_contamination(self) -> None:
        result = answer_question("Compare the population of Paris and Lyon", bundles=self.bundles)
        self.assertEqual(result["status"], "comparison")
        self.assertEqual(set(result["subjects"]), {"Paris", "Lyon"})
        self.assertEqual(len(result["answers"]), 2)
        self.assertTrue(any(fid.startswith("paris:") for fid in result["facts"]))
        self.assertTrue(any(fid.startswith("lyon:") for fid in result["facts"]))
        self.assertIn("Paris", result["answer"])
        self.assertIn("Lyon", result["answer"])

    def test_unknown_subject_abstains(self) -> None:
        result = answer_question("Who is the mayor of London?", bundles=self.bundles)
        self.assertEqual(result["status"], "abstain")

    def test_real_lyon_population(self) -> None:
        result = answer_question("What is the population of Lyon?")
        self.assertEqual(result["subject"], "Lyon")
        self.assertIn("519127", result["answer"])
        self.assertEqual(result["facts"], ["lyon:f002"])

    def test_capital_of_france_ignores_lyon_historical_capital(self) -> None:
        result = answer_question("What is the capital of France?")
        self.assertEqual(result["status"], "answered")
        self.assertEqual(result["subject"], "Paris")
        self.assertIn("Paris is the capital of France", result["answer"])


if __name__ == "__main__":
    unittest.main()
