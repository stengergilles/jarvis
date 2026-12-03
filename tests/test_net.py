from __future__ import annotations

import unittest
import urllib.request
from unittest import mock

from jarvis import net


class NetTests(unittest.TestCase):
    def setUp(self) -> None:
        net.reset_ssl_context()

    def tearDown(self) -> None:
        net.reset_ssl_context()

    def test_https_uses_certifi_context(self) -> None:
        context = object()
        with (
            mock.patch("certifi.where", return_value="/tmp/ca.pem"),
            mock.patch(
                "ssl.create_default_context", return_value=context
            ) as builder,
            mock.patch("urllib.request.urlopen") as opener,
        ):
            opener.return_value = object()
            request = urllib.request.Request("https://example.test/api")
            net.urlopen(request, timeout=3.0)
        builder.assert_called_once_with(cafile="/tmp/ca.pem")
        self.assertIs(opener.call_args.kwargs["context"], context)

    def test_http_does_not_pass_ssl_context(self) -> None:
        net._SSL_CONTEXT_READY = True
        net._SSL_CONTEXT = object()  # type: ignore[assignment]
        with mock.patch("urllib.request.urlopen") as opener:
            opener.return_value = object()
            request = urllib.request.Request("http://example.test/api")
            net.urlopen(request, timeout=3.0)
        self.assertNotIn("context", opener.call_args.kwargs)

    def test_missing_certifi_falls_back_to_default_context(self) -> None:
        with (
            mock.patch("certifi.where", side_effect=RuntimeError("no CA")),
            mock.patch("urllib.request.urlopen") as opener,
        ):
            opener.return_value = object()
            request = urllib.request.Request("https://example.test/api")
            net.urlopen(request, timeout=3.0)
        self.assertNotIn("context", opener.call_args.kwargs)
