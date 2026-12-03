from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from jarvis.config import Config
from jarvis.llm_settings import (
    apply_model_settings,
    masked_key,
    status_lines,
)


class ModelSettingsTests(unittest.TestCase):
    def test_apply_settings_updates_and_persists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "config.json"
            cfg = Config(memory_enabled=False)
            cfg.config_path = str(target)
            _, written = apply_model_settings(
                cfg,
                provider="openrouter",
                base_url="https://openrouter.ai/api/v1",
                model="openrouter/auto",
                api_key="sk-test",
                timeout=42,
                context_window=32000,
            )
            self.assertEqual(written, target)
            self.assertEqual(cfg.llm_provider, "openrouter")
            self.assertEqual(cfg.llm_model, "openrouter/auto")
            self.assertEqual(cfg.llm_api_key, "sk-test")
            self.assertEqual(cfg.llm_timeout, 42)
            self.assertEqual(cfg.llm_context_window, 32000)

    def test_none_keeps_key_and_empty_clears_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "config.json"
            cfg = Config(memory_enabled=False, llm_api_key="existing")
            cfg.config_path = str(target)
            apply_model_settings(cfg, model="other/model")
            self.assertEqual(cfg.llm_api_key, "existing")
            apply_model_settings(cfg, api_key="")
            self.assertEqual(cfg.llm_api_key, "")

    def test_invalid_update_does_not_mutate_or_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "config.json"
            cfg = Config(memory_enabled=False)
            cfg.config_path = str(target)
            with self.assertRaises(ValueError):
                apply_model_settings(cfg, provider="openrouter", model="")
            self.assertEqual(cfg.llm_provider, "openrouter")
            self.assertFalse(target.exists())

    def test_status_and_masked_key_do_not_expose_secret(self) -> None:
        cfg = Config(memory_enabled=False, llm_api_key="sk-1234567890abcdef")
        lines = "\n".join(status_lines(cfg))
        self.assertNotIn("sk-1234567890abcdef", lines)
        self.assertIn("sk-1", lines)
        self.assertEqual(masked_key(""), "(absente)")
        self.assertEqual(masked_key("short"), "***")


if __name__ == "__main__":
    unittest.main()
