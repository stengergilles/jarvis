from __future__ import annotations

import unittest

from query_contract_engine import answer_question


class QueryContractTests(unittest.TestCase):
    def test_population_lists_scopes(self) -> None:
        result = answer_question("What is the population of Paris?")
        self.assertIn(result["status"], {"qualify", "answered"})
        self.assertIn("city", result["answer"])
        self.assertIn("agglomeration", result["answer"])

    def test_area(self) -> None:
        result = answer_question("What is the area of Paris?")
        self.assertIn("105.4", result["answer"])

    def test_capital(self) -> None:
        result = answer_question("What is the capital of France?")
        self.assertIn("Paris", result["answer"])

    def test_unknown(self) -> None:
        result = answer_question("Who is the mayor of London?")
        self.assertEqual(result["status"], "abstain")


if __name__ == "__main__":
    unittest.main()
