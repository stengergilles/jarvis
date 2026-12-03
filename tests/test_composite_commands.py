from __future__ import annotations

import unittest
from dataclasses import replace
from types import SimpleNamespace

from jarvis.commands import CommandService
from jarvis.composite import CompositeFrame, Segment
from jarvis.composite_memory import (
    CompositeCapture,
    CompositeMatch,
    CompositeProposal,
    CompositeRule,
    CompositeStep,
)


def _rule(status: str = "candidate") -> CompositeRule:
    frame = CompositeFrame(
        text="appelle Josette et dis-lui que je vais être en retard",
        segments=[
            Segment(kind="action", predicate="call", args={"patient": "$1"}),
            Segment(
                kind="content",
                predicate="inform",
                args={"content": "$2", "recipient": {"$ref": "segments.0.args.patient"}},
            ),
        ],
        relations=[{"type": "sequence", "source": 0, "target": 1}],
    )
    return CompositeRule(
        id=3,
        rule_key="appelle josette et dis lui que je vais etre en retard",
        status=status,
        text=frame.text,
        frame=frame,
        slot_map={
            "segments.0.args.patient": "1",
            "segments.1.args.content": "2",
        },
        constructions=("fr.call.appeler.obj.v1",),
        steps=(
            CompositeStep(
                tool="phone",
                args={"action": "call", "value": "$1"},
            ),
            CompositeStep(
                tool="phone",
                args={"action": "sms", "value": "$1", "extra": "$2"},
            ),
        ),
        source="llm",
        hit_count=2,
    )


class CompositeCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.agent = SimpleNamespace()
        self.session = SimpleNamespace(agent=self.agent)
        self.service = CommandService(self.session)

    def test_status(self) -> None:
        self.agent.composite_status = lambda: {
            "enabled": True,
            "path": "/tmp/memory.sqlite3",
            "active": 3,
            "base_constructions": 0,
            "local_constructions": 3,
            "candidate_constructions": 1,
            "deprecated_constructions": 0,
            "predicates": 6,
            "predicates_base": 6,
            "predicates_local": 0,
            "predicates_candidates": 0,
            "captures_pending": 2,
            "rules": 2,
            "candidates": 1,
            "validated": 1,
            "executable": 1,
            "rejected": 0,
        }
        result = self.service.execute("/memory status")
        self.assertEqual(result.status, "ok")
        self.assertIn("Mémoire composite: active", result.message)
        self.assertIn("actives=3", result.message)
        self.assertIn("candidates=1", result.message)
        self.assertIn("exécutables=1", result.message)
        self.assertIn("Moteur de décision: composite", result.message)

    def test_review_and_validate(self) -> None:
        candidate = _rule("candidate")
        validated = _rule("validated")
        self.agent.composite_entries = lambda **kwargs: [candidate]
        self.agent.composite_validate = lambda rule_id: validated
        review = self.service.execute("/memory composite review")
        self.assertEqual(review.status, "ok")
        self.assertIn("#3", review.message)
        validate = self.service.execute("/memory composite validate 3")
        self.assertEqual(validate.status, "ok")
        self.assertIn("Règle composite 3 validée", validate.message)
        self.assertIn("désormais", validate.message)

    def test_reject(self) -> None:
        rejected = _rule("rejected")
        self.agent.composite_reject = lambda rule_id: rejected
        result = self.service.execute("/memory composite reject 3")
        self.assertEqual(result.status, "ok")
        self.assertIn("Candidat composite 3 rejeté", result.message)

    def test_generalize_keeps_candidate(self) -> None:
        candidate = _rule("candidate")
        self.agent.composite_generalize = (
            lambda rule_id, target=None: CompositeProposal(
                True, rule=candidate
            )
        )
        result = self.service.execute("/memory composite generalize 3")
        self.assertEqual(result.status, "ok")
        self.assertIn("Candidat composite 3 préparé", result.message)
        self.assertIn("reste candidat", result.message)

    def test_generalize_with_target_forwards_phrase(self) -> None:
        candidate = _rule("candidate")
        seen: dict[str, object] = {}

        def generalize(rule_id, target=None):
            seen["rule_id"] = rule_id
            seen["target"] = target
            return CompositeProposal(True, rule=candidate)

        self.agent.composite_generalize = generalize
        result = self.service.execute(
            "/memory composite generalize 3 c'est quoi la photosynthèse"
        )
        self.assertEqual(result.status, "ok")
        self.assertEqual(seen["rule_id"], 3)
        self.assertEqual(seen["target"], "c'est quoi la photosynthèse")
        self.assertIn("c'est quoi la photosynthèse", result.message)

    def test_manual_intent_edit(self) -> None:
        candidate = replace(
            _rule("validated"),
            semantic_intent="explain",
            semantic_topic="photosynthese",
            semantic_confidence=1.0,
            semantic_source="manual",
        )
        self.agent.composite_set_semantics = (
            lambda rule_id, intent, topic: candidate
        )
        result = self.service.execute(
            "/memory composite intent 3 explain photosynthese"
        )
        self.assertEqual(result.status, "ok")
        self.assertIn("explain:photosynthese", result.message)

    def test_auto_intent_extraction(self) -> None:
        candidate = replace(
            _rule("validated"),
            semantic_intent="explain",
            semantic_topic="photosynthese",
            semantic_confidence=0.99,
            semantic_source="llm",
        )
        self.agent.composite_extract_semantics = (
            lambda rule_id: (candidate, "")
        )
        result = self.service.execute("/memory composite intent 3")
        self.assertEqual(result.status, "ok")
        self.assertIn("explain:photosynthese", result.message)
        self.assertIn("source llm", result.message)

    def test_add_negative_example(self) -> None:
        candidate = replace(
            _rule("validated"),
            semantic_intent="explain",
            semantic_topic="avion",
            semantic_confidence=1.0,
            semantic_source="manual",
            semantic_positives=("C'est quoi un avion ?",),
            semantic_negatives=("Quel est le prix d'un avion ?",),
        )
        seen: dict[str, object] = {}

        def add_example(rule_id, text, *, negative=False):
            seen.update(
                {
                    "rule_id": rule_id,
                    "text": text,
                    "negative": negative,
                }
            )
            return candidate

        self.agent.composite_add_semantic_example = add_example
        result = self.service.execute(
            "/memory composite example 2 negative "
            "Quel est le prix d'un avion ?"
        )
        self.assertEqual(result.status, "ok")
        self.assertEqual(seen["rule_id"], 2)
        self.assertTrue(seen["negative"])
        self.assertIn("négatif", result.message)

    def test_revoke(self) -> None:
        revoked = _rule("rejected")
        self.agent.composite_revoke = lambda rule_id: revoked
        result = self.service.execute("/memory composite revoke 3")
        self.assertEqual(result.status, "ok")
        self.assertIn("Règle composite 3 révoquée", result.message)

    def test_review_prepares_pending_capture(self) -> None:
        capture = CompositeCapture(
            id=5,
            rule_key="appelle josette",
            request="appelle Josette",
            status="pending",
        )
        rule = _rule("candidate")

        def captures(**kwargs):
            return [capture] if kwargs.get("status") == "pending" else []

        self.agent.composite_captures = captures
        self.agent.composite_prepare_capture = (
            lambda capture_id: CompositeProposal(True, rule=rule)
        )
        self.agent.composite_entries = lambda **kwargs: [rule]
        review = self.service.execute("/memory composite review")
        self.assertEqual(review.status, "ok")
        self.assertIn("capture #5", review.message)
        self.assertIn("candidat #3", review.message)
        self.assertIn("#3", review.message)

    def test_clear_requires_confirmation_then_clears(self) -> None:
        self.agent.composite_clear = lambda: 4
        refused = self.service.execute("/memory clear")
        self.assertEqual(refused.status, "error")
        self.assertIn("/memory clear confirm", refused.message)
        cleared = self.service.execute("/memory clear confirm")
        self.assertEqual(cleared.status, "ok")
        self.assertIn("4 règle(s)", cleared.message)

    def test_learn_command_is_gone(self) -> None:
        result = self.service.execute(
            "/memory composite learn appelle Josette"
        )
        self.assertEqual(result.status, "error")
        self.assertIn("Usage:", result.message)
        self.assertNotIn("learn", result.message)

    def test_predicates_lists_candidate_registry(self) -> None:
        entries = [
            {
                "name": "greet",
                "kind": "action",
                "roles": {"patient": {"type": "person"}},
                "status": "candidate",
            }
        ]
        self.agent.composite_predicates = (
            lambda **kwargs: entries
            if kwargs.get("status") == "candidate"
            else []
        )
        result = self.service.execute(
            "/memory composite predicates candidate"
        )
        self.assertEqual(result.status, "ok")
        self.assertIn("greet · candidate · action", result.message)
        self.assertIn("patient:person", result.message)

    def test_validate_pending_capture_prepares_then_activates(self) -> None:
        candidate = _rule("candidate")
        validated = _rule("validated")
        self.agent.composite_get = lambda rule_id: None
        self.agent.composite_prepare_capture = (
            lambda capture_id: CompositeProposal(True, rule=candidate)
        )
        self.agent.composite_validate = lambda rule_id: validated
        result = self.service.execute("/memory composite validate 7")
        self.assertEqual(result.status, "ok")
        self.assertIn("Règle composite 3 validée", result.message)

    def test_show_and_match(self) -> None:
        rule = _rule("validated")
        self.agent.composite_get = lambda rule_id: rule
        shown = self.service.execute("/memory composite show 3")
        self.assertEqual(shown.status, "ok")
        self.assertIn("Règle composite #3", shown.message)
        self.assertIn("Segments:", shown.message)
        self.assertIn("$1", shown.message)
        self.assertIn("Trajectoire: 2 étape(s)", shown.message)
        self.assertIn("phone · action=call", shown.message)

        match = CompositeMatch(
            rule=rule,
            bindings={"1": "Josette", "2": "je vais être en retard"},
        )
        self.agent.composite_match = lambda text: match
        matched = self.service.execute(
            "/memory composite match appelle Josette"
        )
        self.assertEqual(matched.status, "ok")
        self.assertIn("$1=Josette", matched.message)
        self.assertIn("$2=je vais être en retard", matched.message)


if __name__ == "__main__":
    unittest.main()
