from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path

from jarvis.config import Config
from jarvis.personal_cache import PersonalCache, PersonalDataSync
from jarvis.tools.personal_data import ContactsTool, SmsTool


class FakeProvider:
    def __init__(self, rows=None, granted=True):
        self.rows = rows or {}
        self.granted = granted
        self.calls = []

    def permission_granted(self, permission):
        return self.granted

    def query(self, source, *, selection=None, sort_order=None):
        self.calls.append((source, selection, sort_order))
        return list(self.rows.get(source, []))


class PersonalCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "personal.sqlite3"
        self.cache = PersonalCache(self.path)

    def test_contacts_snapshot_groups_and_flattens_numbers(self) -> None:
        rows = [
            {
                "contact_id": "1",
                "display_name": "Alice",
                "number": "+33611111111",
                "type": "2",
                "label": "",
            },
            {
                "contact_id": "1",
                "display_name": "Alice",
                "number": "0611111111",
                "type": "2",
                "label": "",
            },
        ]
        self.assertEqual(self.cache.replace_source("contacts", rows), 1)
        cached = self.cache.contacts_rows()
        self.assertEqual(len(cached), 2)
        self.assertEqual(cached[0]["contact_id"], "1")
        self.assertEqual(cached[0]["display_name"], "Alice")
        self.assertTrue(self.cache.has_source("contacts"))

    def test_replace_is_atomic_and_removes_disappeared_rows(self) -> None:
        self.cache.replace_source(
            "sms",
            [
                {
                    "id": "1",
                    "address": "+33600000000",
                    "body": "ancien",
                    "date": "1000",
                    "type": "1",
                    "read": "0",
                    "thread_id": "9",
                }
            ],
        )
        self.cache.replace_source(
            "sms",
            [
                {
                    "id": "2",
                    "address": "+33611111111",
                    "body": "nouveau",
                    "date": "2000",
                    "type": "2",
                    "read": "1",
                    "thread_id": "10",
                }
            ],
        )
        rows = self.cache.sms_rows()
        self.assertEqual([row["id"] for row in rows], ["2"])
        self.assertEqual(rows[0]["type"], "2")

    def test_empty_snapshot_is_valid_and_updates_state(self) -> None:
        self.cache.replace_source("events", [])
        self.assertTrue(self.cache.has_source("events"))
        self.assertEqual(self.cache.events_rows(), [])
        self.assertEqual(self.cache.stats()["counts"]["events"], 0)

    def test_freshness_and_read_filters(self) -> None:
        self.cache.replace_source(
            "events",
            [
                {
                    "event_id": "42",
                    "calendar_id": "7",
                    "title": "Dentiste",
                    "start": "2000",
                    "end": "3000",
                    "all_day": "0",
                    "location": "Cabinet",
                    "description": "Carte",
                },
                {
                    "event_id": "43",
                    "calendar_id": "7",
                    "title": "Plus tard",
                    "start": "9000",
                    "end": "9500",
                    "all_day": "0",
                    "location": None,
                    "description": None,
                },
            ],
            synced_at_ms=1_000,
        )
        self.assertFalse(self.cache.is_fresh("events", 1))
        self.assertTrue(self.cache.is_fresh("events", 10_000_000_000))
        rows = self.cache.events_rows(start_ms=1500, end_ms=8000)
        self.assertEqual([row["event_id"] for row in rows], ["42"])
        self.assertEqual(rows[0]["all_day"], "0")

    def test_sms_filter_and_retention(self) -> None:
        self.cache.replace_source(
            "sms",
            [
                {
                    "id": "1",
                    "address": "+33600000000",
                    "body": "vieux",
                    "date": "1000",
                    "type": "1",
                    "read": "1",
                    "thread_id": "9",
                },
                {
                    "id": "2",
                    "address": "+33611111111",
                    "body": "récent",
                    "date": "9000",
                    "type": "1",
                    "read": "0",
                    "thread_id": "10",
                },
            ],
        )
        rows = self.cache.sms_rows(since_ms=2000, box_type=1)
        self.assertEqual([row["id"] for row in rows], ["2"])
        removed = self.cache.purge_sms(1, now_ms=2 * 86_400_000 + 10_000)
        self.assertEqual(removed, 2)
        self.assertEqual(self.cache.sms_rows(), [])

    def test_sync_skips_source_without_permission(self) -> None:
        cfg = Config()
        cache = PersonalCache(self.path)
        provider = FakeProvider(
            {
                "contacts": [
                    {
                        "contact_id": "1",
                        "display_name": "Alice",
                        "number": "0611111111",
                        "type": "2",
                        "label": "",
                    }
                ]
            },
            granted=False,
        )
        sync = PersonalDataSync(cfg, cache, provider)
        result = sync.sync_all()
        self.assertFalse(result["ok"])
        self.assertFalse(result["sources"]["contacts"]["ok"])
        self.assertFalse(cache.has_source("contacts"))

    def test_sync_populates_cache_and_tools_use_it(self) -> None:
        cfg = Config()
        cache = PersonalCache(self.path)
        provider = FakeProvider(
            {
                "contacts": [
                    {
                        "contact_id": "1",
                        "display_name": "Josette Stenger",
                        "number": "0611111111",
                        "type": "2",
                        "label": "",
                    }
                ],
                "events": [],
                "sms": [
                    {
                        "id": "1",
                        "address": "+33611111111",
                        "body": "Bonjour",
                        "date": str(int(time.time() * 1000)),
                        "type": "1",
                        "read": "1",
                        "thread_id": "9",
                    }
                ],
            }
        )
        sync = PersonalDataSync(cfg, cache, provider)
        result = sync.sync_all()
        self.assertTrue(result["ok"])
        tool = ContactsTool(cfg, provider, cache)
        found = tool.execute({"action": "search", "query": "Josette", "limit": 5})
        self.assertEqual(found["count"], 1)
        self.assertTrue(found["cached"])
        self.assertEqual(found["source"], "android-contacts-cache")
        sms_tool = SmsTool(cfg, provider, cache)
        messages = sms_tool.execute({"action": "list", "limit": 5})
        self.assertEqual(messages["count"], 1)
        self.assertTrue(messages["cached"])

    def test_stale_cache_is_used_when_provider_fails(self) -> None:
        cfg = Config(personal_cache_ttl_seconds=0)
        cache = PersonalCache(self.path)
        cache.replace_source(
            "contacts",
            [
                {
                    "contact_id": "1",
                    "display_name": "Alice",
                    "number": "0611111111",
                    "type": "2",
                    "label": "",
                }
            ],
            synced_at_ms=1,
        )
        provider = FakeProvider(granted=True)
        provider.query = lambda *args, **kwargs: (_ for _ in ()).throw(
            RuntimeError("provider indisponible")
        )
        tool = ContactsTool(cfg, provider, cache)
        result = tool.execute({"action": "list", "limit": 5})
        self.assertEqual(result["count"], 1)
        self.assertTrue(result["cache_stale"])


if __name__ == "__main__":
    unittest.main()
