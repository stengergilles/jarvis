from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from jarvis.agent import Agent
from jarvis.capture import abstract_trajectory, result_value_paths
from jarvis.composite_memory import CompositeMemory
from jarvis.config import Config
from jarvis.env import EnvInfo
from jarvis.safety import CONFIRM, DENIED, SAFE, Safety
from jarvis.tools import Tool, ToolRegistry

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

OPEN_URL_CONSTRUCTIONS = [
    {
        "id": "fr.action_open_url.ouvrir.obj.v1",
        "predicate": "action_open_url",
        "surface": {"lemma": "ouvrir", "upos": "VERB"},
        "args": {
            "patient": {
                "source": "object",
                "type": "path",
                "required": True,
            }
        },
    }
]

OPEN_URL_PREDICATES = [
    {
        "name": "action_open_url",
        "kind": "action",
        "roles": {"patient": {"type": "path", "required": True}},
    }
]

TORCH_CONSTRUCTIONS = [
    {
        "id": "fr.power.allumer.obj.v1",
        "predicate": "power",
        "surface": {"lemma": "allumer", "upos": "VERB"},
        "args": {
            "patient": {
                "source": "object",
                "type": "text",
                "required": True,
            }
        },
    },
    {
        "id": "fr.power.mettre.obj.v1",
        "predicate": "power",
        "surface": {"lemma": "mettre", "upos": "VERB"},
        "args": {
            "patient": {
                "source": "object",
                "type": "text",
                "required": True,
            }
        },
    },
]


class _NoLlmClient:
    def prepare_turn(self):
        return {}

    def complete(self, *args, **kwargs):
        raise AssertionError("le LLM ne doit pas être appelé")


class _MixedTurnClient:
    """Deux rounds : outil contacts, puis réponse mixte."""

    backend = "local"
    base_url = "http://local.test"
    model_hint = "fake"

    def __init__(self) -> None:
        self.calls = 0

    def prepare_turn(self):
        return {}

    def apply_template(self, messages, tools, enable_thinking=False):
        return "prompt"

    def tokenize(self, text):
        return 10

    def props(self):
        return {}

    def complete(self, *args, **kwargs):
        self.calls += 1
        if self.calls == 1:
            call = {
                "tool_calls": [
                    {
                        "function": {
                            "name": "contacts",
                            "arguments": {
                                "action": "search",
                                "query": "josette",
                            },
                        }
                    }
                ]
            }
            return {"content": json.dumps(call), "timings": {}}
        return {
            "content": (
                "La capitale de la France est Paris. "
                "Le numéro de Josette est 0611223344."
            ),
            "timings": {},
        }


class _PhoneTurnClient:
    """Un appel phone observé, puis une réponse finale."""

    backend = "local"
    base_url = "http://local.test"
    model_hint = "fake"

    def __init__(self) -> None:
        self.calls = 0

    def prepare_turn(self):
        return {}

    def apply_template(self, messages, tools, enable_thinking=False):
        return "prompt"

    def tokenize(self, text):
        return 10

    def props(self):
        return {}

    def complete(self, *args, **kwargs):
        self.calls += 1
        if self.calls == 1:
            call = {
                "tool_calls": [
                    {
                        "id": "call_phone",
                        "function": {
                            "name": "phone",
                            "arguments": {
                                "action": "call",
                                "value": "Josette",
                            },
                        },
                    }
                ]
            }
            return {"content": json.dumps(call), "timings": {}}
        return {"content": "Action exécutée.", "timings": {}}


