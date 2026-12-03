from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from jarvis.config import Config
from jarvis.safety import Safety


class SafetyApprovalTests(unittest.TestCase):
    def _config(self, tmp: str) -> Config:
        return Config(
            audit_log=str(Path(tmp) / "audit.log"),
            history_file=str(Path(tmp) / "history"),
            file_roots=[tmp],
        )

    def test_gui_provider_can_approve(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            seen = []

            def provider(request):
                seen.append(request)
                return True

            safety = Safety(self._config(tmp), approval_provider=provider)
            approved = safety.authorize(
                "phone", {"action": "sms"}, "danger", "envoi de SMS"
            )
            self.assertTrue(approved)
            self.assertEqual(len(seen), 1)
            self.assertTrue(seen[0].dangerous)
            entries = safety.tail_audit()
            self.assertEqual(entries[-1]["decision"], "approved")

    def test_gui_provider_can_refuse(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            safety = Safety(
                self._config(tmp),
                approval_provider=lambda _request: False,
            )
            approved = safety.authorize(
                "phone", {"action": "call"}, "danger", "appel"
            )
            self.assertFalse(approved)
            entries = safety.tail_audit()
            self.assertEqual(entries[-1]["decision"], "refused")

    def test_provider_not_called_for_safe_action(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            called = []

            def provider(request):
                called.append(request)
                return True

            safety = Safety(self._config(tmp), approval_provider=provider)
            self.assertTrue(safety.authorize("files", {"action": "list"}, "safe", "lecture"))
            self.assertEqual(called, [])

    def test_confirm_risk_asks_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            seen = []
            safety = Safety(
                self._config(tmp),
                approval_provider=lambda request: seen.append(request) or True,
            )
            self.assertTrue(
                safety.authorize("files", {"action": "write"}, "confirm", "écriture")
            )
            self.assertEqual(len(seen), 1)

    def test_denied_never_asks_and_audits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            called = []
            safety = Safety(
                self._config(tmp),
                approval_provider=lambda request: called.append(request) or True,
            )
            self.assertFalse(
                safety.authorize("files", {"action": "delete"}, "denied", "interdit")
            )
            self.assertEqual(called, [])
            self.assertEqual(safety.tail_audit()[-1]["decision"], "denied")



if __name__ == "__main__":
    unittest.main()
