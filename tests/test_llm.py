from __future__ import annotations

import io
import json
import unittest
import urllib.error
from unittest.mock import patch

from jarvis.llm import LlamaClient, LlamaError


class _Response:
    def __init__(self, payload: dict) -> None:
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> bool:
        return False


def _http_error(code: int, message: str) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        "http://127.0.0.1:18081/test",
        code,
        message,
        hdrs=None,
        fp=io.BytesIO(json.dumps({"error": {"message": message}}).encode()),
    )


class LlamaClientRetryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = LlamaClient("http://127.0.0.1:18081")

    def test_retries_connection_reset_then_succeeds(self) -> None:
        with (
            patch(
                "jarvis.llm.urllib.request.urlopen",
                side_effect=[
                    ConnectionAbortedError(104, "Connection reset by peer"),
                    _Response({"status": "ok"}),
                ],
            ) as urlopen,
            patch("jarvis.llm.time.sleep"),
        ):
            result = self.client._request("/props")

        self.assertEqual(result, {"status": "ok"})
        self.assertEqual(urlopen.call_count, 2)

    def test_retries_transient_http_503_then_succeeds(self) -> None:
        with (
            patch(
                "jarvis.llm.urllib.request.urlopen",
                side_effect=[
                    _http_error(503, "Loading model"),
                    _Response({"content": "bonjour"}),
                ],
            ) as urlopen,
            patch("jarvis.llm.time.sleep"),
        ):
            result = self.client._request("/completion", {"prompt": "salut"})

        self.assertEqual(result, {"content": "bonjour"})
        self.assertEqual(urlopen.call_count, 2)

    def test_does_not_retry_functional_http_error(self) -> None:
        with (
            patch(
                "jarvis.llm.urllib.request.urlopen",
                side_effect=_http_error(400, "bad request"),
            ) as urlopen,
            patch("jarvis.llm.time.sleep") as sleep,
        ):
            with self.assertRaises(LlamaError) as raised:
                self.client._request("/completion", {"prompt": "salut"})

        self.assertEqual(raised.exception.status, 400)
        self.assertEqual(urlopen.call_count, 1)
        sleep.assert_not_called()

    def test_gives_up_after_three_connection_failures(self) -> None:
        with (
            patch(
                "jarvis.llm.urllib.request.urlopen",
                side_effect=ConnectionAbortedError(104, "Connection reset by peer"),
            ) as urlopen,
            patch("jarvis.llm.time.sleep") as sleep,
        ):
            with self.assertRaises(LlamaError) as raised:
                self.client._request("/completion", {"prompt": "salut"})

        self.assertIn("interrompue", str(raised.exception))
        self.assertEqual(urlopen.call_count, 3)
        self.assertEqual(sleep.call_count, 2)


if __name__ == "__main__":
    unittest.main()
