from __future__ import annotations

import unittest

from query_factbase import answer_question


class ArgumentBindingTests(unittest.TestCase):
    def test_capital_of_france_binds_country(self) -> None:
        result = answer_question("What is the capital of France?")
        self.assertEqual(result["status"], "answered")
        self.assertEqual(result["subject"], "Paris")
        self.assertEqual(result["facts"], ["paris:f001"])

    def test_capital_of_italy_does_not_fall_back_to_france(self) -> None:
        result = answer_question("What is the capital of Italy?")
        self.assertEqual(result["status"], "abstain")
        self.assertEqual(result["facts"], [])

    def test_twinned_with_binds_rome(self) -> None:
        result = answer_question("Is Paris twinned with Rome?")
        self.assertEqual(result["relation"], "twinned_with")
        self.assertEqual(result["status"], "answered")
        self.assertEqual(result["facts"], ["paris:f023"])
        self.assertIn("Rome", result["answer"])

    def test_hosts_organization_binds_unesco(self) -> None:
        result = answer_question("Does Paris host UNESCO?")
        self.assertEqual(result["relation"], "hosts_organization")
        self.assertEqual(result["status"], "answered")
        self.assertEqual(result["facts"], ["paris:f034"])
        self.assertIn("UNESCO", result["answer"])

    def test_located_in_region_binds_ile_de_france(self) -> None:
        result = answer_question("Is Paris in Île-de-France?")
        self.assertEqual(result["relation"], "located_in_region")
        self.assertEqual(result["status"], "answered")
        self.assertEqual(result["facts"], ["paris:f024"])
        self.assertIn("Île-de-France", result["answer"])

    def test_subject_phrase_is_not_treated_as_object(self) -> None:
        mayor = answer_question("Who is the current mayor of Paris?")
        self.assertEqual(mayor["status"], "answered")
        self.assertIn("Emmanuel Grégoire", mayor["answer"])
        population = answer_question("What is the population of Paris?")
        self.assertIn(population["status"], {"answered", "qualify"})
        self.assertIn("2040000", population["answer"])


if __name__ == "__main__":
    unittest.main()
