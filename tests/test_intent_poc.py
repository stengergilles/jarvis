from __future__ import annotations

import unittest

from jarvis.intent_poc import (
    build_intent_prompt,
    format_intent_poc,
    load_intent_cases,
    run_intent_poc,
)


class IntentPocTests(unittest.TestCase):
    def test_cases_are_loaded_from_data(self) -> None:
        cases = load_intent_cases()
        self.assertEqual(len(cases), 10)
        self.assertEqual(cases[0].expected_intent, "explain")
        self.assertTrue(any(not case.check_topic for case in cases))

    def test_report_counts_intent_and_topic_errors(self) -> None:
        class Client:
            backend = "api"
            model_hint = "test/model"

            def complete_raw(self, prompt: str, **kwargs):
                return {
                    "content": (
                        '{"intent":"explain","topic":"photosynthèse",'
                        '"confidence":0.9}'
                    )
                }

        report = run_intent_poc(Client())
        self.assertFalse(report.error)
        self.assertEqual(report.total, 10)
        self.assertEqual(report.intent_correct, 9)
        self.assertEqual(report.topic_total, 9)
        self.assertEqual(report.topic_correct, 8)
        self.assertEqual(report.canonical_correct, 8)
        rendered = format_intent_poc(report)
        self.assertIn("Intention correcte: 9/10", rendered)
        self.assertIn("Thème correct (explications): 8/9", rendered)

    def test_poc_requires_raw_completion(self) -> None:
        class Client:
            backend = "api"
            model_hint = "openrouter/auto"

            def complete(self, prompt: str, **kwargs):
                return {"content": "{}"}

        report = run_intent_poc(Client())
        self.assertIn("backend API one-shot", report.error)

    def test_prompt_is_strict_and_contains_question(self) -> None:
        prompt = build_intent_prompt("C'est quoi la photosynthèse ?")
        self.assertIn("uniquement avec un objet JSON", prompt)
        self.assertIn("explain|fact|action|other", prompt)
        self.assertIn("photosynthèse", prompt)


if __name__ == "__main__":
    unittest.main()
