from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from jarvis.agent import Agent
from jarvis.capture import abstract_trajectory
from jarvis.composite_builder import CompositeBuildError
from jarvis.composite_memory import CompositeMemory
from jarvis.frame import parser_available

FRAME_READY = parser_available()


def _proposal_payload() -> dict:
    return {
        "constructions": [
            {
                "id": "fr.call.appeler.obj.v1",
                "predicate": "call",
                "surface": {"lemma": "appeler", "upos": "VERB"},
                "args": {
                    "patient": {
                        "source": "object",
                        "type": "person|phone",
                        "required": True,
                    }
                },
                "examples": {
                    "positive": ["appelle Josette"],
                    "negative": ["appelle ça un problème"],
                },
            },
            {
                "id": "fr.inform.dire.que.v1",
                "predicate": "inform",
                "surface": {"lemma": "dire", "upos": "VERB"},
                "args": {
                    "recipient": {
                        "source": "indirect_object",
                        "type": "person",
                        "required": False,
                    },
                    "content": {
                        "source": "clause",
                        "marker": ["que"],
                        "type": "clause",
                        "required": True,
                    },
                },
            },
            {
                "id": "fr.inform.prevenir.que.v1",
                "predicate": "inform",
                "surface": {"lemma": "prévenir", "upos": "VERB"},
                "args": {
                    "recipient": {
                        "source": "object",
                        "type": "person",
                        "required": True,
                    },
                    "content": {
                        "source": "clause",
                        "marker": ["que"],
                        "type": "clause",
                        "required": True,
                    },
                },
                "examples": {
                    "positive": ["prévenir Josette que je serai en retard"],
                    "negative": ["prévenir un danger"],
                },
            },
        ],
        "slot_paths": {
            "segments.0.args.patient": "1",
            "segments.1.args.content": "2",
        },
        "positives": [
            "appelle Paul et dis-lui que je serai en retard",
            "Tu peux appeler Josette et la prévenir que j'aurai un peu de retard ?",
        ],
        "negatives": ["appelle Josette"],
    }


class _FakeClient:
    backend = "remote"

    def __init__(self, content: str) -> None:
        self.content = content
        self.prompts: list[str] = []

    def complete(self, prompt: str, **kwargs):
        self.prompts.append(prompt)
        return {"content": self.content}


class _ApiFakeClient:
    backend = "api"

    def __init__(self, content: str) -> None:
        self.content = content
        self.raw_prompts: list[str] = []
        self.complete_called = False

    def complete(self, prompt: str, **kwargs):
        self.complete_called = True
        raise AssertionError("le client API doit utiliser complete_raw")

    def complete_raw(self, prompt: str, **kwargs):
        self.raw_prompts.append(prompt)
        return {"content": self.content}


