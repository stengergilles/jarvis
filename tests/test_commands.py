from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from jarvis.commands import CommandService
from jarvis.config import Config
from jarvis.env import EnvInfo
from jarvis.safety import Safety
from jarvis.tools import build_registry


class CommandServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        cfg = Config(
            audit_log=str(Path(self.tmp.name) / "audit.log"),
            history_file=str(Path(self.tmp.name) / "history"),
            facts_file=str(Path(self.tmp.name) / "facts.sqlite3"),
            file_roots=[self.tmp.name],
        )
        env = EnvInfo.desktop()
        registry = build_registry(cfg, env)
        safety = Safety(cfg)
        agent = SimpleNamespace(
            reset=lambda: None,
            context_info=lambda: {"messages": 1},
            system_prompt="system",
            slot_save_file=lambda: "slot",
        )
        client = SimpleNamespace(
            health=lambda: True,
            props=lambda: {"model_alias": "test"},
            describe=lambda: {"backend": "local"},
        )

        class FakeSync:
            def status(self):
                return {
                    "enabled": True,
                    "path": "/tmp/personal.sqlite3",
                    "sources": {"contacts": {"last_sync_ms": 1}},
                    "last_result": {},
                }

            def sync_all(self):
                return {
                    "ok": True,
                    "sources": {
                        "contacts": {"ok": True, "rows": 2},
                        "events": {"ok": True, "rows": 0},
                        "sms": {"ok": True, "rows": 1},
                    },
                }

        class FakeSaf:
            def status(self):
                return {
                    "available": True,
                    "configured": True,
                    "tree_uri": "content://tree/test",
                    "error": None,
                }

            def request_tree(self):
                return {"started": True, "message": "sélecteur ouvert"}

            def revoke(self):
                return self.status()

        self.session = SimpleNamespace(
            cfg=cfg,
            env=env,
            registry=registry,
            safety=safety,
            agent=agent,
            client=client,
            remote=None,
            runtime=None,
            personal_sync=FakeSync(),
            saf=FakeSaf(),
        )
        self.service = CommandService(self.session)

    def test_help_lists_commands(self) -> None:
        result = self.service.execute("/help")
        self.assertEqual(result.status, "ok")
        self.assertIn("/reset", result.message)
        self.assertIn("/quit", result.message)

    def test_config_exposes_memory_and_news_settings(self) -> None:
        result = self.service.execute("/config")
        self.assertEqual(result.status, "ok")
        self.assertIn("memory_enabled: True", result.message)
        self.assertIn("news_ttl_hours: 24", result.message)
        self.assertIn("weather_enabled: True", result.message)
        self.assertIn("knowledge_enabled: True", result.message)
        self.assertIn("search_enabled: True", result.message)
        self.assertIn("file_cwd: (cwd du processus:", result.message)
        self.assertIn("response_verification: True", result.message)
        self.assertNotIn("confirm_mode", result.message)

    def test_unknown_and_quit(self) -> None:
        self.assertEqual(self.service.execute("/unknown").status, "error")
        self.assertEqual(self.service.execute("/quit").status, "quit")

    def test_model_status_and_provider_persistence(self) -> None:
        self.session.cfg.config_path = str(
            Path(self.tmp.name) / "user-config.json"
        )
        status = self.service.execute("/model")
        self.assertEqual(status.status, "ok")
        self.assertIn("fournisseur", status.message)
        self.assertIn("modèle", status.message)
        changed = self.service.execute("/model provider openrouter")
        self.assertEqual(changed.status, "ok")
        self.assertEqual(self.session.cfg.llm_provider, "openrouter")
        self.assertTrue(
            (Path(self.tmp.name) / "user-config.json").exists()
        )
        rejected = self.service.execute("/model provider local")
        self.assertEqual(rejected.status, "error")
        key_refused = self.service.execute("/model key sk-secret-value")
        self.assertEqual(key_refused.status, "error")
        self.assertNotIn("sk-secret-value", key_refused.message)

    def test_sync_status_and_run(self) -> None:
        status = self.service.execute("/sync")
        self.assertEqual(status.status, "ok")
        self.assertIn("Cache: actif", status.message)
        self.assertIn("contacts", status.message)
        run = self.service.execute("/sync run")
        self.assertEqual(run.status, "ok")
        self.assertIn("contacts: 2 lignes", run.message)
        self.assertIn("sms: 1 lignes", run.message)

    def test_saf_status_grant_and_revoke(self) -> None:
        status = self.service.execute("/saf")
        self.assertEqual(status.status, "ok")
        self.assertIn("configuré", status.message)
        grant = self.service.execute("/saf grant")
        self.assertEqual(grant.status, "ok")
        self.assertIn("sélecteur", grant.message)
        revoke = self.service.execute("/saf revoke")
        self.assertEqual(revoke.status, "ok")
        self.assertIn("retirée", revoke.message)

    def test_facts_status_list_show_verify_delete_and_clear(self) -> None:
        from jarvis.facts import FactStore

        store = FactStore(self.session.cfg.facts_file)
        fact = store.put(
            "capital",
            "France",
            "Paris",
            answer="France — capitale : Paris.",
            source="Wikidata",
            source_url="https://www.wikidata.org/wiki/Q142",
            confidence=0.95,
            status="sourced",
        )
        assert fact is not None
        fact_id = int(fact["id"])
        store.close()

        status = self.service.execute("/facts status")
        self.assertEqual(status.status, "ok")
        self.assertIn("Total: 1", status.message)
        self.assertIn("sourcés=1", status.message)

        listed = self.service.execute("/facts list")
        self.assertEqual(listed.status, "ok")
        self.assertIn("France", listed.message)
        self.assertIn("Paris", listed.message)

        shown = self.service.execute(f"/facts show {fact_id}")
        self.assertEqual(shown.status, "ok")
        self.assertIn("Wikidata", shown.message)
        self.assertIn("France — capitale : Paris.", shown.message)

        verified = self.service.execute(f"/facts verify {fact_id}")
        self.assertEqual(verified.status, "ok")
        self.assertIn("vérifié", verified.message)

        deleted = self.service.execute(f"/facts delete {fact_id}")
        self.assertEqual(deleted.status, "ok")
        self.assertIn("supprimé", deleted.message)

        cleared = self.service.execute("/facts clear confirm")
        self.assertEqual(cleared.status, "ok")
        self.assertIn("0 fait", cleared.message)

    def test_clear_has_no_message(self) -> None:
        result = self.service.execute("/clear")
        self.assertEqual(result.status, "clear")
        self.assertEqual(result.message, "")


if __name__ == "__main__":
    unittest.main()
