from __future__ import annotations

import unittest

from dictionary import (
    direct_hypernyms,
    same_synset,
    shared_hypernyms,
    synsets,
    synonyms,
)


class DictionaryTests(unittest.TestCase):
    def test_wordnet_synonyms(self) -> None:
        values = synonyms("car", "n")
        self.assertIn("auto", values)
        self.assertIn("automobile", values)
        self.assertTrue(same_synset("car", "automobile"))

    def test_wordnet_hypernyms(self) -> None:
        values = direct_hypernyms("car", "n")
        self.assertIn("motor_vehicle.n.01", values)
        self.assertTrue(shared_hypernyms("car", "bus"))
        self.assertFalse(same_synset("car", "bus"))

    def test_machine_names_are_not_in_wordnet(self) -> None:
        self.assertEqual(synsets("number_of_arrondissements"), [])

    def test_population_and_inhabitants_are_not_same_synset(self) -> None:
        self.assertFalse(same_synset("population", "inhabitants"))


if __name__ == "__main__":
    unittest.main()
