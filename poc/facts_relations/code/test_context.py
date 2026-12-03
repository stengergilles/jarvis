from __future__ import annotations

import unittest

from context import build_document, find_sentence, resolve_subject, sentence_context


class ContextTests(unittest.TestCase):
    def test_explicit_subject(self) -> None:
        result = resolve_subject("Paris is the capital of France.", None)
        self.assertEqual(result["subject"], "Paris")
        self.assertEqual(result["subject_source"], "explicit")

    def test_inherited_subject(self) -> None:
        previous = "Paris is the capital and largest city of France."
        result = resolve_subject("Located on the Seine in the centre of the region.", previous)
        self.assertEqual(result["subject"], "Paris")
        self.assertEqual(result["subject_source"], "inherited")

    def test_explicit_reference_to_city(self) -> None:
        previous = "Paris is a major city."
        result = resolve_subject("The city also hosted the finals of the World Cup.", previous)
        self.assertEqual(result["subject"], "Paris")
        self.assertEqual(result["subject_source"], "explicit_reference")

    def test_electricity_sentence_is_not_inherited(self) -> None:
        previous = "Paris is the capital of France."
        result = resolve_subject("50% of electricity generated in Île-de-France came from cogeneration.", previous)
        self.assertIsNone(result["subject"])

    def test_document_context(self) -> None:
        text = "Paris is the capital of France.\n\n== History ==\nParis grew over time."
        document = build_document(text)
        sentence = find_sentence(document, "Paris grew over time.")
        self.assertIsNotNone(sentence)
        context = sentence_context(document, sentence)
        self.assertEqual(context["section"], "History")
        self.assertEqual(context["document"], "Paris")


if __name__ == "__main__":
    unittest.main()
