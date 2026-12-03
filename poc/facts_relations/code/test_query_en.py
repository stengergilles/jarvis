from __future__ import annotations

import unittest

from query_en import answer_question


class QueryTests(unittest.TestCase):
    def test_city_population(self) -> None:
        result = answer_question("What is the population of Paris?")
        self.assertEqual(result["status"], "answered")
        self.assertIn("2040000", result["answer"])

    def test_metropolitan_population(self) -> None:
        result = answer_question("What is the metropolitan population of Paris?")
        self.assertEqual(result["status"], "answered")
        self.assertIn("13300000", result["answer"])

    def test_area(self) -> None:
        result = answer_question("What is the area of Paris?")
        self.assertEqual(result["status"], "answered")
        self.assertIn("105.4", result["answer"])

    def test_arrondissements(self) -> None:
        result = answer_question("How many arrondissements does Paris have?")
        self.assertIn("20", result["answer"])

    def test_capital_of_france(self) -> None:
        result = answer_question("What is the capital of France?")
        self.assertIn("Paris", result["answer"])

    def test_olympics(self) -> None:
        result = answer_question("What are the Summer Olympics host years?")
        for year in ("1900", "1924", "2024"):
            self.assertIn(year, result["answer"])

    def test_unesco(self) -> None:
        result = answer_question("What is the UNESCO designation year?")
        self.assertIn("1991", result["answer"])

    def test_twin_city(self) -> None:
        result = answer_question("What are the twin cities of Paris?")
        self.assertIn("Rome", result["answer"])

    def test_unknown_entity_abstains(self) -> None:
        result = answer_question("Who is the mayor of London?")
        self.assertEqual(result["status"], "abstain")


if __name__ == "__main__":
    unittest.main()
