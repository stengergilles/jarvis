from __future__ import annotations

import unittest

from claim import normalize_claim_relations, validate_claim

REGION_TEXT = "Paris is located in the Île-de-France region."
NICK_TEXT = "Paris is nicknamed the City of Light."
AREA_TEXT = "Paris covers an area of 105.4 km2."
POMPIDOU_TEXT = "Centre Georges Pompidou, also known as Beaubourg."
TRANSIT_TEXT = "Île-de-France Mobilités oversees the transit network in the region."
HUB_TEXT = "Paris is the most important hub of France's motorway network."

RELATIONS = normalize_claim_relations(
    [
        {
            "name": "located_in_region",
            "subject_type": "city",
            "predicate_aliases": ["located in", "situated in"],
            "object_type": "administrative_region",
            "value_type": "entity",
        },
        {
            "name": "has_nickname",
            "subject_type": "city",
            "predicate_aliases": ["nicknamed", "known as"],
            "object_type": "nickname",
            "value_type": "text",
        },
        {
            "name": "area",
            "subject_type": "city",
            "predicate_aliases": ["covers an area of", "area of"],
            "object_type": "area",
            "value_type": "number",
            "unit": "km2",
        },
    ]
)


class ClaimValidationTests(unittest.TestCase):
    def test_valid_region_claim(self) -> None:
        claim, errors = validate_claim(
            {
                "subject": "Paris",
                "subject_span": "Paris",
                "predicate": "located_in_region",
                "predicate_span": "located in",
                "object": "Île-de-France",
                "object_span": "Île-de-France",
                "quote": REGION_TEXT,
                "section": "Introduction",
            },
            REGION_TEXT,
            RELATIONS,
        )
        self.assertEqual(errors, [])
        self.assertEqual(claim["relation"], "located_in_region")

    def test_valid_nickname_claim(self) -> None:
        claim, errors = validate_claim(
            {
                "subject": "Paris",
                "subject_span": "Paris",
                "predicate": "has_nickname",
                "predicate_span": "nicknamed",
                "object": "City of Light",
                "object_span": "City of Light",
                "quote": NICK_TEXT,
                "section": "Introduction",
            },
            NICK_TEXT,
            RELATIONS,
        )
        self.assertEqual(errors, [])

    def test_pompidou_is_not_a_paris_nickname(self) -> None:
        claim, errors = validate_claim(
            {
                "subject": "Paris",
                "subject_span": "Centre Georges Pompidou",
                "predicate": "has_nickname",
                "predicate_span": "known as",
                "object": "Beaubourg",
                "object_span": "Beaubourg",
                "quote": POMPIDOU_TEXT,
                "section": "Culture",
            },
            POMPIDOU_TEXT,
            RELATIONS,
        )
        self.assertIsNone(claim)
        self.assertIn("subject_span_does_not_match_subject", errors)

    def test_transit_is_not_a_region_claim(self) -> None:
        claim, errors = validate_claim(
            {
                "subject": "Paris",
                "subject_span": "Paris",
                "predicate": "located_in_region",
                "predicate_span": "oversees",
                "object": "transit network",
                "object_span": "transit network",
                "quote": TRANSIT_TEXT,
                "section": "Infrastructure",
            },
            TRANSIT_TEXT,
            RELATIONS,
        )
        self.assertIsNone(claim)
        self.assertIn("subject_span_not_in_quote", errors)

    def test_hub_is_not_a_region_claim(self) -> None:
        claim, errors = validate_claim(
            {
                "subject": "Paris",
                "subject_span": "Paris",
                "predicate": "located_in_region",
                "predicate_span": "hub of",
                "object": "France",
                "object_span": "France",
                "quote": HUB_TEXT,
                "section": "Infrastructure",
            },
            HUB_TEXT,
            RELATIONS,
        )
        self.assertIsNone(claim)
        self.assertIn("predicate_not_allowed", errors)

    def test_numeric_object(self) -> None:
        claim, errors = validate_claim(
            {
                "subject": "Paris",
                "subject_span": "Paris",
                "predicate": "area",
                "predicate_span": "covers an area of",
                "object": 105.4,
                "object_span": "105.4 km2",
                "quote": AREA_TEXT,
                "section": "Geography",
            },
            AREA_TEXT,
            RELATIONS,
        )
        self.assertEqual(errors, [])
        self.assertEqual(claim["value"], 105.4)


if __name__ == "__main__":
    unittest.main()
