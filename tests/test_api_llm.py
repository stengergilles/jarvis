from __future__ import annotations

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from jarvis.api_llm import OpenAICompatClient
from jarvis.config import Config
from jarvis.llm import LlamaError


class _Handler(BaseHTTPRequestHandler):
    requests: list[dict] = []
    post_response: dict = {}
    get_response: dict = {}

    def do_GET(self) -> None:  # noqa: N802
        self.requests.append(
            {
                "method": "GET",
                "path": self.path,
                "headers": dict(self.headers),
            }
        )
        self._send(self.get_response)

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        payload = json.loads(raw.decode("utf-8")) if raw else {}
        self.requests.append(
            {
                "method": "POST",
                "path": self.path,
                "headers": dict(self.headers),
                "payload": payload,
            }
        )
        self._send(self.post_response)

    def _send(self, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format: str, *_args) -> None:
        return


class OpenAICompatClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.thread = threading.Thread(
            target=cls.server.serve_forever, daemon=True
        )
        cls.thread.start()
        cls.port = cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def setUp(self) -> None:
        _Handler.requests.clear()
        _Handler.get_response = {
            "data": [{"id": "test/model"}, {"id": "other/model"}]
        }
        _Handler.post_response = {
            "choices": [
                {
                    "message": {
                        "content": "Bonjour",
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": "weather",
                                    "arguments": '{"city":"Paris"}',
                                },
                            }
                        ],
                    },
                    "finish_reason": "tool_calls",
                }
            ],
            "usage": {"prompt_tokens": 12, "completion_tokens": 3},
        }

    def _cfg(self, **overrides) -> Config:
        values = {
            "llm_provider": "openai_compatible",
            "llm_base_url": f"http://127.0.0.1:{self.port}/v1",
            "llm_model": "test/model",
            "llm_api_key": "secret-key",
            "llm_context_window": 8192,
                        "memory_enabled": False,
        }
        values.update(overrides)
        return Config(**values)

    def test_apply_template_then_complete_uses_native_messages_and_tools(self) -> None:
        client = OpenAICompatClient(self._cfg())
        prompt = client.apply_template(
            [
                {"role": "system", "content": "système"},
                {"role": "user", "content": "météo ?"},
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_0",
                            "function": {
                                "name": "weather",
                                "arguments": {"city": "Lyon"},
                            },
                        }
                    ],
                },
            ],
            tools=[
                {
                    "type": "function",
                    "function": {
                        "name": "weather",
                        "parameters": {"type": "object"},
                    },
                }
            ],
        )
        self.assertTrue(prompt)
        result = client.complete(prompt, max_tokens=64, temperature=0.1)

        self.assertEqual(result["content"], "Bonjour")
        self.assertEqual(result["tool_calls"][0]["function"]["name"], "weather")
        self.assertEqual(result["timings"]["prompt_n"], 12)
        post = next(item for item in _Handler.requests if item["method"] == "POST")
        self.assertEqual(post["path"], "/v1/chat/completions")
        self.assertEqual(
            post["headers"].get("Authorization"), "Bearer secret-key"
        )
        payload = post["payload"]
        self.assertEqual(payload["model"], "test/model")
        self.assertEqual(payload["messages"][2]["tool_calls"][0]["function"]["arguments"], '{"city": "Lyon"}')
        self.assertEqual(payload["tools"][0]["function"]["name"], "weather")
        self.assertEqual(payload["tool_choice"], "auto")

    def test_health_and_models_use_models_endpoint(self) -> None:
        client = OpenAICompatClient(self._cfg())
        self.assertTrue(client.health())
        self.assertEqual(client.list_models(), ["test/model", "other/model"])
        get = next(item for item in _Handler.requests if item["method"] == "GET")
        self.assertEqual(get["path"], "/v1/models")

    def test_missing_key_is_explicit(self) -> None:
        client = OpenAICompatClient(self._cfg(llm_api_key=""))
        self.assertFalse(client.health())
        with self.assertRaises(LlamaError):
            client.prepare_turn()
        with self.assertRaises(LlamaError):
            client.complete("test")

    def test_tokenize_returns_a_positive_estimate(self) -> None:
        client = OpenAICompatClient(self._cfg())
        self.assertGreater(client.tokenize("Bonjour le monde"), 0)
        self.assertEqual(client.tokenize(""), 0)

    def test_errors_redact_the_api_key(self) -> None:
        client = OpenAICompatClient(self._cfg())
        self.assertNotIn(
            "secret-key",
            client._redact("échec avec secret-key"),
        )
        self.assertIn("[clé masquée]", client._redact("secret-key"))

    def test_openrouter_health_uses_key_endpoint(self) -> None:
        cfg = self._cfg(
            llm_provider="openrouter",
            llm_base_url="https://openrouter.ai/api/v1",
        )
        client = OpenAICompatClient(cfg)
        self.assertEqual(
            client.key_url, "https://openrouter.ai/api/v1/key"
        )
        self.assertEqual(
            client.chat_url,
            "https://openrouter.ai/api/v1/chat/completions",
        )

    def test_complete_raw_uses_one_shot_prompt_without_tools(self) -> None:
        client = OpenAICompatClient(self._cfg())
        result = client.complete_raw("Réponds en JSON", max_tokens=99)
        self.assertEqual(result["content"], "Bonjour")
        post = next(item for item in _Handler.requests if item["method"] == "POST")
        payload = post["payload"]
        self.assertEqual(
            payload["messages"],
            [{"role": "user", "content": "Réponds en JSON"}],
        )
        self.assertEqual(payload["max_tokens"], 99)
        self.assertNotIn("tools", payload)
        self.assertNotIn("tool_choice", payload)

    def test_health_calls_key_url_when_configured(self) -> None:
        client = OpenAICompatClient(self._cfg())
        client.key_url = client.base_url + "/key"
        self.assertTrue(client.health())
        get = next(item for item in _Handler.requests if item["method"] == "GET")
        self.assertEqual(get["path"], "/v1/key")


if __name__ == "__main__":
    unittest.main()
