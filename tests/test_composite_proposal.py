from __future__ import annotations

import unittest

from jarvis.composite_proposal import (
    ProposalError,
    build_proposal_prompt,
    parse_proposal,
    request_proposal,
)


class CompositeProposalTests(unittest.TestCase):
    def test_parse_fenced_json(self) -> None:
        raw = """Voici la proposition.
```json
{
  "constructions": [
    {
      "id": "fr.call.appeler.obj.v1",
      "predicate": "call",
      "surface": {"lemma": "appeler", "upos": "VERB"},
      "args": {"patient": {"source": "object", "type": "person|phone"}}
    }
  ],
  "slot_paths": {"segments.0.args.patient": "1"},
  "positives": ["appelle Paul"],
  "negatives": ["appelle ça un problème"]
}
```
"""
        proposal = parse_proposal(raw)
        self.assertEqual(len(proposal["constructions"]), 1)
        self.assertEqual(proposal["slot_paths"]["segments.0.args.patient"], "1")
        self.assertEqual(proposal["positives"], ["appelle Paul"])
        self.assertEqual(proposal["negatives"], ["appelle ça un problème"])

    def test_parse_plain_json_with_surrounding_text(self) -> None:
        raw = (
            "Proposition: "
            '{"constructions": [], "slot_paths": {"segments.0.args.x": "1"}, '
            '"positives": [], "negatives": []}'
            " Fin."
        )
        proposal = parse_proposal(raw)
        self.assertEqual(proposal["constructions"], [])
        self.assertEqual(proposal["slot_paths"], {"segments.0.args.x": "1"})

    def test_invalid_proposal_is_rejected(self) -> None:
        with self.assertRaises(ProposalError):
            parse_proposal("pas de json")
        with self.assertRaises(ProposalError):
            parse_proposal('{"constructions": "non"}')
        with self.assertRaises(ProposalError):
            parse_proposal(
                '{"constructions": [], "slot_paths": "non", '
                '"positives": [], "negatives": []}'
            )

    def test_parse_new_predicates(self) -> None:
        proposal = parse_proposal(
            '{"predicates": [{"name": "greet", "kind": "action", '
            '"roles": {"patient": {"type": "person", "required": true}}}], '
            '"constructions": [], "slot_paths": {}, '
            '"positives": [], "negatives": []}'
        )
        self.assertEqual(proposal["predicates"][0]["name"], "greet")
        self.assertEqual(
            proposal["predicates"][0]["roles"]["patient"]["type"],
            "person",
        )

    def test_predicate_key_wins_over_empty_name(self) -> None:
        proposal = parse_proposal(
            '{"predicates": {"greet": {"name": "", "kind": "action", '
            '"roles": {"patient": {"type": "person", "required": true}}}}, '
            '"constructions": [], "slot_paths": {}, '
            '"positives": [], "negatives": []}'
        )
        self.assertEqual(proposal["predicates"][0]["name"], "greet")

    def test_nameless_predicate_is_ignored(self) -> None:
        proposal = parse_proposal(
            '{"predicates": [{}, {"name": ""}, {"name": "greet", '
            '"kind": "action", "roles": {}}], '
            '"constructions": [], "slot_paths": {}, '
            '"positives": [], "negatives": []}'
        )
        self.assertEqual(
            [item["name"] for item in proposal["predicates"]],
            ["greet"],
        )

    def test_prompt_contains_analysis_and_observed_turn(self) -> None:
        prompt = build_proposal_prompt(
            "quelle est la capitale de la France ?",
            {"answer": {"kind": "answer", "roles": {}}},
            analysis=[
                {
                    "verb_lemma": "être",
                    "object": "la capitale",
                    "prepositions": {"de": "la France"},
                }
            ],
            observed_turn={"tool_calls": [], "answer": "Paris."},
        )
        self.assertIn("être", prompt)
        self.assertIn("la France", prompt)
        self.assertIn("Paris.", prompt)
        self.assertIn("propose un nouveau prédicat", prompt)

    def test_empty_slot_paths_is_allowed_for_static_rule(self) -> None:
        proposal = parse_proposal(
            '{"constructions": [], "slot_paths": {}, '
            '"positives": [], "negatives": []}'
        )
        self.assertEqual(proposal["slot_paths"], {})

    def test_prompt_contains_registry_and_request(self) -> None:
        class Spec:
            kind = "action"
            roles = {
                "patient": {"type": "person|phone", "required": True}
            }

        class Registry:
            predicates = {"call": Spec()}

        prompt = build_proposal_prompt(
            "appelle Josette",
            Registry(),
            [],
        )
        self.assertIn("call", prompt)
        self.assertIn("appelle Josette", prompt)
        self.assertIn("segments.0.args.patient", prompt)
        self.assertIn("uniquement avec un objet JSON", prompt)
        self.assertIn("Ne recopie jamais un prédicat existant", prompt)
        self.assertIn("Chaque phrase de `positives`", prompt)

    def test_request_proposal_calls_client_and_parses(self) -> None:
        class Client:
            def __init__(self) -> None:
                self.prompts: list[str] = []

            def complete(self, prompt: str, **kwargs):
                self.prompts.append(prompt)
                self.assert_kwargs = kwargs
                return {
                    "content": (
                        '{"constructions": [], '
                        '"slot_paths": {"segments.0.args.x": "1"}, '
                        '"positives": ["a"], "negatives": []}'
                    )
                }

        client = Client()
        proposal = request_proposal(
            client,
            "appelle Josette",
            {"call": {"kind": "action", "roles": {}}},
        )
        self.assertEqual(proposal["slot_paths"], {"segments.0.args.x": "1"})
        self.assertTrue(client.prompts)
        self.assertEqual(client.assert_kwargs["temperature"], 0.0)

    def test_request_proposal_prefers_raw_completion_for_api(self) -> None:
        class ApiClient:
            backend = "api"

            def __init__(self) -> None:
                self.raw_prompts: list[str] = []
                self.complete_called = False

            def complete(self, prompt: str, **kwargs):
                self.complete_called = True
                raise AssertionError("complete conversationnel ne doit pas servir")

            def complete_raw(self, prompt: str, **kwargs):
                self.raw_prompts.append(prompt)
                self.raw_kwargs = kwargs
                return {
                    "content": (
                        '{"constructions": [], "slot_paths": {}, '
                        '"positives": [], "negatives": []}'
                    )
                }

        client = ApiClient()
        proposal = request_proposal(
            client,
            "appelle Josette",
            {"call": {"kind": "action", "roles": {}}},
        )
        self.assertEqual(proposal["constructions"], [])
        self.assertTrue(client.raw_prompts)
        self.assertFalse(client.complete_called)
        self.assertEqual(client.raw_kwargs["temperature"], 0.0)

    def test_prompt_includes_explicit_generalization_instruction(self) -> None:
        prompt = build_proposal_prompt(
            "Explique-moi la photosynthèse.",
            {"answer": {"kind": "answer", "roles": {}}},
            instruction="Généralisation explicite d'une règle candidate.",
        )
        self.assertIn("Consigne supplémentaire", prompt)
        self.assertIn("Généralisation explicite", prompt)


if __name__ == "__main__":
    unittest.main()
