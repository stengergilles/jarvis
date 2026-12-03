from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from jarvis.config import Config
from jarvis.env import EnvInfo
from jarvis.prompts import build_system_prompt
from jarvis.safety import DENIED, SAFE
from jarvis.tools import build_registry
from jarvis.tools.personal_data import (
    CalendarTool,
    ContactsTool,
    PersonalDataError,
    SmsTool,
    _group_contacts,
    _parse_range,
    build_personal_data_tools,
)


class FakeBackend:
    def __init__(self, rows=None, granted=True):
        self.rows = rows or {}
        self.granted = granted
        self.calls = []

    def permission_granted(self, permission: str) -> bool:
        return self.granted

    def query(self, kind, *, selection=None, sort_order=None):
        self.calls.append((kind, selection, sort_order))
        return list(self.rows.get(kind, []))


def _cfg(tmp: str) -> Config:
    return Config(
                audit_log=str(Path(tmp) / "audit.log"),
        history_file=str(Path(tmp) / "history"),
        file_roots=[tmp],
        max_tool_output=4000,
    )


class PersonalDataToolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = _cfg(self.tmp.name)
        self.env = EnvInfo.for_android(
            device_model="Pixel",
            android_version="15",
            app_data_dir=self.tmp.name,
            native_library_dir=self.tmp.name,
        )

    def test_only_android_app_gets_tools(self) -> None:
        self.assertEqual(build_personal_data_tools(self.cfg, EnvInfo.desktop()), [])
        from jarvis.tools.personal_data import AndroidContentBackend

        tools = build_personal_data_tools(
            self.cfg, self.env, backend=AndroidContentBackend()
        )
        self.assertEqual([tool.name for tool in tools], ["contacts", "calendar", "sms"])
        registry = build_registry(self.cfg, self.env, personal_data_tools=tools)
        self.assertIn("contacts", registry.names())
        self.assertIn("calendar", registry.names())
        self.assertIn("sms", registry.names())
        self.assertTrue(registry.get("contacts").schema()["function"]["parameters"])
        prompt = build_system_prompt(self.cfg, self.env, registry)
        self.assertIn("Contacts ->", prompt)
        self.assertIn("lecture seule", prompt)

    def test_android_projection_uses_provider_column_names(self) -> None:
        from jarvis.tools.personal_data import AndroidContentBackend

        columns = AndroidContentBackend._COLUMNS
        self.assertEqual(columns["contacts"]["contact_id"], "contact_id")
        self.assertEqual(columns["contacts"]["display_name"], "display_name")
        self.assertEqual(columns["contacts"]["number"], "data1")
        self.assertEqual(columns["contacts"]["type"], "data2")
        self.assertEqual(columns["contacts"]["label"], "data3")
        self.assertEqual(columns["events"]["event_id"], "_id")
        self.assertEqual(columns["events"]["all_day"], "allDay")
        self.assertEqual(columns["events"]["location"], "eventLocation")
        self.assertEqual(columns["sms"]["id"], "_id")
        self.assertEqual(columns["sms"]["thread_id"], "thread_id")

    def test_contacts_search_groups_numbers_and_limits(self) -> None:
        backend = FakeBackend(
            {
                "contacts": [
                    {
                        "contact_id": "1",
                        "display_name": "Alice",
                        "number": "+33611111111",
                        "type": "2",
                    },
                    {
                        "contact_id": "1",
                        "display_name": "Alice",
                        "number": "0611111111",
                        "type": "2",
                    },
                    {
                        "contact_id": "2",
                        "display_name": "Bob",
                        "number": "+33622222222",
                        "type": "2",
                    },
                ]
            }
        )
        tool = ContactsTool(self.cfg, backend)
        result = tool.execute({"action": "search", "query": "Ali", "limit": 5})
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["contacts"][0]["name"], "Alice")
        self.assertEqual(len(result["contacts"][0]["numbers"]), 2)
        self.assertEqual(backend.calls[0][0], "contacts")

    def test_contacts_search_requires_query(self) -> None:
        tool = ContactsTool(self.cfg, FakeBackend())
        risk, reason = tool.risk({"action": "search"})
        self.assertEqual(risk, DENIED)
        self.assertIn("query", reason)

    def test_contacts_search_normalizes_french_numbers(self) -> None:
        backend = FakeBackend(
            {
                "contacts": [
                    {
                        "contact_id": "1",
                        "display_name": "Alice",
                        "number": "+33 6 11 11 11 11",
                        "type": "2",
                    }
                ]
            }
        )
        result = ContactsTool(self.cfg, backend).execute(
            {"action": "search", "query": "0611111111", "limit": 5}
        )
        self.assertEqual(result["count"], 1)

    def test_contacts_search_handles_accents_order_and_filler(self) -> None:
        backend = FakeBackend(
            {
                "contacts": [
                    {
                        "contact_id": "1",
                        "display_name": "Josette Stenger",
                        "number": "038-724-1729",
                        "type": "1",
                    },
                    {
                        "contact_id": "2",
                        "display_name": "Joséphine Martin",
                        "number": "+33600000000",
                        "type": "2",
                    },
                ]
            }
        )
        tool = ContactsTool(self.cfg, backend)
        for query in (
            "Josette",
            "josette stenger",
            "Stenger Josette",
            "Josette  Stenger",
            "numéro de téléphone de Josette",
            "josephine",
            "JOSÉPHINE",
        ):
            with self.subTest(query=query):
                result = tool.execute(
                    {"action": "search", "query": query, "limit": 5}
                )
                self.assertEqual(result["count"], 1)
                self.assertEqual(result["provider_rows"], 2)

    def test_calendar_uses_integer_selection_and_formats_events(self) -> None:
        backend = FakeBackend(
            {
                "events": [
                    {
                        "event_id": "42",
                        "calendar_id": "7",
                        "title": "Dentiste",
                        "start": "1793142000000",
                        "end": "1793145600000",
                        "all_day": "0",
                        "location": "Cabinet",
                        "description": "Apporter la carte",
                    }
                ]
            }
        )
        tool = CalendarTool(self.cfg, backend)
        result = tool.execute(
            {"action": "list", "start": "2026-10-28", "end": "2026-10-29"}
        )
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["events"][0]["title"], "Dentiste")
        self.assertTrue(result["events"][0]["start"].startswith("2026-10-28"))
        self.assertIn("DTSTART >=", backend.calls[0][1])

    def test_sms_search_filters_and_never_sends(self) -> None:
        backend = FakeBackend(
            {
                "sms": [
                    {
                        "id": "1",
                        "address": "+33622562247",
                        "body": "Bonjour Alice",
                        "date": "1793142000000",
                        "type": "1",
                        "read": "1",
                        "thread_id": "9",
                    },
                    {
                        "id": "2",
                        "address": "+33600000000",
                        "body": "Publicité",
                        "date": "1793141000000",
                        "type": "1",
                        "read": "0",
                        "thread_id": "10",
                    },
                ]
            }
        )
        tool = SmsTool(self.cfg, backend)
        result = tool.execute(
            {"action": "search", "query": "Alice", "box": "inbox", "limit": 10}
        )
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["messages"][0]["body"], "Bonjour Alice")
        self.assertIn("TYPE = 1", backend.calls[0][1])
        self.assertFalse(hasattr(tool, "send"))

    def test_missing_permission_is_a_clear_error(self) -> None:
        tool = SmsTool(self.cfg, FakeBackend(granted=False))
        with self.assertRaises(PersonalDataError) as ctx:
            tool.execute({"action": "list"})
        self.assertIn("READ_SMS", str(ctx.exception))

    def test_read_tools_are_safe_and_unknown_actions_denied(self) -> None:
        tool = ContactsTool(self.cfg, FakeBackend())
        self.assertEqual(tool.risk({"action": "list"})[0], SAFE)
        self.assertEqual(tool.risk({"action": "delete"})[0], DENIED)

    def test_group_contacts_stops_at_limit(self) -> None:
        rows = [
            {"contact_id": str(index), "display_name": f"C{index}", "number": str(index)}
            for index in range(10)
        ]
        self.assertEqual(len(_group_contacts(rows, 3)), 3)

    def test_parse_range_requires_valid_order(self) -> None:
        start, end, start_iso, end_iso = _parse_range("2026-10-28", "2026-10-29")
        self.assertLess(start, end)
        self.assertTrue(start_iso.startswith("2026-10-28"))
        self.assertTrue(end_iso.startswith("2026-10-29"))
        with self.assertRaises(PersonalDataError):
            _parse_range("2026-10-29", "2026-10-28")

    def test_invalid_calendar_date_is_denied_before_execution(self) -> None:
        tool = CalendarTool(self.cfg, FakeBackend())
        risk, reason = tool.risk(
            {"action": "list", "start": "pas-une-date", "end": "2026-10-29"}
        )
        self.assertEqual(risk, DENIED)
        self.assertIn("date", reason)


if __name__ == "__main__":
    unittest.main()
