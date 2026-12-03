from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from jarvis.frame import parser_available
from jarvis.learning import LearningHarness
from jarvis.lexicon import LexiconStore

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
class CompositeLearningTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.local_path = Path(self._tmp.name) / "local-lexicon.json"
        self.lexicon = LexiconStore(local_path=self.local_path)
        self.harness = LearningHarness(self.lexicon)

    def _learn_call_message(self):
        result = self.harness.validate(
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
        self.assertTrue(result.ok, result.reason)
        self.assertIsNotNone(result.rule)
        return result

    def test_empty_base_falls_back(self) -> None:
        attempt = self.harness.attempt(
            "appelle Josette et dis-lui que je vais être en retard"
        )
        self.assertFalse(attempt.matched)
        self.assertIn("appeler", attempt.reason)
        self.assertEqual(self.lexicon.status()["base"], 0)
        self.assertEqual(self.lexicon.status()["active"], 0)
        self.assertEqual(self.lexicon.status()["predicates"], 7)

    def test_call_and_message_learning_loop(self) -> None:
        result = self._learn_call_message()
        rule = result.rule
        assert rule is not None

        self.assertEqual(rule.frame.segments[0].args["patient"], "$1")
        self.assertEqual(rule.frame.segments[1].args["content"], "$2")
        self.assertEqual(
            rule.frame.segments[1].args["recipient"],
            {"$ref": "segments.0.args.patient"},
        )
        self.assertEqual(
            [relation["type"] for relation in rule.frame.relations],
            ["sequence", "reported_speech"],
        )

        match = self.harness.match(
            "appelle Josette et dis-lui que je vais être en retard",
            [rule],
        )
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.bindings["1"], "Josette")
        self.assertEqual(match.bindings["2"], "je vais être en retard")

        paraphrase = self.harness.match(
            "Tu peux appeler Josette et la prévenir que j'aurai un peu de retard ?",
            [rule],
        )
        self.assertIsNotNone(paraphrase)
        assert paraphrase is not None
        self.assertEqual(paraphrase.bindings["1"], "Josette")
        self.assertEqual(paraphrase.bindings["2"], "j'aurai un peu de retard")

        # Une commande plus courte ne doit pas rejouer la règle composite.
        self.assertIsNone(self.harness.match("appelle Josette", [rule]))

        # Un négatif de construction ne doit pas être absorbé par le lexique.
        self.assertIsNone(self.harness.match("prévenir un danger", [rule]))

    def test_local_lexicon_persists_and_matches_after_reload(self) -> None:
        result = self._learn_call_message()
        rule = result.rule
        assert rule is not None

        reloaded = LexiconStore(local_path=self.local_path)
        self.assertGreaterEqual(reloaded.status()["active"], 3)
        self.assertGreaterEqual(reloaded.status()["local"], 3)

        harness = LearningHarness(reloaded)
        match = harness.match(
            "appelle Paul et dis-lui que je serai en retard",
            [rule],
        )
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.bindings["1"], "Paul")
        self.assertEqual(match.bindings["2"], "je serai en retard")

    def test_rollback_deactivates_construction(self) -> None:
        result = self._learn_call_message()
        rule = result.rule
        assert rule is not None

        self.assertTrue(
            self.lexicon.deactivate("fr.inform.dire.que.v1")
        )
        self.assertIsNone(
            self.harness.match(
                "appelle Josette et dis-lui que je vais être en retard",
                [rule],
            )
        )

    def test_over_broad_construction_is_rejected_by_negative_example(self) -> None:
        result = self.harness.validate(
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
                    "examples": {
                        "negative": ["prévenir un danger"],
                    },
                }
            ],
            slot_paths={"segments.0.args.recipient": "1"},
        )
        self.assertFalse(result.ok)
        self.assertIn("négatif de construction", result.reason)
        self.assertEqual(self.lexicon.status()["active"], 0)
        self.assertEqual(self.lexicon.status()["candidates"], 0)

    def test_invalid_slot_path_rejects_candidate_before_activation(self) -> None:
        result = self.harness.validate(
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
        self.assertEqual(self.lexicon.status()["active"], 0)
        self.assertEqual(self.lexicon.status()["candidates"], 0)

    def test_ambiguous_candidate_falls_back(self) -> None:
        result = self.harness.validate(
            "appelle Josette",
            [
                {
                    "id": "fr.call.appeler.ambig.v1",
                    "predicate": "call",
                    "surface": {"lemma": "appeler"},
                    "args": {
                        "patient": {
                            "source": "object",
                            "type": "person|phone",
                            "required": True,
                        }
                    },
                },
                {
                    "id": "fr.answer.appeler.ambig.v1",
                    "predicate": "answer",
                    "surface": {"lemma": "appeler"},
                    "args": {
                        "content": {
                            "source": "object",
                            "type": "text",
                            "required": True,
                        }
                    },
                },
            ],
            slot_paths={"segments.0.args.patient": "1"},
        )
        self.assertFalse(result.ok)
        self.assertIn("ambiguïté", result.reason)
        self.assertEqual(self.lexicon.status()["active"], 0)

    def test_read_write_prev_relation(self) -> None:
        result = self.harness.validate(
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
        rule = result.rule
        assert rule is not None

        self.assertEqual(
            rule.frame.segments[1].args["content"],
            {"$prev": "segments.0.result"},
        )
        self.assertIn(
            {
                "type": "content_from_previous",
                "source": 0,
                "target": 1,
            },
            rule.frame.relations,
        )

        match = self.harness.match(
            "lis a.txt et écris le contenu dans b.txt",
            [rule],
        )
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.bindings, {"1": "a.txt", "2": "b.txt"})
        self.assertIsNone(
            self.harness.match("lis note.txt", [rule])
        )
        self.assertIsNone(
            self.harness.match("écris bonjour dans note.txt", [rule])
        )


if __name__ == "__main__":
    unittest.main()
