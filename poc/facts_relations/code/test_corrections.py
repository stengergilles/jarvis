from __future__ import annotations

import unittest

from extract_compact import SECTION_ID, facts_prompt, normalize_facts
from schema import normalize_relations, relation_for

TEXT = (
    "Paris has an estimated population of 2.04 million. "
    "The metropolitan population is 13.3 million. "
    "Paris covers an area of 105.4 km2."
)


class AutonomousSchemaTests(unittest.TestCase):
    def test_llm_schema_defines_relations_without_prefilled_map(self) -> None:
        relations = normalize_relations(
            [
                {"name": "Population", "value_type": "integer", "aliases": ["inhabitants"]},
                {"name": "population", "value_type": "integer", "aliases": ["number of inhabitants"]},
                {"name": "surface", "value_type": "number", "aliases": ["area"]},
            ]
        )
        self.assertEqual([item["name"] for item in relations], ["population", "surface"])
        self.assertIn("inhabitants", relations[0]["aliases"])
        self.assertIn("number of inhabitants", relations[0]["aliases"])
        # No pre-filled canonical mapping: "surface" stays "surface".
        self.assertEqual(relations[1]["name"], "surface")

    def test_alias_from_llm_schema_maps_fact_relation(self) -> None:
        relations = normalize_relations(
            [
                {
                    "name": "population",
                    "value_type": "integer",
                    "aliases": ["inhabitants", "metropolitan population"],
                },
                {"name": "area", "value_type": "number", "aliases": ["surface"]},
            ]
        )
        self.assertEqual(relation_for("inhabitants", relations), "population")
        self.assertEqual(relation_for("metropolitan population", relations), "population")

    def test_unknown_fact_relation_becomes_candidate(self) -> None:
        relations = normalize_relations(
            [{"name": "population", "value_type": "integer", "aliases": ["inhabitants"]}]
        )
        raw = {
            "facts": [
                {
                    "subject": "Paris",
                    "relation": "mayor",
                    "value": "Someone",
                    "qualifiers": {},
                    "quote": "Paris has an estimated population of 2.04 million.",
                    "section": SECTION_ID,
                }
            ]
        }
        facts, auto, corrections = normalize_facts(raw, TEXT, relations)
        self.assertEqual(facts[0]["relation"], "mayor")
        self.assertEqual([item["name"] for item in auto], ["mayor"])

    def test_section_and_approximation_are_corrected(self) -> None:
        relations = normalize_relations(
            [
                {"name": "population", "value_type": "integer", "aliases": ["inhabitants"]},
                {"name": "area", "value_type": "number", "aliases": ["surface"]},
            ]
        )
        raw = {
            "facts": [
                {
                    "subject": "Paris",
                    "relation": "population",
                    "value": 2040000,
                    "unit": "inhabitants",
                    "qualifiers": {},
                    "quote": "Paris has an estimated population of 2.04 million.",
                    "section": "Demographics",
                },
                {
                    "subject": "Paris",
                    "relation": "area",
                    "value": 105.4,
                    "unit": "km2",
                    "qualifiers": {},
                    "quote": "citation absent",
                    "section": SECTION_ID,
                },
            ]
        }
        facts, auto, corrections = normalize_facts(raw, TEXT, relations)
        population = facts[0]
        self.assertEqual(population["source"]["section"], SECTION_ID)
        self.assertEqual(population["source"]["llm_section"], "Demographics")
        self.assertTrue(population["source"]["section_corrected"])
        self.assertTrue(population["qualifiers"]["approximate"])
        self.assertTrue(population["source"]["quote_found"])

        area = facts[1]
        self.assertFalse(area["source"]["quote_found"])
        self.assertEqual(area["relation"], "area")
        self.assertEqual(auto, [])
        self.assertEqual(len(corrections["section_corrections"]), 1)
        self.assertEqual(len(corrections["approximation_corrections"]), 1)

    def test_prompts_do_not_contain_a_prefilled_relation_catalog(self) -> None:
        relations = normalize_relations(
            [{"name": "population", "value_type": "integer", "aliases": ["inhabitants"]}]
        )
        relation_prompt = __import__("extract_compact").relation_prompt(TEXT)
        facts_prompt_text = facts_prompt(TEXT, relations)
        self.assertIn("there is no pre-existing vocabulary", relation_prompt)
        self.assertIn("one relation per concept", relation_prompt)
        self.assertIn("use qualifiers", relation_prompt)
        self.assertIn('LANGUAGE = "en"', facts_prompt_text)
        self.assertIn('SECTION_ID = "Introduction"', facts_prompt_text)
        self.assertIn("never invent another section", facts_prompt_text)
        self.assertIn("estimated", facts_prompt_text)


if __name__ == "__main__":
    unittest.main()
