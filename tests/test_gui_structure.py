from __future__ import annotations

import ast
import unittest
from pathlib import Path


class GuiStructureTests(unittest.TestCase):
    """Le GUI n'est pas importable sans Kivy : vérifier sa structure à froid."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.path = Path(__file__).resolve().parents[1] / "jarvis" / "gui" / "app.py"
        cls.tree = ast.parse(cls.path.read_text(encoding="utf-8"))
        cls.classes = {
            node.name: node
            for node in cls.tree.body
            if isinstance(node, ast.ClassDef)
        }

    def test_root_widget_is_a_module_level_class(self) -> None:
        self.assertIn("RootWidget", self.classes)
        root = self.classes["RootWidget"]
        methods = {
            node.name
            for node in root.body
            if isinstance(node, ast.FunctionDef)
        }
        self.assertIn("__init__", methods)
        self.assertIn("send_current", methods)
        self.assertIn("set_status", methods)
        self.assertIn("set_backend", methods)
        backend_summary = {
            node.name
            for node in self.classes["JarvisApp"].body
            if isinstance(node, ast.FunctionDef)
        }
        self.assertIn("_backend_summary", backend_summary)

    def test_settings_popup_is_a_module_level_class(self) -> None:
        self.assertIn("ModelSettingsPopup", self.classes)
        popup = self.classes["ModelSettingsPopup"]
        methods = {
            node.name
            for node in popup.body
            if isinstance(node, ast.FunctionDef)
        }
        self.assertIn("_run_test", methods)
        self.assertIn("_save", methods)
        self.assertIn("_select_provider", methods)
        self.assertIn("_set_field_visible", methods)
        self.assertIn("_refresh_key_help", methods)

    def test_jarvis_app_can_resolve_root_widget_global(self) -> None:
        self.assertIn("JarvisApp", self.classes)
        build = next(
            node
            for node in self.classes["JarvisApp"].body
            if isinstance(node, ast.FunctionDef) and node.name == "build"
        )
        names = {
            node.id
            for node in ast.walk(build)
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
        }
        self.assertIn("RootWidget", names)


if __name__ == "__main__":
    unittest.main()
