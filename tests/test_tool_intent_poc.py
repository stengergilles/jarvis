from __future__ import annotations

import unittest

from jarvis.tool_intent_poc import (
    TOOL_CASES,
    TOOL_INTENTS,
    ToolCatalog,
    build_tool_examples_prompt,
    format_tool_intent_poc,
    parse_tool_examples,
    run_tool_intent_poc,
)


class ToolIntentPocTests(unittest.TestCase):
    def test_poc_has_eight_intents_and_24_cases(self) -> None:
        self.assertEqual(len(TOOL_INTENTS), 8)
        self.assertEqual(len(TOOL_CASES), 24)

    def test_parse_examples(self) -> None:
        positives, negatives = parse_tool_examples(
            '{"positives":["ouvre https://a.test"],'
            '"negatives":["c\'est quoi une URL ?"]}'
        )
        self.assertEqual(positives, ("ouvre https://a.test",))
        self.assertEqual(negatives, ("c'est quoi une URL ?",))

    def test_prompt_targets_intent(self) -> None:
        prompt = build_tool_examples_prompt(
            "open_url", "ouvrir une URL"
        )
        self.assertIn("open_url", prompt)
        self.assertIn("10 paraphrases positives", prompt)
        self.assertIn("8 paraphrases négatives", prompt)

    def test_offline_evaluation_with_exact_examples(self) -> None:
        by_intent: dict[str, list[str]] = {
            intent: [] for intent, _description in TOOL_INTENTS
        }
        for case in TOOL_CASES:
            for intent in case.expected:
                by_intent[intent].append(case.text)
        catalogs = tuple(
            ToolCatalog(
                intent=intent,
                positives=tuple(by_intent[intent]),
                negatives=tuple(
                    case.text
                    for case in TOOL_CASES
                    if intent not in case.expected
                ),
            )
            for intent, _description in TOOL_INTENTS
        )

        class Client:
            backend = "api"
            model_hint = "test/model"
            api_key = "secret"

            def complete_raw(self, prompt: str, **kwargs):
                raise AssertionError("catalogues fournis : aucun appel API")

        report = run_tool_intent_poc(Client(), catalogs=catalogs)
        self.assertFalse(report.error)
        self.assertEqual(len(report.results), len(TOOL_CASES))
        self.assertGreaterEqual(report.exact_correct, 20)
        rendered = format_tool_intent_poc(report)
        self.assertIn("POC outils", rendered)
        self.assertIn("Ensemble exact:", rendered)
        self.assertIn("open_url", rendered)


if __name__ == "__main__":
    unittest.main()