@unittest.skipUnless(FRAME_READY, "spaCy fr_core_news_md absent")
class AgentCompositeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db_path = Path(self._tmp.name) / "memory.sqlite3"
        self.memory = CompositeMemory(self.db_path)
        self.addCleanup(self.memory.close)

    def _agent(self, content: str) -> tuple[Agent, _FakeClient]:
        client = _FakeClient(content)
        agent = Agent.__new__(Agent)
        agent.cfg = SimpleNamespace(max_output_tokens=256)
        agent.client = client
        agent.composite = self.memory
        return agent, client

    def test_llm_proposal_creates_candidate_without_activation(self) -> None:
        agent, client = self._agent(
            json.dumps(_proposal_payload(), ensure_ascii=False)
        )
        with patch(
            "jarvis.agent.build_composite_payload",
            side_effect=CompositeBuildError("test"),
        ):
            proposal = agent.composite_propose(
                "appelle Josette et dis-lui que je vais être en retard"
            )
        self.assertTrue(proposal.ok, proposal.reason)
        assert proposal.rule is not None
        self.assertEqual(proposal.rule.status, "candidate")
        self.assertIn(
            "appelle Josette et dis-lui que je vais être en retard",
            client.prompts[0],
        )
        status = agent.composite_status()
        self.assertEqual(status["active"], 0)
        self.assertEqual(status["candidate_constructions"], 3)
        self.assertEqual(status["candidates"], 1)

        approved = agent.composite_validate(proposal.rule.id)
        self.assertIsNotNone(approved)
        assert approved is not None
        self.assertEqual(approved.status, "validated")
        match = agent.composite_match(
            "appelle Paul et dis-lui que je serai en retard"
        )
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.bindings["1"], "Paul")
        self.assertEqual(match.bindings["2"], "je serai en retard")

    def test_api_llm_proposal_uses_raw_completion_and_stays_candidate(
        self,
    ) -> None:
        client = _ApiFakeClient(
            json.dumps(_proposal_payload(), ensure_ascii=False)
        )
        agent = Agent.__new__(Agent)
        agent.cfg = SimpleNamespace(max_output_tokens=256)
        agent.client = client
        agent.composite = self.memory
        with patch(
            "jarvis.agent.build_composite_payload",
            side_effect=CompositeBuildError("test"),
        ):
            proposal = agent.composite_propose(
                "appelle Josette et dis-lui que je vais être en retard"
            )
        self.assertTrue(proposal.ok, proposal.reason)
        assert proposal.rule is not None
        self.assertEqual(proposal.rule.status, "candidate")
        self.assertFalse(client.complete_called)
        self.assertIn(
            "appelle Josette et dis-lui que je vais être en retard",
            client.raw_prompts[0],
        )
        self.assertEqual(agent.composite_status()["active"], 0)

    def test_generalize_forces_llm_even_when_deterministic_succeeds(
        self,
    ) -> None:
        agent, _client = self._agent("{}")
        request = "appelle Josette et dis-lui que je vais être en retard"
        deterministic = agent.composite_propose(request)
        self.assertTrue(deterministic.ok, deterministic.reason)
        assert deterministic.rule is not None
        self.assertEqual(deterministic.rule.status, "candidate")
        with patch(
            "jarvis.agent.request_proposal",
            return_value=_proposal_payload(),
        ) as request_proposal:
            proposal = agent.composite_generalize(deterministic.rule.id)
        self.assertTrue(request_proposal.called)
        instruction = request_proposal.call_args.kwargs.get("instruction", "")
        self.assertIn("Généralisation explicite", instruction)
        # Le payload de test duplique une construction active et peut être
        # refusé par l'anti-ambiguïté ; l'important ici est que le chemin LLM
        # forcé soit bien appelé malgré le candidat déterministe existant.
        self.assertFalse(proposal.ok)
        self.assertIn("ambiguïté", proposal.reason)

    def test_generalize_target_creates_alias_candidate_for_paraphrase(
        self,
    ) -> None:
        agent, _client = self._agent("{}")
        answer = (
            "La photosynthèse transforme la lumière en énergie chimique."
        )
        original = agent.composite_propose(
            "Explique-moi la photosynthèse en deux phrases.",
            answer=answer,
        )
        self.assertTrue(original.ok, original.reason)
        assert original.rule is not None
        alias = agent.composite_generalize(
            original.rule.id,
            target="C'est quoi la photosynthèse ?",
        )
        self.assertTrue(alias.ok, alias.reason)
        assert alias.rule is not None
        self.assertNotEqual(alias.rule.id, original.rule.id)
        self.assertEqual(alias.rule.status, "candidate")
        self.assertEqual(alias.rule.answer, answer)
        approved = agent.composite_validate(alias.rule.id)
        self.assertIsNotNone(approved)
        match = agent.composite_match("C'est quoi la photosynthèse ?")
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.rule.answer, answer)

    def test_decris_rule_matches_learned_examples_offline(self) -> None:
        agent, _client = self._agent("{}")
        answer = (
            "La photosynthèse permet aux plantes de fabriquer des sucres."
        )
        proposal = agent.composite_propose(
            "decris la photosynthese",
            answer=answer,
        )
        self.assertTrue(proposal.ok, proposal.reason)
        assert proposal.rule is not None
        approved = self.memory.approve(proposal.rule.id)
        self.assertIsNotNone(approved)
        self.memory.set_rule_semantics(
            proposal.rule.id,
            "explain",
            "photosynthèse",
            confidence=1.0,
            source="manual",
            positives=[
                "decris la photosynthese",
                "C'est quoi la photosynthese ?",
                "Qu'est-ce que la photosynthese ?",
                "Raconte-moi la photosynthese.",
                "La photosynthese, c'est quoi ?",
            ],
            negatives=[
                "Quel est le rendement de la photosynthese ?",
                "Où se produit la photosynthese ?",
                "Quelle est la capitale de la France ?",
            ],
        )
        for query in (
            "C'est quoi la photosynthese ?",
            "Raconte-moi la photosynthese.",
            "La photosynthese, c'est quoi ?",
        ):
            match = agent.composite.match_semantic(query)
            self.assertIsNotNone(match, query)
            assert match is not None
            self.assertEqual(match.rule.id, proposal.rule.id)
            self.assertEqual(match.rule.answer, answer)
        self.assertIsNone(
            agent.composite.match_semantic(
                "C'est quoi la respiration cellulaire ?"
            )
        )
        self.assertIsNone(
            agent.composite.match_semantic(
                "Quel est le rendement de la photosynthese ?"
            )
        )

    def test_validation_collects_llm_examples_for_offline_matching(self) -> None:
        answer = (
            "La photosynthèse permet aux plantes de fabriquer des sucres."
        )
        builder, _client = self._agent("{}")
        proposal = builder.composite_propose(
            "decris la photosynthese",
            answer=answer,
        )
        self.assertTrue(proposal.ok, proposal.reason)
        assert proposal.rule is not None
        class ApiClient:
            backend = "api"
            model_hint = "test/model"
            api_key = "secret"
            calls = 0

            def complete_raw(self, prompt: str, **kwargs):
                self.calls += 1
                return {
                    "content": json.dumps(
                        {
                            "intent": "explain",
                            "topic": "photosynthèse",
                            "confidence": 0.99,
                            "positives": [
                                "decris la photosynthese",
                                "C'est quoi la photosynthese ?",
                                "Raconte-moi la photosynthese.",
                                "La photosynthese, c'est quoi ?",
                            ],
                            "negatives": [
                                "Quel est le rendement de la photosynthese ?",
                                "Où se produit la photosynthese ?",
                            ],
                        },
                        ensure_ascii=False,
                    )
                }

        client = ApiClient()
        builder.client = client
        approved = builder.composite_validate(proposal.rule.id)
        self.assertIsNotNone(approved)
        assert approved is not None
        self.assertEqual(approved.semantic_intent, "explain")
        self.assertEqual(approved.semantic_topic, "photosynthese")
        self.assertTrue(approved.semantic_positives)
        self.assertTrue(approved.semantic_negatives)
        self.assertEqual(client.calls, 1)

        # Le matching runtime est purement local : aucun nouvel appel API.
        match = self.memory.match_semantic("Raconte-moi la photosynthese.")
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.rule.id, approved.id)
        self.assertEqual(client.calls, 1)
        self.assertIsNone(
            self.memory.match_semantic(
                "Quel est le rendement de la photosynthese ?"
            )
        )

    def test_memory_intent_command_persists_examples(self) -> None:
        agent, _client = self._agent("{}")
        answer = (
            "La photosynthèse permet aux plantes de fabriquer des sucres."
        )
        proposal = agent.composite_propose(
            "decris la photosynthese",
            answer=answer,
        )
        self.assertTrue(proposal.ok, proposal.reason)
        assert proposal.rule is not None
        self.assertIsNotNone(self.memory.approve(proposal.rule.id))

        class ApiClient:
            backend = "api"
            api_key = "secret"

            def complete_raw(self, prompt: str, **kwargs):
                return {
                    "content": json.dumps(
                        {
                            "intent": "explain",
                            "topic": "photosynthèse",
                            "confidence": 0.99,
                            "positives": [
                                "decris la photosynthese",
                                "C'est quoi la photosynthese ?",
                            ],
                            "negatives": [
                                "Quel est le rendement de la photosynthese ?",
                            ],
                        },
                        ensure_ascii=False,
                    )
                }

        agent.client = ApiClient()
        updated, error = agent.composite_extract_semantics(
            proposal.rule.id
        )
        self.assertEqual(error, "")
        self.assertIsNotNone(updated)
        assert updated is not None
        self.assertTrue(updated.semantic_positives)
        self.assertTrue(updated.semantic_negatives)
        self.assertIsNotNone(
            self.memory.match_semantic("C'est quoi la photosynthese ?")
        )

    def test_avion_examples_reject_price_question(self) -> None:
        agent, _client = self._agent("{}")
        answer = "Un avion est un véhicule aérien."
        proposal = agent.composite_propose(
            "C'est quoi un avion ?",
            answer=answer,
        )
        self.assertTrue(proposal.ok, proposal.reason)
        assert proposal.rule is not None
        approved = self.memory.approve(proposal.rule.id)
        self.assertIsNotNone(approved)
        self.memory.set_rule_semantics(
            proposal.rule.id,
            "explain",
            "avion",
            confidence=1.0,
            source="manual",
            positives=[
                "Qu'est-ce qu'un avion ?",
                "Explique-moi ce qu'est un avion.",
                "Décris-moi un avion.",
                "C'est quoi un avion ?",
                "Un avion, c'est quoi ?",
                "Peux-tu me parler de l'avion ?",
            ],
            negatives=[
                "Combien de passagers peut transporter un avion ?",
                "Qui a inventé l'avion ?",
                "Comment un avion vole-t-il ?",
                "Quelle est la vitesse d'un avion ?",
            ],
        )
        self.assertIsNotNone(agent.composite.match_semantic("Décris un avion."))
        self.assertIsNone(
            agent.composite.match_semantic("Quel est le prix d'un avion ?")
        )
        self.assertIsNone(
            agent.composite.match_semantic("Combien coûte un avion ?")
        )
        # Un exemple négatif ajouté manuellement reste prioritaire.
        updated = agent.composite_add_semantic_example(
            proposal.rule.id,
            "Quel est le prix d'un avion ?",
            negative=True,
        )
        self.assertIsNotNone(updated)
        self.assertIsNone(
            agent.composite.match_semantic("Quel est le prix d'un avion ?")
        )

    def test_last_observed_trajectory_is_attached_to_candidate(self) -> None:
        observed = abstract_trajectory(
            "appelle Josette et dis-lui que je vais être en retard",
            [
                {
                    "tool": "phone",
                    "args": {"action": "call", "value": "Josette"},
                    "result_status": "ok",
                    "risk": "confirm",
                },
                {
                    "tool": "phone",
                    "args": {
                        "action": "sms",
                        "value": "Josette",
                        "extra": "je vais être en retard",
                    },
                    "result_status": "ok",
                    "risk": "confirm",
                },
            ],
        )
        self.assertIsNotNone(observed)
        assert observed is not None
        agent, _client = self._agent(
            json.dumps(_proposal_payload(), ensure_ascii=False)
        )
        proposal = agent.composite_propose(
            "appelle Josette et dis-lui que je vais être en retard",
            steps=[step.as_dict() for step in observed.steps],
        )
        self.assertTrue(proposal.ok, proposal.reason)
        assert proposal.rule is not None
        self.assertEqual(len(proposal.rule.steps), 2)
        self.assertEqual(proposal.rule.steps[0].args["value"], "$1")
        self.assertEqual(proposal.rule.steps[1].args["extra"], "$2")
        self.assertEqual(proposal.warnings, ())

    def test_pending_capture_is_prepared_deterministically_then_waits_for_validation(
        self,
    ) -> None:
        payload = {
            "predicates": [],
            "constructions": [
                {
                    "id": "fr.call.appeler.obj.v1",
                    "predicate": "call",
                    "surface": {"lemma": "appeler", "upos": "VERB"},
                    "args": {
                        "patient": {
                            "source": "object",
                            "type": "person|phone",
                            "required": True,
                        }
                    },
                }
            ],
            "slot_paths": {"segments.0.args.patient": "1"},
            "positives": ["appelle Paul"],
            "negatives": ["appelle ça un problème"],
        }
        capture = self.memory.capture_turn(
            "appelle Josette",
            steps=[
                {
                    "tool": "phone",
                    "args": {"action": "call", "value": "$1"},
                }
            ],
        )
        assert capture is not None
        agent, client = self._agent(
            json.dumps(payload, ensure_ascii=False)
        )
        proposal = agent.composite_prepare_capture(capture.id)
        self.assertIsNotNone(proposal)
        assert proposal is not None
        self.assertTrue(proposal.ok, proposal.reason)
        assert proposal.rule is not None
        self.assertEqual(proposal.rule.status, "candidate")
        self.assertEqual(client.prompts, [])
        prepared = self.memory.get_capture(capture.id)
        assert prepared is not None
        self.assertEqual(prepared.status, "prepared")
        self.assertEqual(prepared.rule_id, proposal.rule.id)
        self.assertIsNone(
            agent.composite_match("appelle Paul")
        )

    def test_direct_answer_capture_discovers_etre_construction(self) -> None:
        payload = {
            "predicates": [],
            "constructions": [
                {
                    "id": "fr.answer.etre.capitale.v1",
                    "predicate": "answer",
                    "surface": {"lemma": "être", "upos": "VERB"},
                    "args": {
                        "content": {
                            "source": "object",
                            "type": "text",
                            "required": True,
                        },
                        "lieu": {
                            "source": "prepositional",
                            "prep": ["de"],
                            "type": "text",
                            "required": True,
                        },
                    },
                }
            ],
            "slot_paths": {},
            "positives": ["Quelle est la capitale de la France ?"],
            "negatives": ["Quelle est la capitale de la Belgique ?"],
        }
        capture = self.memory.capture_turn(
            "Quelle est la capitale de la France ?",
            answer="Paris.",
        )
        assert capture is not None
        agent, _client = self._agent(
            json.dumps(payload, ensure_ascii=False)
        )
        proposal = agent.composite_prepare_capture(capture.id)
        assert proposal is not None
        self.assertTrue(proposal.ok, proposal.reason)
        assert proposal.rule is not None
        validated = agent.composite_validate(proposal.rule.id)
        self.assertIsNotNone(validated)
        match = agent.composite_match(
            "Quelle est la capitale de la France ?"
        )
        self.assertIsNotNone(match)
        # Le gabarit de connaissance générale prend le relais pour un autre
        # pays. On le retire ici pour vérifier que la règle statique apprise
        # ne s'applique pas, elle, à un autre sujet.
        self.memory.knowledge_templates = ()
        self.assertIsNone(
            agent.composite_match(
                "Quelle est la capitale de la Belgique ?"
            )
        )

    def test_invalid_llm_output_leaves_no_candidate(self) -> None:
        agent, _client = self._agent("pas un objet json")
        with patch(
            "jarvis.agent.build_composite_payload",
            side_effect=CompositeBuildError("test"),
        ):
            proposal = agent.composite_propose("appelle Josette")
        self.assertFalse(proposal.ok)
        self.assertIn("aucun objet JSON", proposal.reason)
        status = agent.composite_status()
        self.assertEqual(status["candidate_constructions"], 0)
        self.assertEqual(status["rules"], 0)

    def test_fallback_error_keeps_deterministic_builder_reason(self) -> None:
        agent, _client = self._agent("pas un objet json")
        with patch(
            "jarvis.agent.build_composite_payload",
            side_effect=CompositeBuildError("surface non couverte"),
        ):
            proposal = agent.composite_propose("appelle Josette")
        self.assertFalse(proposal.ok)
        self.assertIn("surface non couverte", proposal.reason)
        self.assertIn("aucun objet JSON", proposal.reason)

    def test_disabled_composite(self) -> None:
        agent = Agent.__new__(Agent)
        agent.composite = None
        proposal = agent.composite_propose("appelle Josette")
        self.assertFalse(proposal.ok)
        self.assertIn("indisponible", proposal.reason)
        self.assertFalse(agent.composite_status()["enabled"])


if __name__ == "__main__":
    unittest.main()
