from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from jarvis.config import Config
from jarvis.env import EnvInfo
from jarvis.safety import DENIED
from jarvis.tools import build_registry
from jarvis.tools.files import FileTool


class FileToolCwdTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _cfg(
        self,
        *,
        roots: list[Path] | None = None,
        cwd: str = "",
    ) -> Config:
        return Config(
            file_roots=[str(path) for path in (roots or [self.root])],
            file_cwd=cwd,
            audit_log=str(self.root / "audit.log"),
            history_file=str(self.root / "history"),
            news_enabled=False,
        )

    def test_relative_path_uses_configured_cwd(self) -> None:
        tool = FileTool(self._cfg(cwd=str(self.root)))
        result = tool.execute(
            {"action": "write", "path": "note.txt", "content": "bonjour"}
        )
        self.assertTrue(result["written"])
        self.assertEqual((self.root / "note.txt").read_text(encoding="utf-8"), "bonjour")

    def test_relative_path_uses_process_cwd_when_unset(self) -> None:
        tool = FileTool(self._cfg())
        with patch.object(Path, "cwd", return_value=self.root):
            result = tool.execute(
                {"action": "write", "path": "cwd.txt", "content": "courant"}
            )
        self.assertTrue(result["written"])
        self.assertEqual((self.root / "cwd.txt").read_text(encoding="utf-8"), "courant")

    def test_process_cwd_is_read_dynamically(self) -> None:
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        other_root = Path(other.name)
        tool = FileTool(self._cfg(roots=[self.root, other_root]))
        with patch.object(Path, "cwd", return_value=self.root):
            tool.execute({"action": "write", "path": "a.txt", "content": "a"})
        with patch.object(Path, "cwd", return_value=other_root):
            tool.execute({"action": "write", "path": "b.txt", "content": "b"})
        self.assertEqual((self.root / "a.txt").read_text(encoding="utf-8"), "a")
        self.assertEqual((other_root / "b.txt").read_text(encoding="utf-8"), "b")

    def test_absolute_path_is_not_prefixed(self) -> None:
        target = self.root / "absolu.txt"
        tool = FileTool(self._cfg(cwd=str(self.root)))
        result = tool.execute(
            {"action": "write", "path": str(target), "content": "absolu"}
        )
        self.assertTrue(result["written"])
        self.assertEqual(target.read_text(encoding="utf-8"), "absolu")

    def test_relative_path_outside_roots_is_denied(self) -> None:
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        tool = FileTool(self._cfg(cwd=other.name))
        risk, reason = tool.risk({"action": "read", "path": "note.txt"})
        self.assertEqual(risk, DENIED)
        self.assertIn("hors des racines", reason)

    def test_parent_traversal_still_checks_roots(self) -> None:
        child = self.root / "enfant"
        child.mkdir()
        tool = FileTool(self._cfg(roots=[child], cwd=str(child)))
        risk, reason = tool.risk({"action": "read", "path": "../note.txt"})
        self.assertEqual(risk, DENIED)
        self.assertIn("hors des racines", reason)

    def test_windows_drive_is_rejected_on_posix(self) -> None:
        if os.name == "nt":
            self.skipTest("chemin Windows natif")
        tool = FileTool(self._cfg(cwd=str(self.root)))
        risk, reason = tool.risk(
            {"action": "read", "path": r"C:\Windows\win.ini"}
        )
        self.assertEqual(risk, DENIED)
        self.assertIn("Windows", reason)

    def test_tilde_uses_home_not_cwd(self) -> None:
        tool = FileTool(self._cfg())
        with patch.dict(os.environ, {"HOME": str(self.root)}):
            result = tool.execute(
                {"action": "write", "path": "~/home.txt", "content": "home"}
            )
        self.assertTrue(result["written"])
        self.assertEqual((self.root / "home.txt").read_text(encoding="utf-8"), "home")

    def test_android_registry_uses_app_data_dir(self) -> None:
        cfg = self._cfg()
        env = EnvInfo.for_android(
            device_model="Pixel",
            android_version="15",
            app_data_dir=str(self.root),
        )
        registry = build_registry(cfg, env, personal_data_tools=[])
        files = registry.get("files")
        self.assertIsNotNone(files)
        result = files.execute(
            {"action": "write", "path": "android.txt", "content": "prive"}
        )
        self.assertTrue(result["written"])
        self.assertEqual((self.root / "android.txt").read_text(encoding="utf-8"), "prive")


if __name__ == "__main__":
    unittest.main()
