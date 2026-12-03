from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jarvis.composite_memory import CompositeMemory
from jarvis.frame import parser_available

FRAME_READY = parser_available()


def call_message_constructions() -> list[dict]:
    return [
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
    ]


def read_write_constructions() -> list[dict]:
    return [
        {
            "id": "fr.read.lire.obj.v1",
            "predicate": "read",
            "surface": {"lemma": "lire", "upos": "VERB"},
            "args": {
                "path": {
                    "source": "object",
                    "type": "path",
                    "required": True,
                }
            },
        },
        {
            "id": "fr.write.ecrire.dans.v1",
            "predicate": "write",
            "surface": {"lemma": "écrire", "upos": "VERB"},
            "args": {
                "content": {
                    "source": "object",
                    "type": "text|clause",
                    "required": True,
                },
                "path": {
                    "source": "prepositional",
                    "prep": ["dans"],
                    "type": "path",
                    "required": True,
                },
            },
        },
    ]


@unittest.skipUnless(FRAME_READY, "spaCy fr_core_news_md absent")
class CompositeMemoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db_path = Path(self._tmp.name) / "memory.sqlite3"

    def _memory(self) -> CompositeMemory:
        memory = CompositeMemory(self.db_path)
        self.addCleanup(memory.close)
        return memory

    def _propose_call_message(
        self, memory: CompositeMemory, *, expect_ok: bool = True
    ):
        result = memory.propose(
            "appelle Josette et dis-lui que je vais être en retard",
            call_message_constructions(),
            slot_paths={
                "segments.0.args.patient": "1",
                "segments.1.args.content": "2",
            },
            positives=[
                "appelle Paul et dis-lui que je serai en retard",
                "Tu peux appeler Josette et la prévenir que j'aurai un peu de retard ?",
            ],
            negatives=["appelle Josette", "appelle Josette avec moi"],
        )
        if expect_ok:
            self.assertTrue(result.ok, result.reason)
            self.assertIsNotNone(result.rule)
        return result

    def test_candidate_requires_approval_then_persists(self) -> None:
        memory = self._memory()
        result = self._propose_call_message(memory)
        rule = result.rule
        assert rule is not None

        self.assertEqual(rule.status, "candidate")
        status = memory.status()
        self.assertEqual(status["active"], 0)
        self.assertEqual(status["local_constructions"], 0)
        self.assertEqual(status["candidate_constructions"], 3)
        self.assertEqual(status["candidates"], 1)
        self.assertEqual(status["validated"], 0)
        self.assertIsNone(
            memory.match(
                "appelle Josette et dis-lui que je vais être en retard"
            )
        )

        approved = memory.approve(rule.id)
        self.assertIsNotNone(approved)
        assert approved is not None
        self.assertEqual(approved.status, "validated")
        self.assertEqual(memory.status()["active"], 3)
        self.assertEqual(memory.status()["candidate_constructions"], 0)

        match = memory.match(
            "appelle Josette et dis-lui que je vais être en retard"
        )
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.bindings["1"], "Josette")
        self.assertEqual(match.bindings["2"], "je vais être en retard")
        self.assertEqual(match.rule.id, rule.id)
        self.assertEqual(match.rule.hit_count, 0)

        paraphrase = memory.match(
            "Tu peux appeler Josette et la prévenir que j'aurai un peu de retard ?"
        )
        self.assertIsNotNone(paraphrase)
        assert paraphrase is not None
        self.assertEqual(paraphrase.bindings["1"], "Josette")
        self.assertEqual(paraphrase.bindings["2"], "j'aurai un peu de retard")

        memory.close()
        reloaded = CompositeMemory(self.db_path)
        self.addCleanup(reloaded.close)
        self.assertEqual(reloaded.status()["validated"], 1)
        self.assertEqual(reloaded.status()["active"], 3)
        reloaded_match = reloaded.match(
            "appelle Paul et dis-lui que je serai en retard"
        )
        self.assertIsNotNone(reloaded_match)
        assert reloaded_match is not None
        self.assertEqual(reloaded_match.bindings["1"], "Paul")
        self.assertEqual(reloaded_match.bindings["2"], "je serai en retard")

        snapshot = reloaded.snapshot()
        self.assertEqual(snapshot["version"], 1)
        self.assertEqual(len(snapshot["constructions"]), 3)
        self.assertEqual(len(snapshot["rules"]), 1)
        json.dumps(snapshot, ensure_ascii=False)

    def test_reject_removes_candidate_constructions_and_rule(self) -> None:
        memory = self._memory()
        result = self._propose_call_message(memory)
        rule = result.rule
        assert rule is not None

        rejected = memory.reject(rule.id)
        self.assertIsNotNone(rejected)
        assert rejected is not None
        self.assertEqual(rejected.status, "rejected")
        status = memory.status()
        self.assertEqual(status["active"], 0)
        self.assertEqual(status["candidate_constructions"], 0)
        self.assertEqual(status["candidates"], 0)
        self.assertEqual(status["rejected"], 1)
        self.assertIsNone(
            memory.match(
                "appelle Josette et dis-lui que je vais être en retard"
            )
        )

    def test_validated_conflict_is_explicit(self) -> None:
        memory = self._memory()
        first = self._propose_call_message(memory)
        assert first.rule is not None
        self.assertIsNotNone(memory.approve(first.rule.id))

        second = self._propose_call_message(memory, expect_ok=False)
        self.assertFalse(second.ok)
        self.assertIn("déjà validée", second.reason)
        status = memory.status()
        self.assertEqual(status["validated"], 1)
        self.assertEqual(status["candidates"], 0)
        self.assertEqual(status["candidate_constructions"], 0)
        self.assertEqual(status["active"], 3)

    def test_over_broad_candidate_leaves_no_trace(self) -> None:
        memory = self._memory()
        result = memory.propose(
            "prévenir Josette que je serai en retard",
            [
                {
                    "id": "fr.inform.prevenir.bad.v1",
                    "predicate": "inform",
                    "surface": {"lemma": "prévenir", "upos": "VERB"},
                    "args": {
                        "recipient": {
                            "source": "object",
                            "type": "text",
                            "required": True,
                        },
                        "content": {
                            "source": "clause",
                            "marker": ["que"],
                            "type": "clause",
                            "required": False,
                        },
                    },
                    "examples": {"negative": ["prévenir Josette"]},
                }
            ],
            slot_paths={"segments.0.args.recipient": "1"},
        )
        self.assertFalse(result.ok)
        self.assertIn("négatif de construction", result.reason)
        status = memory.status()
        self.assertEqual(status["active"], 0)
        self.assertEqual(status["candidate_constructions"], 0)
        self.assertEqual(status["rules"], 0)

    def test_invalid_slot_path_leaves_no_trace(self) -> None:
        memory = self._memory()
        result = memory.propose(
            "appelle Josette",
            [
                {
                    "id": "fr.call.appeler.slot.v1",
                    "predicate": "call",
                    "surface": {"lemma": "appeler"},
                    "args": {
                        "patient": {
                            "source": "object",
                            "type": "person|phone",
                            "required": True,
                        }
                    },
                }
            ],
            slot_paths={"segments.0.args.inconnu": "1"},
        )
        self.assertFalse(result.ok)
        self.assertIn("slots invalides", result.reason)
        status = memory.status()
        self.assertEqual(status["active"], 0)
        self.assertEqual(status["candidate_constructions"], 0)
        self.assertEqual(status["rules"], 0)

    def test_read_write_prev_rule(self) -> None:
        memory = self._memory()
        result = memory.propose(
            "lis note.txt et écris le contenu dans copie.txt",
            read_write_constructions(),
            slot_paths={
                "segments.0.args.path": "1",
                "segments.1.args.path": "2",
            },
            positives=["lis a.txt et écris le contenu dans b.txt"],
            negatives=["écris bonjour dans note.txt"],
        )
        self.assertTrue(result.ok, result.reason)
        assert result.rule is not None
        approved = memory.approve(result.rule.id)
        assert approved is not None
        self.assertEqual(approved.status, "validated")
        self.assertEqual(
            approved.frame.segments[1].args["content"],
            {"$prev": "segments.0.result"},
        )

        match = memory.match("lis a.txt et écris le contenu dans b.txt")
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.bindings, {"1": "a.txt", "2": "b.txt"})
        self.assertIsNone(memory.match("lis note.txt"))
        self.assertIsNone(memory.match("écris bonjour dans note.txt"))

    def test_deactivation_rolls_back_matching(self) -> None:
        memory = self._memory()
        result = self._propose_call_message(memory)
        assert result.rule is not None
        self.assertIsNotNone(memory.approve(result.rule.id))

        self.assertTrue(memory.deactivate("fr.inform.dire.que.v1"))
        self.assertIsNone(
            memory.match(
                "appelle Josette et dis-lui que je vais être en retard"
            )
        )
        self.assertEqual(memory.status()["deprecated_constructions"], 1)

    def test_rule_can_reuse_active_constructions_and_ambiguity_falls_back(
        self,
    ) -> None:
        memory = self._memory()
        first = self._propose_call_message(memory)
        assert first.rule is not None
        self.assertIsNotNone(memory.approve(first.rule.id))

        second = memory.propose(
            "appelle Paul et dis-lui que je serai en retard",
            call_message_constructions(),
            slot_paths={
                "segments.0.args.patient": "1",
                "segments.1.args.content": "2",
            },
            positives=["appelle Marie et dis-lui que je serai en retard"],
            negatives=["appelle Paul"],
        )
        self.assertTrue(second.ok, second.reason)
        assert second.rule is not None
        self.assertEqual(second.rule.constructions, ())
        self.assertIsNotNone(memory.approve(second.rule.id))
        self.assertEqual(memory.status()["validated"], 2)

        # Deux règles validées couvrent la même requête : le moteur ne
        # choisit pas silencieusement, il retombe en arrière-plan.
        self.assertIsNone(
            memory.match("appelle Marie et dis-lui que je serai en retard")
        )

    def test_shared_candidate_constructions_survive_reject_and_approve(
        self,
    ) -> None:
        memory = self._memory()
        first = self._propose_call_message(memory)
        assert first.rule is not None
        second = memory.propose(
            "appelle Paul et dis-lui que je serai en retard",
            call_message_constructions(),
            slot_paths={
                "segments.0.args.patient": "1",
                "segments.1.args.content": "2",
            },
            positives=["appelle Marie et dis-lui que je serai en retard"],
            negatives=["appelle Paul"],
        )
        self.assertTrue(second.ok, second.reason)
        assert second.rule is not None
        self.assertEqual(memory.status()["candidate_constructions"], 3)

        rejected = memory.reject(first.rule.id)
        self.assertIsNotNone(rejected)
        # Les constructions sont encore référencées par la seconde règle.
        self.assertEqual(memory.status()["candidate_constructions"], 3)
        self.assertEqual(memory.status()["candidates"], 1)

        approved = memory.approve(second.rule.id)
        self.assertIsNotNone(approved)
        assert approved is not None
        self.assertEqual(approved.status, "validated")
        self.assertEqual(memory.status()["active"], 3)
        self.assertEqual(memory.status()["candidate_constructions"], 0)

    def test_clear_removes_local_overlay_and_rules(self) -> None:
        memory = self._memory()
        result = self._propose_call_message(memory)
        assert result.rule is not None
        self.assertIsNotNone(memory.approve(result.rule.id))
        self.assertEqual(memory.clear(), 1)
        status = memory.status()
        self.assertEqual(status["active"], 0)
        self.assertEqual(status["local_constructions"], 0)
        self.assertEqual(status["rules"], 0)
        self.assertIsNone(
            memory.match(
                "appelle Josette et dis-lui que je vais être en retard"
            )
        )

    def test_static_rule_without_slots(self) -> None:
        memory = self._memory()
        result = memory.propose(
            "appelle Josette",
            [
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
            slot_paths={},
        )
        self.assertTrue(result.ok, result.reason)
        assert result.rule is not None
        self.assertEqual(result.rule.slot_map, {})
        approved = memory.approve(result.rule.id)
        self.assertIsNotNone(approved)
        match = memory.match("appelle Josette")
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.bindings, {})
        self.assertIsNone(memory.match("appelle Paul"))

    def test_lexicon_only_candidate_warns_without_trajectory(self) -> None:
        result = self._propose_call_message(self._memory())
        self.assertEqual(len(result.warnings), 1)
        self.assertIn("aucune trajectoire", result.warnings[0])

    def test_lexicon_only_rule_does_not_load_extractor(self) -> None:
        memory = self._memory()
        result = self._propose_call_message(memory)
        assert result.rule is not None
        self.assertIsNotNone(memory.approve(result.rule.id))
        with mock.patch(
            "jarvis.composite_memory.CompositeFrameExtractor"
        ) as extractor:
            match, ambiguous = memory.match_decision(
                "appelle Josette", executable_only=True
            )
        self.assertIsNone(match)
        self.assertFalse(ambiguous)
        extractor.assert_not_called()

    def test_trajectory_is_stored_and_reloaded(self) -> None:
        memory = self._memory()
        result = memory.propose(
            "appelle Josette et dis-lui que je vais être en retard",
            call_message_constructions(),
            slot_paths={
                "segments.0.args.patient": "1",
                "segments.1.args.content": "2",
            },
            steps=[
                {
                    "tool": "phone",
                    "args": {"action": "call", "value": "$1"},
                },
                {
                    "tool": "phone",
                    "args": {
                        "action": "sms",
                        "value": "$1",
                        "extra": "$2",
                    },
                },
            ],
        )
        self.assertTrue(result.ok, result.reason)
        assert result.rule is not None
        self.assertEqual(len(result.rule.steps), 2)
        self.assertEqual(result.rule.steps[0].args["value"], "$1")
        self.assertEqual(result.rule.steps[1].args["extra"], "$2")
        self.assertEqual(result.warnings, ())
        self.assertIsNotNone(memory.approve(result.rule.id))
        memory.close()

        reopened = self._memory()
        match = reopened.match(
            "appelle Josette et dis-lui que je vais être en retard"
        )
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(len(match.rule.steps), 2)
        self.assertEqual(match.rule.steps[1].tool, "phone")
        self.assertEqual(match.rule.steps[1].args["extra"], "$2")

    def test_trajectory_slots_are_remapped_to_frame_slots(self) -> None:
        memory = self._memory()
        result = memory.propose(
            "appelle Josette et dis-lui que je vais être en retard",
            call_message_constructions(),
            slot_paths={
                "segments.0.args.patient": "10",
                "segments.1.args.content": "20",
            },
            steps=[
                {
                    "tool": "phone",
                    "args": {"action": "call", "value": "$1"},
                },
                {
                    "tool": "phone",
                    "args": {
                        "action": "sms",
                        "value": "$1",
                        "extra": "$2",
                    },
                },
            ],
            step_bindings={
                "1": "Josette",
                "2": "je vais être en retard",
            },
        )
        self.assertTrue(result.ok, result.reason)
        assert result.rule is not None
        self.assertEqual(result.rule.steps[0].args["value"], "$10")
        self.assertEqual(result.rule.steps[1].args["extra"], "$20")
        self.assertIsNotNone(memory.approve(result.rule.id))
        match = memory.match(
            "appelle Paul et dis-lui que je serai en retard"
        )
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.bindings["10"], "Paul")
        self.assertEqual(match.bindings["20"], "je serai en retard")

    def test_trajectory_with_value_outside_question_is_kept_in_full_mode(
        self,
    ) -> None:
        memory = self._memory()
        result = memory.propose(
            "appelle Josette et dis-lui que je vais être en retard",
            call_message_constructions(),
            slot_paths={
                "segments.0.args.patient": "1",
                "segments.1.args.content": "2",
            },
            steps=[
                {
                    "tool": "phone",
                    "args": {"action": "call", "value": "$1"},
                }
            ],
            step_bindings={"1": "un numéro résolu hors question"},
        )
        self.assertTrue(result.ok, result.reason)
        assert result.rule is not None
        self.assertEqual(
            result.rule.steps[0].args["value"],
            "un numéro résolu hors question",
        )
        self.assertEqual(memory.status()["rules"], 1)

    def test_new_predicate_is_candidate_until_rule_approval(self) -> None:
        memory = self._memory()
        result = memory.propose(
            "salue Josette",
            [
                {
                    "id": "fr.greet.saluer.obj.v1",
                    "predicate": "greet",
                    "surface": {"lemma": "saluer", "upos": "VERB"},
                    "args": {
                        "patient": {
                            "source": "object",
                            "type": "person",
                            "required": True,
                        }
                    },
                }
            ],
            slot_paths={"segments.0.args.patient": "1"},
            predicates=[
                {
                    "name": "greet",
                    "kind": "action",
                    "roles": {
                        "patient": {"type": "person", "required": True}
                    },
                }
            ],
            positives=["salue Paul"],
            negatives=["bonjour"],
        )
        self.assertTrue(result.ok, result.reason)
        self.assertIn("greet", result.predicate_names)
        status = memory.status()
        self.assertEqual(status["predicates_candidates"], 1)
        self.assertEqual(status["predicates_local"], 0)
        self.assertIsNone(memory.match("salue Paul"))

        assert result.rule is not None
        self.assertIsNotNone(memory.approve(result.rule.id))
        status = memory.status()
        self.assertEqual(status["predicates_candidates"], 0)
        self.assertEqual(status["predicates_local"], 1)
        match = memory.match("salue Paul")
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.bindings["1"], "Paul")

    def test_redundant_base_predicate_is_reused_not_redeclared(self) -> None:
        memory = self._memory()
        result = memory.propose(
            "appelle Josette",
            call_message_constructions()[:1],
            slot_paths={"segments.0.args.patient": "1"},
            predicates=[
                {
                    "name": "call",
                    "kind": "action",
                    "roles": {
                        "patient": {"type": "person", "required": True},
                        "phone": {"type": "object", "required": False},
                    },
                }
            ],
            positives=["appelle Paul"],
            negatives=["appelle ça un problème"],
            steps=[
                {
                    "tool": "phone",
                    "args": {"action": "call", "value": "$1"},
                }
            ],
        )
        self.assertTrue(result.ok, result.reason)
        self.assertNotIn("call", result.predicate_names)
        self.assertEqual(memory.status()["predicates_candidates"], 0)
        assert result.rule is not None
        self.assertIsNotNone(memory.approve(result.rule.id))
        match = memory.match("appelle Paul")
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.bindings["1"], "Paul")

    def test_predicate_is_inferred_from_new_construction(self) -> None:
        memory = self._memory()
        result = memory.propose(
            "range le fichier rapport.txt dans le dossier archives",
            [
                {
                    "id": "fr.move.ranger.obj.v1",
                    "predicate": "move",
                    "surface": {"lemma": "ranger", "upos": "VERB"},
                    "args": {
                        "patient": {
                            "source": "object",
                            "type": "text",
                            "required": True,
                        },
                        "destination": {
                            "source": "prepositional",
                            "prep": ["dans"],
                            "type": "text",
                            "required": True,
                        },
                    },
                }
            ],
            slot_paths={
                "segments.0.args.patient": "1",
                "segments.0.args.destination": "2",
            },
            positives=[
                "range le fichier notes.txt dans le dossier archives"
            ],
            steps=[
                {
                    "tool": "files",
                    "args": {
                        "action": "move",
                        "source": "$1",
                        "destination": "$2",
                    },
                }
            ],
        )
        self.assertTrue(result.ok, result.reason)
        self.assertIn("move", result.predicate_names)
        self.assertEqual(memory.status()["predicates_candidates"], 1)
        assert result.rule is not None
        self.assertIsNotNone(memory.approve(result.rule.id))
        self.assertEqual(memory.status()["predicates_local"], 1)
        match = memory.match(
            "range le fichier notes.txt dans le dossier archives"
        )
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.bindings["1"], "le fichier notes.txt")

    def test_capture_turn_is_pending_and_inactive(self) -> None:
        memory = self._memory()
        capture = memory.capture_turn(
            "appelle Josette",
            steps=[
                {
                    "tool": "phone",
                    "args": {"action": "call", "value": "$1"},
                }
            ],
            source="llm",
        )
        self.assertIsNotNone(capture)
        assert capture is not None
        self.assertEqual(capture.status, "pending")
        self.assertEqual(capture.steps[0].tool, "phone")
        self.assertEqual(memory.status()["captures_pending"], 1)
        self.assertEqual(memory.status()["candidates"], 0)
        self.assertIsNone(memory.match("appelle Josette"))

    def test_rejected_candidate_allows_a_fresh_capture(self) -> None:
        memory = self._memory()
        capture = memory.capture_turn(
            "appelle Josette",
            steps=[
                {
                    "tool": "phone",
                    "args": {"action": "call", "value": "$1"},
                }
            ],
        )
        assert capture is not None
        result = memory.propose(
            "appelle Josette",
            call_message_constructions()[:1],
            slot_paths={"segments.0.args.patient": "1"},
            positives=["appelle Paul"],
            negatives=["appelle ça un problème"],
            steps=[
                {
                    "tool": "phone",
                    "args": {"action": "call", "value": "$1"},
                }
            ],
        )
        self.assertTrue(result.ok, result.reason)
        assert result.rule is not None
        prepared = memory.mark_capture_prepared(
            capture.id, result.rule.id
        )
        assert prepared is not None
        self.assertEqual(prepared.status, "prepared")
        self.assertIsNotNone(memory.capture_turn("appelle Josette"))

        rejected = memory.reject(result.rule.id)
        self.assertIsNotNone(rejected)
        old = memory.get_capture(capture.id)
        assert old is not None
        self.assertEqual(old.status, "rejected")
        fresh = memory.capture_turn(
            "appelle Josette",
            steps=[
                {
                    "tool": "phone",
                    "args": {"action": "call", "value": "$1"},
                }
            ],
        )
        assert fresh is not None
        self.assertNotEqual(fresh.id, capture.id)
        self.assertEqual(fresh.status, "pending")


if __name__ == "__main__":
    unittest.main()
