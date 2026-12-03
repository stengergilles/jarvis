from __future__ import annotations

import unittest

from jarvis.config import Config
from jarvis.env import EnvInfo
from jarvis.safety import DANGER, DENIED
from jarvis.tools.android_phone import AndroidPhoneTool
from jarvis.tools.phone import (
    PhoneError,
    PhoneTool,
    _normalize_phone_number,
)

TRUSTED = "+33622562247"
KNOWN = "+33612345678"


def _android_env() -> EnvInfo:
    return EnvInfo.for_android(
        device_model="Test",
        android_version="15",
        app_data_dir="/tmp/jarvis-test",
    )


def _termux_env() -> EnvInfo:
    return EnvInfo(
        termux_api_app=True,
        commands={
            "termux-sms-send": True,
            "termux-telephony-call": True,
        },
        platform="termux",
    )


class _FakeAndroidPhone(AndroidPhoneTool):
    def __init__(self, *, known: dict[str, str], lookup_error: Exception | None = None):
        self._known = {
            _normalize_phone_number(number): name
            for number, name in known.items()
        }
        self._lookup_error = lookup_error
        self.lookup_calls: list[str] = []
        super().__init__(
            Config(trusted_phone_number=TRUSTED),
            _android_env(),
        )

    def _lookup_known_contact_name(self, number: str) -> str | None:
        self.lookup_calls.append(number)
        if self._lookup_error is not None:
            raise self._lookup_error
        return self._known.get(_normalize_phone_number(number))


class PhoneTargetPolicyTests(unittest.TestCase):
    def test_android_accepts_a_known_contact_number(self) -> None:
        tool = _FakeAndroidPhone(known={KNOWN: "Gilles"})
        risk, reason = tool.risk(
            {"action": "sms", "value": "06 12 34 56 78", "extra": "bonjour"}
        )
        self.assertEqual(risk, DANGER)
        self.assertIn("SMS", reason)
        self.assertEqual(tool.lookup_calls, ["06 12 34 56 78"])

    def test_android_rejects_an_unknown_number(self) -> None:
        tool = _FakeAndroidPhone(known={KNOWN: "Gilles"})
        risk, reason = tool.risk(
            {"action": "call", "value": "+33699999999"}
        )
        self.assertEqual(risk, DENIED)
        self.assertIn("contact inconnu", reason)

    def test_android_still_accepts_the_trusted_number_without_lookup(self) -> None:
        tool = _FakeAndroidPhone(known={})
        risk, _ = tool.risk(
            {"action": "sms", "value": TRUSTED, "extra": "bonjour"}
        )
        self.assertEqual(risk, DANGER)
        self.assertEqual(tool.lookup_calls, [])

    def test_android_reports_a_contacts_permission_error(self) -> None:
        tool = _FakeAndroidPhone(
            known={},
            lookup_error=PhoneError(
                "permission Android manquante: contacts. Autorise-la."
            ),
        )
        risk, reason = tool.risk(
            {"action": "sms", "value": KNOWN, "extra": "bonjour"}
        )
        self.assertEqual(risk, DENIED)
        self.assertIn("permission Android manquante", reason)

    def test_android_assertion_rechecks_the_target(self) -> None:
        tool = _FakeAndroidPhone(known={KNOWN: "Gilles"})
        tool._assert_allowed_number(KNOWN, "SMS")
        with self.assertRaises(PhoneError):
            tool._assert_allowed_number("+33699999999", "SMS")

    def test_desktop_still_only_accepts_the_trusted_number(self) -> None:
        tool = PhoneTool(
            Config(trusted_phone_number=TRUSTED),
            _termux_env(),
        )
        risk, _ = tool.risk(
            {"action": "sms", "value": TRUSTED, "extra": "bonjour"}
        )
        self.assertEqual(risk, DANGER)
        risk, reason = tool.risk(
            {"action": "call", "value": KNOWN}
        )
        self.assertEqual(risk, DENIED)
        self.assertIn("cible de confiance", reason)

    def test_schema_mentions_known_contacts(self) -> None:
        tool = _FakeAndroidPhone(known={})
        schema = tool.schema()
        self.assertIsNotNone(schema)
        description = schema["function"]["description"]
        self.assertIn("contact connu", description)


if __name__ == "__main__":
    unittest.main()
