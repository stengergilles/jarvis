from __future__ import annotations

import unittest

from name_norm import normalize_name


class NameNormTests(unittest.TestCase):
    def test_prefix_and_suffix_are_symmetric(self) -> None:
        expected = "arrondissement"
        for raw in [
            "list_of_arrondissements",
            "arrondissements_list",
            "arrondissements_count",
            "count_of_arrondissements",
            "number_of_arrondissements",
        ]:
            result = normalize_name(raw)
            self.assertEqual(result["concept"], expected, raw)

    def test_roles_are_preserved(self) -> None:
        self.assertEqual(normalize_name("list_of_arrondissements")["role_type"], "shape")
        self.assertEqual(normalize_name("arrondissements_count")["role_type"], "measure")
        self.assertEqual(normalize_name("population_group")["role_type"], "group")

    def test_single_concept_is_not_reduced(self) -> None:
        self.assertEqual(normalize_name("area")["concept"], "area")
        self.assertEqual(normalize_name("population")["concept"], "population")

    def test_plural_is_lemmatized(self) -> None:
        self.assertEqual(normalize_name("number_of_inhabitants")["concept"], "inhabitant")

    def test_function_words_are_removed_from_concept(self) -> None:
        self.assertEqual(normalize_name("capital_of")["concept"], "capital")

    def test_unrecognized_compound_is_kept(self) -> None:
        self.assertEqual(
            normalize_name("unesco_world_heritage_site")["concept"],
            "unesco_world_heritage_site",
        )


if __name__ == "__main__":
    unittest.main()
