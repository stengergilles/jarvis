from __future__ import annotations

import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from jarvis.cli import run_repl, run_model_wizard
from jarvis.commands import CommandResult
from jarvis.config import Config
from jarvis.env import EnvInfo
from jarvis.ui import _fit_spinner_line, _terminal_columns


class _FakeClient:
    model_hint = "Ternary-Bonsai-2-4B-PQ2_0.gguf"

    def health(self) -> bool:
        return False

    def close(self) -> None:
        pass


class _FakeRegistry:
    def names(self) -> list[str]:
        return ["files"]


class _FakeAgent:
    pass


class _FakeSession:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.env = EnvInfo.desktop()
        self.client = _FakeClient()
        self.registry = _FakeRegistry()
        self.agent = _FakeAgent()
        self.received: list[str] = []
        self.closed = False

    def command(self, line: str) -> CommandResult:
        self.received.append(line)
        if line == "/quit":
            return CommandResult(status="quit")
        return CommandResult(message=f"résultat {line}")

    def ask(self, text: str, on_event=None) -> str:  # pragma: no cover - garde-fou
        raise AssertionError("le TUI ne doit pas appeler ask() dans ce test")

    def close(self) -> None:
        self.closed = True


class SpinnerDisplayTests(unittest.TestCase):
    def test_long_line_is_truncated_to_terminal_width(self) -> None:
        line = _fit_spinner_line(
            "| connexion à l'API compatible OpenAI avec un message de diagnostic très long... 0s",
            56,
        )
        self.assertLessEqual(len(line), 55)
        self.assertTrue(line.endswith("…"))
        self.assertNotIn("\n", line)

    def test_short_line_is_unchanged(self) -> None:
        self.assertEqual(_fit_spinner_line("| ok 0s", 80), "| ok 0s")

    def test_newlines_are_collapsed(self) -> None:
        self.assertEqual(
            _fit_spinner_line("| API\ncompatible", 80),
            "| API compatible",
        )

    def test_tiny_terminal_still_returns_one_column(self) -> None:
        self.assertEqual(_fit_spinner_line("abcdef", 1), "a")

    def test_terminal_columns_uses_real_width(self) -> None:
        with mock.patch(
            "jarvis.ui.os.get_terminal_size",
            return_value=os.terminal_size((42, 24)),
        ):
            self.assertEqual(_terminal_columns(), 42)

    def test_terminal_columns_falls_back_outside_tty(self) -> None:
        with mock.patch(
            "jarvis.ui.os.get_terminal_size",
            side_effect=OSError,
        ):
            self.assertEqual(_terminal_columns(), 80)


class TuiCommandTests(unittest.TestCase):
    def test_repl_uses_session_commands_and_quit_alias(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(
                history_file=f"{tmp}/history",
                audit_log=f"{tmp}/audit.log",
                slot_dir=f"{tmp}/slots",
                auto_restore=False,
                                model="Ternary-Bonsai-2-4B-PQ2_0.gguf",
            )
            session = _FakeSession(cfg)
            output = io.StringIO()
            with mock.patch("builtins.input", side_effect=["/help", "/q"]):
                with redirect_stdout(output):
                    code = run_repl(session)  # type: ignore[arg-type]

        self.assertEqual(code, 0)
        self.assertEqual(session.received, ["/help", "/quit"])
        self.assertTrue(session.closed)
        self.assertIn("résultat /help", output.getvalue())
        self.assertIn("À bientôt.", output.getvalue())

    def test_model_wizard_saves_api_settings_without_echoing_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_path = f"{tmp}/config.json"
            cfg = Config(
                history_file=f"{tmp}/history",
                audit_log=f"{tmp}/audit.log",
                slot_dir=f"{tmp}/slots",
                auto_restore=False,
                memory_enabled=False,
            )
            cfg.config_path = config_path
            output = io.StringIO()
            with mock.patch(
                "builtins.input",
                side_effect=["1", "", "", "", ""],
            ), mock.patch(
                "jarvis.cli.getpass.getpass",
                return_value="sk-secret-value",
            ), redirect_stdout(output):
                saved = run_model_wizard(cfg)

            self.assertTrue(saved)
            self.assertTrue(Path(config_path).exists())
            self.assertEqual(cfg.llm_provider, "openrouter")
            self.assertEqual(cfg.llm_api_key, "sk-secret-value")
            self.assertNotIn("sk-secret-value", output.getvalue())


if __name__ == "__main__":
    unittest.main()