class _SmsTurnClient:
    """Résolution du contact puis envoi SMS, avant la réponse finale."""

    backend = "local"
    base_url = "http://local.test"
    model_hint = "fake"

    def __init__(self) -> None:
        self.calls = 0

    def prepare_turn(self):
        return {}

    def apply_template(self, messages, tools, enable_thinking=False):
        return "prompt"

    def tokenize(self, text):
        return 10

    def props(self):
        return {}

    def complete(self, *args, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return {
                "content": json.dumps(
                    {
                        "tool_calls": [
                            {
                                "id": "call_contacts",
                                "function": {
                                    "name": "contacts",
                                    "arguments": {
                                        "action": "search",
                                        "query": "Gilles",
                                    },
                                },
                            }
                        ]
                    }
                ),
                "timings": {},
            }
        if self.calls == 2:
            return {
                "content": json.dumps(
                    {
                        "tool_calls": [
                            {
                                "id": "call_sms",
                                "function": {
                                    "name": "phone",
                                    "arguments": {
                                        "action": "sms",
                                        "value": "+33612345678",
                                        "extra": "je serai en retard",
                                    },
                                },
                            }
                        ]
                    }
                ),
                "timings": {},
            }
        return {"content": "SMS envoyé.", "timings": {}}


class _FailingTurnClient:
    """Un appel outil en erreur, puis une réponse finale mixte."""

    backend = "local"
    base_url = "http://local.test"
    model_hint = "fake"

    def __init__(self) -> None:
        self.calls = 0

    def prepare_turn(self):
        return {}

    def apply_template(self, messages, tools, enable_thinking=False):
        return "prompt"

    def tokenize(self, text):
        return 10

    def props(self):
        return {}

    def complete(self, *args, **kwargs):
        self.calls += 1
        if self.calls == 1:
            call = {
                "tool_calls": [
                    {
                        "id": "call_phone",
                        "function": {
                            "name": "phone",
                            "arguments": {
                                "action": "call",
                                "value": "Josette",
                            },
                        },
                    }
                ]
            }
            return {"content": json.dumps(call), "timings": {}}
        return {
            "content": (
                "Je n'ai pas pu appeler Josette. "
                "La capitale de la France est Paris."
            ),
            "timings": {},
        }


class _DirectAnswerClient:
    """Réponse LLM directe, sans appel d'outil."""

    backend = "local"
    base_url = "http://local.test"
    model_hint = "fake"

    def prepare_turn(self):
        return {}

    def apply_template(self, messages, tools, enable_thinking=False):
        return "prompt"

    def tokenize(self, text):
        return 10

    def props(self):
        return {}

    def complete(self, *args, **kwargs):
        return {"content": "Paris.", "timings": {}}


class _Tool:
    def __init__(self, outcome: str = "ok") -> None:
        self.calls: list[dict] = []
        self.outcome = outcome

    def execute(self, args):
        self.calls.append(dict(args))
        return {"outcome": self.outcome, "done": True}

    def tool(self, risk=CONFIRM) -> Tool:
        return Tool(
            name="phone",
            description="outil de test",
            parameters={"type": "object", "properties": {}},
            risk=lambda _args: (risk, "test"),
            execute=self.execute,
        )


class MemoryAgentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = Config(
            memory_file=str(Path(self.tmp.name) / "memory.sqlite3"),
            audit_log=str(Path(self.tmp.name) / "audit.log"),
            history_file=str(Path(self.tmp.name) / "history"),
            file_roots=[self.tmp.name],
            response_verification=False,
            memory_capture_answers=True,
            memory_capture_composite=True,
        )
        self.composite = CompositeMemory(self.cfg.memory_file)
        self.addCleanup(self.composite.close)

    def _agent(
        self,
        registry: ToolRegistry,
        safety: Safety,
        client: object | None = None,
    ) -> Agent:
        return Agent(
            self.cfg,
            client or _NoLlmClient(),
            registry,
            safety,
            EnvInfo.desktop(),
            composite=self.composite,
        )

    def test_composite_rule_executes_and_records_its_own_hit(self) -> None:
        result = self.composite.propose(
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
        self.assertTrue(result.ok, result.reason)
        assert result.rule is not None
        self.assertIsNotNone(self.composite.approve(result.rule.id))

        calls = _Tool()
        registry = ToolRegistry()
        registry.register(calls.tool())
        safety = Safety(
            self.cfg,
            approval_provider=lambda _request: True,
        )
        agent = self._agent(registry, safety)
        answer = agent.run_turn("appelle Paul")
        self.assertEqual(answer, "Action exécutée.")
        self.assertEqual(
            calls.calls, [{"action": "call", "value": "Paul"}]
        )
        self.assertEqual(agent.last_meta["stage"], "memory_procedure")
        self.assertEqual(
            agent.last_meta["memory"]["backend"], "composite"
        )
        refreshed = self.composite.get_rule(result.rule.id)
        assert refreshed is not None
        self.assertEqual(refreshed.hit_count, 1)

    def test_open_url_procedure_receives_clean_url(self) -> None:
        result = self.composite.propose(
            "ouvre l'url https://example.com",
            OPEN_URL_CONSTRUCTIONS,
            slot_paths={"segments.0.args.patient": "1"},
            predicates=OPEN_URL_PREDICATES,
            steps=[
                {
                    "tool": "phone",
                    "args": {"action": "open_url", "value": "$1"},
                }
            ],
        )
        self.assertTrue(result.ok, result.reason)
        assert result.rule is not None
        self.assertIsNotNone(self.composite.approve(result.rule.id))

        calls = _Tool()
        registry = ToolRegistry()
        registry.register(calls.tool())
        safety = Safety(
            self.cfg,
            approval_provider=lambda _request: True,
        )
        agent = self._agent(registry, safety)
        answer = agent.run_turn("ouvre l'url https://example.org")
        self.assertEqual(answer, "Action exécutée.")
        self.assertEqual(
            calls.calls,
            [{"action": "open_url", "value": "https://example.org"}],
        )
        self.assertEqual(agent.last_meta["stage"], "memory_procedure")

    def test_llm_turn_is_captured_as_pending_composite(self) -> None:
        calls = _Tool()
        registry = ToolRegistry()
        registry.register(calls.tool())
        safety = Safety(
            self.cfg,
            approval_provider=lambda _request: True,
        )
        client = _PhoneTurnClient()
        agent = self._agent(registry, safety, client)
        agent.run_turn("appelle Josette")
        self.assertEqual(client.calls, 2)
        captures = agent.composite_captures(status="pending")
        self.assertEqual(len(captures), 1)
        capture = captures[0]
        self.assertEqual(capture.request, "appelle Josette")
        self.assertEqual(capture.steps[0].tool, "phone")
        self.assertEqual(capture.steps[0].args["value"], "$1")
        self.assertEqual(
            calls.calls, [{"action": "call", "value": "Josette"}]
        )
        self.assertEqual(agent.composite_status()["candidates"], 0)
        self.assertEqual(agent.composite_status()["validated"], 0)

    def test_direct_llm_answer_is_captured_without_second_llm_call(
        self,
    ) -> None:
        self.cfg.local_response_planner = False
        registry = ToolRegistry()
        agent = self._agent(
            registry, Safety(self.cfg), _DirectAnswerClient()
        )
        agent.run_turn("Quelle est la capitale de la France ?")
        captures = agent.composite_captures(status="pending")
        self.assertEqual(len(captures), 1)
        capture = captures[0]
        self.assertEqual(
            capture.request, "Quelle est la capitale de la France ?"
        )
        self.assertEqual(capture.answer, "Paris.")
        self.assertEqual(capture.steps, ())
        self.assertEqual(agent._turn_llm_calls, 1)

    def test_direct_memory_bypasses_llm(self) -> None:
        proposal = self.composite.propose(
            "appelle Josette",
            CALL_CONSTRUCTIONS,
            slot_paths={"segments.0.args.patient": "1"},
            answer="Paris.",
        )
        self.assertTrue(proposal.ok, proposal.reason)
        assert proposal.rule is not None
        self.assertIsNotNone(self.composite.approve(proposal.rule.id))
        agent = self._agent(ToolRegistry(), Safety(self.cfg))

        class _NeverVerify:
            called = False

            def verify(self, *args, **kwargs):
                self.called = True
                from types import SimpleNamespace

                return SimpleNamespace(
                    as_meta=lambda: {},
                    modified=True,
                    answer="rejugé",
                )

        verifier = _NeverVerify()
        agent.verifier = verifier
        self.assertTrue(agent.run_turn("appelle Paul").startswith("Paris."))
        self.assertFalse(verifier.called)
        self.assertEqual(agent.last_meta["resolution"], "memory")

    def test_validated_procedure_executes_each_tool_with_its_risk(self) -> None:
        calls = _Tool()
        registry = ToolRegistry()
        registry.register(calls.tool())
        text = "allume la torche puis mets le volume a 50"
        proposal = self.composite.propose(
            text,
            TORCH_CONSTRUCTIONS,
            slot_paths={},
            steps=[
                {
                    "tool": "phone",
                    "args": {"action": "torch", "value": "on"},
                },
                {
                    "tool": "phone",
                    "args": {"action": "volume", "value": "50"},
                },
            ],
        )
        self.assertTrue(proposal.ok, proposal.reason)
        assert proposal.rule is not None
        self.assertIsNotNone(self.composite.approve(proposal.rule.id))
        requests = []
        safety = Safety(
            self.cfg,
            approval_provider=lambda request: requests.append(request) or True,
        )
        agent = self._agent(registry, safety)
        answer = agent.run_turn(text)
        self.assertIn("Étape 1/2", answer)
        self.assertIn("Étape 2/2", answer)
        self.assertEqual(len(calls.calls), 2)
        self.assertEqual(
            [request.tool for request in requests], ["phone", "phone"]
        )
        self.assertEqual(agent.last_meta["stage"], "memory_procedure")

    def test_procedure_stops_when_tool_denies(self) -> None:
        calls = _Tool()
        registry = ToolRegistry()
        registry.register(calls.tool(risk=DENIED))
        text = "allume la torche"
        proposal = self.composite.propose(
            text,
            TORCH_CONSTRUCTIONS,
            slot_paths={},
            steps=[
                {
                    "tool": "phone",
                    "args": {"action": "torch", "value": "on"},
                }
            ],
        )
        self.assertTrue(proposal.ok, proposal.reason)
        assert proposal.rule is not None
        self.assertIsNotNone(self.composite.approve(proposal.rule.id))
        agent = self._agent(registry, Safety(self.cfg))
        answer = agent.run_turn(text)
        self.assertIn("Procédure mémoire interrompue", answer)
        self.assertEqual(calls.calls, [])

    def test_mixed_turn_captures_direct_answer_with_procedure(self) -> None:
        self.cfg.local_response_planner = False
        executed: list[dict] = []

        def execute(args):
            executed.append(dict(args))
            return {
                "contacts": [
                    {
                        "name": "Josette",
                        "numbers": [
                            {"number": "0611223344", "type": "mobile"}
                        ],
                    }
                ]
            }

        registry = ToolRegistry()
        registry.register(
            Tool(
                name="contacts",
                description="annuaire",
                parameters={"type": "object", "properties": {}},
                risk=lambda _args: (SAFE, "lecture"),
                execute=execute,
            )
        )
        client = _MixedTurnClient()
        agent = self._agent(registry, Safety(self.cfg), client)
        question = "capital de la france et donne moi le numero de josette"
        self.assertEqual(
            agent.run_turn(question),
            "La capitale de la France est Paris. "
            "Le numéro de Josette est 0611223344.",
        )

        captures = agent.composite_captures(status="pending")
        self.assertEqual(len(captures), 1)
        capture = captures[0]
        self.assertEqual(
            capture.answer, "La capitale de la France est Paris."
        )
        self.assertEqual(len(capture.steps), 1)
        self.assertEqual(
            capture.steps[0].args,
            {"action": "search", "query": "$1"},
        )
        self.assertNotIn(
            "josette",
            json.dumps([step.as_dict() for step in capture.steps]),
        )
        self.assertNotIn("josette", capture.answer)
        self.assertEqual(len(executed), 1)
        self.assertEqual(agent.composite_status()["validated"], 0)

    def test_failed_tool_turn_is_not_captured(self) -> None:
        calls = _Tool(outcome="error")
        registry = ToolRegistry()
        registry.register(calls.tool(risk=SAFE))
        client = _FailingTurnClient()
        agent = self._agent(registry, Safety(self.cfg), client)
        answer = agent.run_turn("appelle Josette")
        self.assertIn("Je n'ai pas pu appeler Josette.", answer)
        self.assertEqual(len(calls.calls), 1)
        self.assertEqual(agent.composite_captures(status="pending"), [])
        self.assertEqual(
            agent.composite_status()["captures_pending"], 0
        )

    def test_sms_capture_keeps_full_contact_name_as_slot(self) -> None:
        observed = abstract_trajectory(
            "envoie un sms a josette stenger et dis lui que je serai en retard",
            [
                {
                    "tool": "phone",
                    "args": {
                        "action": "sms",
                        "value": "josette stenger",
                        "extra": "je serai en retard",
                    },
                    "result_status": "ok",
                    "risk": CONFIRM,
                }
            ],
        )
        assert observed is not None
        self.assertEqual(
            observed.steps[0].args,
            {
                "action": "sms",
                "value": "$1",
                "extra": "$2",
            },
        )
        capture = self.composite.capture_turn(
            "envoie un sms a josette stenger et dis lui que je serai en retard",
            steps=[step.as_dict() for step in observed.steps],
        )
        assert capture is not None
        payload = json.dumps([step.as_dict() for step in capture.steps])
        self.assertNotIn("josette", payload)
        self.assertNotIn("stenger", payload)

    def test_result_value_paths_maps_unique_values(self) -> None:
        paths = result_value_paths(
            {
                "outcome": "ok",
                "contacts": [
                    {
                        "name": "Gilles",
                        "numbers": [
                            {"number": "+33612345678", "type": "mobile"}
                        ],
                    }
                ],
            }
        )
        self.assertEqual(
            paths["+33612345678"],
            "$prev.contacts.0.numbers.0.number",
        )
        self.assertEqual(
            paths["gilles"], "$prev.contacts.0.name"
        )
        self.assertNotIn("ok", paths)
        self.assertNotIn("mobile", paths)

    def test_sms_capture_uses_prev_for_resolved_contact_number(self) -> None:
        question = (
            "envoie un sms a gilles dis lui que je serai en retard"
        )
        result = {
            "outcome": "ok",
            "contacts": [
                {
                    "name": "Gilles",
                    "numbers": [
                        {"number": "+33612345678", "type": "mobile"}
                    ],
                }
            ],
        }
        observed = abstract_trajectory(
            question,
            [
                {
                    "tool": "contacts",
                    "args": {"action": "search", "query": "Gilles"},
                    "result_status": "ok",
                    "risk": SAFE,
                    "result_aliases": result_value_paths(result),
                },
                {
                    "tool": "phone",
                    "args": {
                        "action": "sms",
                        "value": "+33612345678",
                        "extra": "je serai en retard",
                    },
                    "result_status": "ok",
                    "risk": CONFIRM,
                },
            ],
        )
        assert observed is not None
        self.assertEqual(
            observed.steps[0].args,
            {"action": "search", "query": "$1"},
        )
        self.assertEqual(
            observed.steps[1].args,
            {
                "action": "sms",
                "value": "$prev.contacts.0.numbers.0.number",
                "extra": "$2",
            },
        )
        capture = self.composite.capture_turn(
            question,
            steps=[step.as_dict() for step in observed.steps],
        )
        assert capture is not None
        payload = json.dumps([step.as_dict() for step in capture.steps])
        self.assertNotIn("+33612345678", payload)
        self.assertIn("$prev.contacts.0.numbers.0.number", payload)

    def test_sms_turn_capture_uses_prev_and_prepares_send_sms(self) -> None:
        phone = _Tool()
        registry = ToolRegistry()
        registry.register(
            Tool(
                name="contacts",
                description="annuaire",
                parameters={"type": "object", "properties": {}},
                risk=lambda _args: (SAFE, "lecture"),
                execute=lambda _args: {
                    "outcome": "ok",
                    "contacts": [
                        {
                            "name": "Gilles",
                            "numbers": [
                                {
                                    "number": "+33612345678",
                                    "type": "mobile",
                                }
                            ],
                        }
                    ],
                },
            )
        )
        registry.register(phone.tool())
        safety = Safety(
            self.cfg,
            approval_provider=lambda _request: True,
        )
        agent = self._agent(registry, safety, _SmsTurnClient())
        answer = agent.run_turn(
            "envoie un sms a gilles dis lui que je serai en retard"
        )
        self.assertIn("SMS envoyé", answer)

        captures = agent.composite_captures(status="pending")
        self.assertEqual(len(captures), 1)
        capture = captures[0]
        self.assertEqual(len(capture.steps), 2)
        self.assertEqual(
            capture.steps[0].args,
            {"action": "search", "query": "$1"},
        )
        self.assertEqual(
            capture.steps[1].args,
            {
                "action": "sms",
                "value": "$prev.contacts.0.numbers.0.number",
                "extra": "$2",
            },
        )
        payload = json.dumps(
            [step.as_dict() for step in capture.steps]
        )
        self.assertNotIn("+33612345678", payload)

        proposal = agent.composite_prepare_capture(capture.id)
        self.assertIsNotNone(proposal)
        assert proposal is not None
        self.assertTrue(proposal.ok, proposal.reason)
        assert proposal.rule is not None
        self.assertEqual(
            [segment.predicate for segment in proposal.rule.frame.segments],
            ["send_sms"],
        )
        self.assertEqual(
            proposal.rule.steps[1].args["value"],
            "$prev.contacts.0.numbers.0.number",
        )

    def test_full_capture_keeps_hidden_value_literal(self) -> None:
        observed = abstract_trajectory(
            "appelle Gilles",
            [
                {
                    "tool": "phone",
                    "args": {
                        "action": "call",
                        "value": "+33612345678",
                    },
                    "result_status": "ok",
                    "risk": CONFIRM,
                }
            ],
        )
        assert observed is not None
        self.assertEqual(
            observed.steps[0].args["value"], "+33612345678"
        )


if __name__ == "__main__":
    unittest.main()
