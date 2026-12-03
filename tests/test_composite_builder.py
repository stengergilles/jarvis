from __future__ import annotations

import unittest

from jarvis.composite import analyze_clauses
from jarvis.composite_builder import build_composite_payload
from jarvis.composite_memory import CompositeMemory
from jarvis.frame import parser_available

FRAME_READY = parser_available()


@unittest.skipUnless(FRAME_READY, "spaCy français indisponible")
class CompositeBuilderTests(unittest.TestCase):
    def _memory(self) -> CompositeMemory:
        memory = CompositeMemory(":memory:", enabled=True)
        self.addCleanup(memory.close)
        return memory

    def _propose(
        self,
        memory: CompositeMemory,
        request: str,
        steps: list[dict],
        *,
        answer: str = "",
        answer_value: str = "",
    ):
        payload = build_composite_payload(
            request,
            steps,
            answer=answer,
            answer_value=answer_value,
            predicates=memory.predicates,
            parser=memory._parser,
        )
        proposal = memory.propose(
            request,
            payload["constructions"],
            slot_paths=payload["slot_paths"],
            predicates=payload["predicates"],
            positives=payload["positives"],
            negatives=payload["negatives"],
            steps=steps,
            answer=answer,
            answer_value=answer_value,
            source="deterministic",
        )
        return payload, proposal

    def test_multi_clause_call_message_reuses_person_slot(self) -> None:
        memory = self._memory()
        request = "appelle Josette et dis-lui que je serai en retard"
        steps = [
            {
                "tool": "phone",
                "args": {"action": "call", "value": "$1"},
                "result_status": "ok",
                "risk": "confirm",
            },
            {
                "tool": "phone",
                "args": {
                    "action": "sms",
                    "value": "$1",
                    "extra": "$2",
                },
                "result_status": "ok",
                "risk": "confirm",
            },
        ]
        payload, proposal = self._propose(memory, request, steps)
        self.assertTrue(proposal.ok, proposal.reason)
        self.assertIsNotNone(proposal.rule)
        frame = proposal.rule.frame
        self.assertEqual(
            [segment.predicate for segment in frame.segments],
            ["call", "send_sms"],
        )
        self.assertEqual(
            payload["slot_paths"]["segments.0.args.patient"], "1"
        )
        self.assertEqual(
            payload["slot_paths"]["segments.1.args.content"], "2"
        )
        self.assertIsNotNone(memory.approve(proposal.rule.id))
        match = memory.match(
            "appelle Paul et dis-lui que je serai en retard"
        )
        self.assertIsNotNone(match)
        self.assertEqual(
            match.bindings,
            {"1": "Paul", "2": "je serai en retard"},
        )

    def test_multi_clause_torch_volume_uses_observed_actions(self) -> None:
        memory = self._memory()
        request = "allume la torche puis mets le volume a 50"
        steps = [
            {
                "tool": "phone",
                "args": {"action": "torch", "value": "on"},
                "result_status": "ok",
                "risk": "safe",
            },
            {
                "tool": "phone",
                "args": {"action": "volume", "value": "50"},
                "result_status": "ok",
                "risk": "safe",
            },
        ]
        payload, proposal = self._propose(memory, request, steps)
        self.assertTrue(proposal.ok, proposal.reason)
        self.assertIsNotNone(proposal.rule)
        predicates = {
            item["name"] for item in payload["predicates"]
        }
        self.assertIn("power", predicates)
        self.assertIn("set_volume", predicates)
        frame = proposal.rule.frame
        self.assertEqual(
            [segment.predicate for segment in frame.segments],
            ["power", "set_volume"],
        )
        self.assertEqual(
            frame.segments[1].args, {"level": "50"}
        )
        self.assertIsNotNone(memory.approve(proposal.rule.id))
        self.assertIsNotNone(memory.match(request))

    def test_open_url_path_slot_strips_object_label(self) -> None:
        memory = self._memory()
        request = "ouvre l'url https://example.com puis vibre 300 ms"
        steps = [
            {
                "tool": "phone",
                "args": {"action": "open_url", "value": "$1"},
                "result_status": "ok",
                "risk": "confirm",
            },
            {
                "tool": "phone",
                "args": {"action": "vibrate", "value": "300"},
                "result_status": "ok",
                "risk": "safe",
            },
        ]
        payload, proposal = self._propose(memory, request, steps)
        self.assertTrue(proposal.ok, proposal.reason)
        self.assertIsNotNone(proposal.rule)
        self.assertEqual(
            payload["slot_paths"]["segments.0.args.patient"], "1"
        )
        self.assertIsNotNone(memory.approve(proposal.rule.id))

        match = memory.match(
            "ouvre l'url https://example.org puis vibre 300 ms"
        )
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.bindings["1"], "https://example.org")
        direct = memory.match("ouvre https://example.org puis vibre 300 ms")
        self.assertIsNotNone(direct)
        assert direct is not None
        self.assertEqual(direct.bindings["1"], "https://example.org")

    def test_mixed_turn_keeps_static_answer_and_tool_clause(self) -> None:
        memory = self._memory()
        request = (
            "Quelle est la capitale de la France et donne-moi "
            "le numéro de Josette ?"
        )
        steps = [
            {
                "tool": "contacts",
                "args": {"action": "search", "query": "$1"},
                "result_status": "ok",
                "risk": "safe",
            }
        ]
        payload, proposal = self._propose(
            memory,
            request,
            steps,
            answer="La capitale de la France est Paris.",
            answer_value="Paris",
        )
        self.assertTrue(proposal.ok, proposal.reason)
        self.assertIsNotNone(proposal.rule)
        frame = proposal.rule.frame
        self.assertEqual(
            [segment.predicate for segment in frame.segments],
            ["answer_detail", "find"],
        )
        self.assertEqual(
            payload["slot_paths"]["segments.1.args.patient"], "1"
        )
        self.assertEqual(proposal.rule.answer, "La capitale de la France est Paris.")
        self.assertIsNotNone(memory.approve(proposal.rule.id))
        self.assertIsNotNone(memory.match(request))

    def test_verbless_nominal_clause_becomes_answer_segment(self) -> None:
        memory = self._memory()
        request = (
            "capitale de la france et donne moi le numero de josette"
        )
        steps = [
            {
                "tool": "contacts",
                "args": {"action": "search", "query": "$1"},
                "result_status": "ok",
                "risk": "safe",
            }
        ]
        _, proposal = self._propose(
            memory,
            request,
            steps,
            answer="La capitale de la France est Paris.",
            answer_value="Paris",
        )
        self.assertTrue(proposal.ok, proposal.reason)
        self.assertIsNotNone(proposal.rule)
        frame = proposal.rule.frame
        self.assertEqual(frame.segments[0].kind, "answer")
        self.assertEqual(frame.segments[0].predicate, "answer")
        self.assertIn("capitale", frame.segments[0].args["content"])
        self.assertEqual(frame.segments[1].predicate, "find")

    def test_unaccented_a_after_action_becomes_recipient(self) -> None:
        memory = self._memory()
        clauses = analyze_clauses(
            "envoie un sms a gilles dis lui que je serai en retard",
            parser=memory._parser,
        )
        self.assertEqual(len(clauses), 1)
        self.assertEqual(clauses[0]["object"], "un sms")
        self.assertEqual(clauses[0]["prepositions"], {"à": "gilles"})
        self.assertEqual(clauses[0]["clause"], "je serai en retard")

        clauses = analyze_clauses("il a faim", parser=memory._parser)
        self.assertEqual(len(clauses), 1)
        self.assertEqual(clauses[0]["verb_lemma"], "avoir")
        self.assertEqual(clauses[0]["object"], "faim")

    def test_sms_contact_lookup_uses_send_sms_and_prev_number(self) -> None:
        memory = self._memory()
        request = (
            "Envoie un SMS à Gilles dis-lui que je serai en retard"
        )
        steps = [
            {
                "tool": "contacts",
                "args": {"action": "search", "query": "$1"},
                "result_status": "ok",
                "risk": "safe",
            },
            {
                "tool": "phone",
                "args": {
                    "action": "sms",
                    "value": "$prev.contacts.0.numbers.0.number",
                    "extra": "$2",
                },
                "result_status": "ok",
                "risk": "confirm",
            },
        ]
        payload, proposal = self._propose(memory, request, steps)
        self.assertTrue(proposal.ok, proposal.reason)
        assert proposal.rule is not None
        frame = proposal.rule.frame
        self.assertEqual(
            [segment.predicate for segment in frame.segments],
            ["send_sms"],
        )
        self.assertEqual(
            frame.segments[0].args,
            {"recipient": "$1", "content": "$2"},
        )
        self.assertEqual(
            payload["slot_paths"]["segments.0.args.recipient"], "1"
        )
        self.assertEqual(
            payload["slot_paths"]["segments.0.args.content"], "2"
        )
        self.assertEqual(
            proposal.rule.steps[0].args["query"], "$1"
        )
        self.assertEqual(
            proposal.rule.steps[1].args["value"],
            "$prev.contacts.0.numbers.0.number",
        )
        self.assertIsNotNone(memory.approve(proposal.rule.id))
        match = memory.match(
            "Envoie un SMS à Paul dis-lui que je serai en retard"
        )
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(
            match.bindings,
            {"1": "Paul", "2": "je serai en retard"},
        )

    def test_sms_implicit_clause_without_que(self) -> None:
        memory = self._memory()
        request = "Envoie un SMS à Gilles dis-lui je serai en retard"
        steps = [
            {
                "tool": "contacts",
                "args": {"action": "search", "query": "$1"},
                "result_status": "ok",
                "risk": "safe",
            },
            {
                "tool": "phone",
                "args": {
                    "action": "sms",
                    "value": "$prev.contacts.0.numbers.0.number",
                    "extra": "$2",
                },
                "result_status": "ok",
                "risk": "confirm",
            },
        ]
        payload, proposal = self._propose(memory, request, steps)
        self.assertTrue(proposal.ok, proposal.reason)
        assert proposal.rule is not None
        self.assertEqual(
            proposal.rule.frame.segments[0].args,
            {"recipient": "$1", "content": "$2"},
        )
        self.assertEqual(
            payload["slot_paths"]["segments.0.args.content"], "2"
        )
        self.assertIsNotNone(memory.approve(proposal.rule.id))
        match = memory.match(
            "Envoie un SMS à Paul dis-lui je serai en retard"
        )
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(
            match.bindings,
            {"1": "Paul", "2": "je serai en retard"},
        )

    def test_sms_colon_content_becomes_clause(self) -> None:
        memory = self._memory()
        request = "Envoie un SMS à Gilles: je serai en retard"
        steps = [
            {
                "tool": "contacts",
                "args": {"action": "search", "query": "$1"},
                "result_status": "ok",
                "risk": "safe",
            },
            {
                "tool": "phone",
                "args": {
                    "action": "sms",
                    "value": "$prev.contacts.0.numbers.0.number",
                    "extra": "$2",
                },
                "result_status": "ok",
                "risk": "confirm",
            },
        ]
        payload, proposal = self._propose(memory, request, steps)
        self.assertTrue(proposal.ok, proposal.reason)
        assert proposal.rule is not None
        self.assertEqual(
            proposal.rule.frame.segments[0].args,
            {"recipient": "$1", "content": "$2"},
        )
        self.assertEqual(
            payload["slot_paths"]["segments.0.args.content"], "2"
        )

    def test_sms_disant_content_uses_object_slot(self) -> None:
        memory = self._memory()
        request = "Envoie un SMS à Gilles disant bonjour"
        steps = [
            {
                "tool": "contacts",
                "args": {"action": "search", "query": "$1"},
                "result_status": "ok",
                "risk": "safe",
            },
            {
                "tool": "phone",
                "args": {
                    "action": "sms",
                    "value": "$prev.contacts.0.numbers.0.number",
                    "extra": "$2",
                },
                "result_status": "ok",
                "risk": "confirm",
            },
        ]
        _payload, proposal = self._propose(memory, request, steps)
        self.assertTrue(proposal.ok, proposal.reason)
        assert proposal.rule is not None
        self.assertEqual(
            [segment.predicate for segment in proposal.rule.frame.segments],
            ["send_sms"],
        )
        self.assertIsNotNone(memory.approve(proposal.rule.id))
        match = memory.match("Envoie un SMS à Paul disant bonjour")
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(
            match.bindings,
            {"1": "Paul", "2": "bonjour"},
        )

    def test_static_answer_with_topic_rejects_other_topic(self) -> None:
        memory = self._memory()
        request = "Quelle est la capitale de la France ?"
        _, proposal = self._propose(
            memory,
            request,
            [],
            answer="La capitale de la France est Paris.",
            answer_value="Paris",
        )
        self.assertTrue(proposal.ok, proposal.reason)
        self.assertIsNotNone(proposal.rule)
        self.assertIsNotNone(memory.approve(proposal.rule.id))
        self.assertIsNotNone(memory.match(request))
        # Le gabarit de connaissance générale est prioritaire pour une autre
        # capitale ; on le désactive pour isoler la règle statique.
        memory.knowledge_templates = ()
        self.assertIsNone(
            memory.match("Quelle est la capitale de la Belgique ?")
        )


if __name__ == "__main__":
    unittest.main()
