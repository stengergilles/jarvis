from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from jarvis.agent import Agent
from jarvis.config import Config
from jarvis.env import EnvInfo
from jarvis.safety import SAFE, Safety
from jarvis.tools import Tool, ToolRegistry


class _FakeClient:
    backend = "local"
    base_url = "http://local.test"
    model_hint = "fake"

    def __init__(self) -> None:
        self.calls = 0
        self.executed: list[dict] = []

    def prepare_turn(self):
        return {"backend": "local"}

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
                            "name": "phone",
                            "arguments": {"action": "battery"},
                        }
                    }
                ]
            }
            return {"content": json.dumps(call), "timings": {}}
        return {"content": "La batterie est à 80 %.", "timings": {}}


class _NativeToolClient(_FakeClient):
    backend = "api"

    def complete(self, *args, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_native",
                        "type": "function",
                        "function": {
                            "name": "phone",
                            "arguments": '{"action":"battery"}',
                        },
                    }
                ],
                "timings": {},
            }
        return {"content": "La batterie est à 80 %.", "timings": {}}


class LlmLoopTests(unittest.TestCase):
    def test_llm_tool_call_is_executed_without_guardrail_layer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(
                audit_log=str(Path(tmp) / "audit.log"),
                history_file=str(Path(tmp) / "history"),
                file_roots=[tmp],
                response_verification=False,
                local_response_planner=False,
                memory_enabled=False,
            )
            executed: list[dict] = []

            def execute(args):
                executed.append(dict(args))
                return {"battery_level": 80}

            registry = ToolRegistry()
            registry.register(
                Tool(
                    name="phone",
                    description="téléphone",
                    parameters={"type": "object", "properties": {}},
                    risk=lambda _args: (SAFE, "lecture"),
                    execute=execute,
                )
            )
            client = _FakeClient()
            events: list[tuple[str, dict]] = []
            agent = Agent(
                cfg,
                client,
                registry,
                Safety(cfg),
                EnvInfo.desktop(),
            )
            answer = agent.run_turn(
                "Quelle est ma batterie ?",
                on_event=lambda kind, payload: events.append((kind, payload)),
            )
            self.assertEqual(answer, "La batterie est à 80 %.")
            self.assertEqual(executed, [{"action": "battery"}])
            self.assertEqual(client.calls, 2)
            self.assertTrue(
                any(kind == "resolution" and payload.get("kind") == "llm"
                    for kind, payload in events)
            )
            self.assertTrue(any(kind == "tool_call" for kind, _ in events))
            self.assertFalse(any(kind == "guardrail" for kind, _ in events))

    def test_native_api_tool_calls_are_executed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(
                audit_log=str(Path(tmp) / "audit.log"),
                history_file=str(Path(tmp) / "history"),
                file_roots=[tmp],
                response_verification=False,
                local_response_planner=False,
                memory_enabled=False,
                llm_context_window=4096,
            )
            executed: list[dict] = []

            def execute(args):
                executed.append(dict(args))
                return {"battery_level": 80}

            registry = ToolRegistry()
            registry.register(
                Tool(
                    name="phone",
                    description="téléphone",
                    parameters={"type": "object", "properties": {}},
                    risk=lambda _args: (SAFE, "lecture"),
                    execute=execute,
                )
            )
            client = _NativeToolClient()
            agent = Agent(
                cfg,
                client,
                registry,
                Safety(cfg),
                EnvInfo.desktop(),
            )
            answer = agent.run_turn("Quelle est ma batterie ?")
            self.assertEqual(answer, "La batterie est à 80 %.")
            self.assertEqual(executed, [{"action": "battery"}])
            self.assertEqual(client.calls, 2)
            self.assertEqual(
                agent._active_context_window(), cfg.llm_context_window
            )


if __name__ == "__main__":
    unittest.main()
