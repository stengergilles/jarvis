from __future__ import annotations

import unittest
from unittest.mock import patch

from llm_extract import CallBudget, request_json_policy


class FakeClient:
    chat_url = "http://fake/chat"
    timeout = 1

    def __init__(self, responses):
        self.responses = list(responses)
        self.payloads = []

    def _request(self, method, url, payload, *, timeout=None, retries=0):
        self.payloads.append(payload)
        if not self.responses:
            raise RuntimeError("no fake response")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return {"choices": [{"message": {"content": response}}]}


class RequestPolicyTests(unittest.TestCase):
    def test_invalid_json_retries_twice_with_temperature_and_error(self) -> None:
        client = FakeClient(["not json", "still not json", '{"ok": true}'])
        budget = CallBudget(limit=10)
        with patch("llm_extract.time.sleep", return_value=None):
            result = request_json_policy(client, "original prompt", 100, budget, "test")
        self.assertEqual(result, {"ok": True})
        self.assertEqual(budget.used, 3)
        self.assertEqual([payload["temperature"] for payload in client.payloads], [0.0, 0.25, 0.5])
        self.assertIn("not valid JSON", client.payloads[1]["messages"][0]["content"])
        self.assertIn("Parse error", client.payloads[2]["messages"][0]["content"])

    def test_transport_error_retries_once(self) -> None:
        error = RuntimeError("network")
        error.retryable = True
        client = FakeClient([error, '{"ok": true}'])
        budget = CallBudget(limit=10)
        with patch("llm_extract.time.sleep", return_value=None):
            result = request_json_policy(client, "prompt", 100, budget, "test")
        self.assertEqual(result, {"ok": True})
        self.assertEqual(budget.used, 2)

    def test_empty_output_retries_once(self) -> None:
        client = FakeClient(["", '{"ok": true}'])
        budget = CallBudget(limit=10)
        with patch("llm_extract.time.sleep", return_value=None):
            result = request_json_policy(client, "prompt", 100, budget, "test")
        self.assertEqual(result, {"ok": True})
        self.assertEqual(budget.used, 2)

    def test_failed_transport_retry_stops(self) -> None:
        first = RuntimeError("network")
        first.retryable = True
        second = RuntimeError("network again")
        second.retryable = True
        client = FakeClient([first, second])
        budget = CallBudget(limit=10)
        with patch("llm_extract.time.sleep", return_value=None):
            with self.assertRaises(RuntimeError):
                request_json_policy(client, "prompt", 100, budget, "test")
        self.assertEqual(budget.used, 2)

    def test_budget_is_hard_cap(self) -> None:
        budget = CallBudget(limit=1)
        budget.consume("first")
        with self.assertRaises(RuntimeError):
            budget.consume("second")


if __name__ == "__main__":
    unittest.main()
