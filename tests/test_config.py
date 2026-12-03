from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from jarvis.config import (
    Config,
    config_write_path,
    default_user_config_path,
    load_config,
    save_config,
)


class ConfigLoadingTests(unittest.TestCase):
    def test_load_config_prefers_cwd_config(self) -> None:
        old_cwd = Path.cwd()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.json").write_text(
                json.dumps(
                    {
                        "server_url": "http://127.0.0.1:19000",
                    }
                ),
                encoding="utf-8",
            )
            os.chdir(root)
            try:
                cfg = load_config()
            finally:
                os.chdir(old_cwd)

        self.assertEqual(Path(cfg.config_path).name, "config.json")
        self.assertEqual(cfg.server_url, "http://127.0.0.1:19000")


class ConfigPersistenceTests(unittest.TestCase):
    def test_save_config_round_trips_api_settings_with_private_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "private" / "config.json"
            cfg = Config(
                llm_provider="openrouter",
                llm_base_url="https://openrouter.ai/api/v1/",
                llm_model="openrouter/auto",
                llm_api_key="secret-value",
                llm_context_window=64000,
                memory_enabled=False,
            )
            written = save_config(cfg, target)
            self.assertEqual(written, target)
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            loaded = load_config(str(target))
            self.assertEqual(loaded.llm_provider, "openrouter")
            self.assertEqual(
                loaded.llm_base_url, "https://openrouter.ai/api/v1"
            )
            self.assertEqual(loaded.llm_model, "openrouter/auto")
            self.assertEqual(loaded.llm_api_key, "secret-value")
            self.assertEqual(loaded.llm_context_window, 64000)

    def test_api_provider_requires_http_url_and_model(self) -> None:
        with self.assertRaises(ValueError):
            Config(
                llm_provider="openai_compatible",
                llm_base_url="ftp://example.test/v1",
                memory_enabled=False,
            )
        with self.assertRaises(ValueError):
            Config(
                llm_provider="openrouter",
                llm_model="",
                memory_enabled=False,
            )

    def test_api_context_must_leave_room_for_output(self) -> None:
        with self.assertRaises(ValueError):
            Config(
                llm_provider="openai_compatible",
                llm_context_window=512,
                max_output_tokens=512,
                memory_enabled=False,
            )

    def test_unknown_provider_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            Config(llm_provider="local", memory_enabled=False)

    def test_embedded_target_is_never_the_write_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(memory_enabled=False)
            cfg.config_path = str(
                Path(tmp) / "config.target.json"
            )
            self.assertEqual(
                config_write_path(cfg), default_user_config_path()
            )


if __name__ == "__main__":
    unittest.main()
