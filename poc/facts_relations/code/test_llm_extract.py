from __future__ import annotations

import unittest

from context import build_document
from llm_extract import extract_document, schema_prompt


def fake_schema(name: str, predicate: str, object_type: str) -> dict:
    return {
        "relations": [
            {
                "name": name,
                "description": "test relation",
                "subject_type": "entity",
                "predicate_aliases": [predicate],
                "object_type": object_type,
                "value_type": "entity",
                "unit": None,
            }
        ]
    }


def fake_fact(subject: str, predicate: str, obj: str, quote: str, section: str) -> dict:
    return {
        "facts": [
            {
                "subject": subject,
                "subject_span": subject,
                "predicate": "test_relation",
                "predicate_span": predicate,
                "object": obj,
                "object_span": obj,
                "unit": None,
                "qualifiers": {},
                "quote": quote,
                "section": section,
            }
        ]
    }


class GenericExtractorTests(unittest.TestCase):
    def test_same_extractor_uses_different_schema_for_lyon_and_ants(self) -> None:
        cases = [
            (
                "Lyon",
                "== History ==\nLyon is a city.",
                "located_in",
                "city",
            ),
            (
                "Ants",
                "== Ecology ==\nAnts live in colonies.",
                "lives_in",
                "colonies",
            ),
        ]
        for subject, text, predicate, obj in cases:
            document = build_document(text, title=subject, revid=1)
            schema = fake_schema("test_relation", predicate, "entity")
            fact = fake_fact(subject, predicate, obj, text.split("\n", 1)[1], "History" if subject == "Lyon" else "Ecology")
            facts, relations, contracts = extract_document(
                document,
                {"title": subject},
                relation_caller=lambda prompt, max_tokens, schema=schema: schema,
                facts_caller=lambda prompt, max_tokens, fact=fact: fact,
            )
            self.assertEqual(len(facts), 1)
            self.assertEqual(facts[0]["subject"], subject)
            self.assertEqual(relations[0]["name"], "test_relation")
            self.assertEqual(len(contracts), 1)

    def test_schema_prompt_does_not_include_paris_schema(self) -> None:
        document = build_document("== History ==\nLyon is a city.", title="Lyon", revid=1)
        prompt = schema_prompt(document, "Lyon")
        self.assertIn("Lyon", prompt)
        self.assertNotIn("arrondissement", prompt.lower())
        self.assertNotIn("capital_of", prompt)


if __name__ == "__main__":
    unittest.main()
