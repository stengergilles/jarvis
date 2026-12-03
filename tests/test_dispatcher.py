from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from jarvis.composite_memory import CompositeMemory
from jarvis.config import Config
from jarvis.dispatcher import TurnDispatcher

CALL_CONSTRUCTIONS = [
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
    }
]

EXPLAIN_CONSTRUCTIONS = [
    {
        "id": "fr_answer_detail_expliquer_content_object_complement_prepositional_v1",
        "predicate": "answer_detail",
        "surface": {"lemma": "expliquer", "upos": "VERB"},
        "args": {
            "content": {
                "source": "object",
                "type": "text",
                "required": True,
            },
            "complement": {
                "source": "prepositional",
                "type": "text",
                "required": True,
                "prep": ["en"],
            },
        },
        "examples": {
            "positive": [
                "Explique-moi la photosynthèse en deux phrases."
            ],
            "negative": [],
        },
    }
]


class DispatcherTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = Config(
            memory_file=str(Path(self.tmp.name) / "memory.sqlite3"),
            audit_log=str(Path(self.tmp.name) / "audit.log"),
            history_file=str(Path(self.tmp.name) / "history"),
        )
        self.composite = CompositeMemory(self.cfg.memory_file)
        self.addCleanup(self.composite.close)

    def test_returns_composite_match_before_llm(self) -> None:
        proposal = self.composite.propose(
            "appelle Josette",
            CALL_CONSTRUCTIONS,
            slot_paths={"segments.0.args.patient": "1"},
            positives=["appelle Paul"],
            steps=[
                {
                    "tool": "phone",
                    "args": {"action": "call", "value": "$1"},
                }
            ],
        )
        self.assertTrue(proposal.ok, proposal.reason)
        assert proposal.rule is not None
        self.assertIsNotNone(self.composite.approve(proposal.rule.id))

        dispatcher = TurnDispatcher(self.cfg, composite=self.composite)
        decision = dispatcher.decide("appelle Paul")
        self.assertEqual(decision.kind, "memory")
        assert decision.memory is not None
        self.assertEqual(decision.memory.rule.id, proposal.rule.id)
        self.assertEqual(decision.memory.bindings["1"], "Paul")

    def test_unknown_turn_goes_to_llm(self) -> None:
        dispatcher = TurnDispatcher(self.cfg, composite=self.composite)
        decision = dispatcher.decide("raconte-moi une histoire")
        self.assertEqual(decision.kind, "llm")
        self.assertIsNone(decision.memory)

    def test_explanation_topic_matches_validated_answer(self) -> None:
        request = "Explique-moi la photosynthèse en deux phrases."
        answer = (
            "La photosynthèse transforme la lumière en énergie chimique."
        )
        proposal = self.composite.propose(
            request,
            EXPLAIN_CONSTRUCTIONS,
            slot_paths={},
            positives=[request],
            answer=answer,
        )
        self.assertTrue(proposal.ok, proposal.reason)
        assert proposal.rule is not None
        approved = self.composite.approve(proposal.rule.id)
        self.assertIsNotNone(approved)
        assert approved is not None
        self.composite.set_rule_semantics(
            approved.id,
            "explain",
            "photosynthèse",
            confidence=1.0,
            source="manual",
            positives=[
                "Explique-moi la photosynthèse en deux phrases.",
                "C'est quoi la photosynthèse ?",
                "Qu'est-ce que la photosynthèse ?",
                "Décris la photosynthèse.",
                "Raconte-moi la photosynthèse.",
                "La photosynthèse, c'est quoi ?",
                "Je voudrais comprendre la photosynthèse.",
            ],
            negatives=[
                "Quel est le rendement de la photosynthèse ?",
                "Où se produit la photosynthèse ?",
                "Quelle est la capitale de la France ?",
            ],
        )
        dispatcher = TurnDispatcher(self.cfg, composite=self.composite)
        for query in (
            "C'est quoi la photosynthèse ?",
            "Raconte-moi la photosynthèse.",
            "La photosynthèse, c'est quoi ?",
        ):
            decision = dispatcher.decide(query)
            self.assertEqual(decision.kind, "memory", query)
            assert decision.memory is not None
            self.assertEqual(decision.memory.rule.id, proposal.rule.id)
            self.assertEqual(decision.memory.rule.answer, answer)
        other = dispatcher.decide("C'est quoi la respiration cellulaire ?")
        self.assertEqual(other.kind, "llm")

    def test_disabled_memory_goes_to_llm(self) -> None:
        self.composite.enabled = False
        dispatcher = TurnDispatcher(self.cfg, composite=self.composite)
        decision = dispatcher.decide("appelle Paul")
        self.assertEqual(decision.kind, "llm")
        self.assertIsNone(decision.memory)

    def test_empty_text_goes_to_llm(self) -> None:
        dispatcher = TurnDispatcher(self.cfg, composite=self.composite)
        decision = dispatcher.decide("   ")
        self.assertEqual(decision.kind, "llm")
        self.assertIsNone(decision.memory)


if __name__ == "__main__":
    unittest.main()
