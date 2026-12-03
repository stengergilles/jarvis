from __future__ import annotations

import re
import unittest
from pathlib import Path

import jarvis


ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "android/buildozer.spec"
KIVY_RECIPE = ROOT / "android/p4a-recipes/kivy/__init__.py"


class AndroidPackagingTests(unittest.TestCase):
    def test_android_version_matches_python_package(self) -> None:
        spec = SPEC.read_text(encoding="utf-8")
        version = re.search(r"^version\s*=\s*(\S+)\s*$", spec, re.MULTILINE)
        numeric = re.search(
            r"^android\.numeric_version\s*=\s*(\d+)\s*$", spec, re.MULTILINE
        )
        self.assertIsNotNone(version)
        self.assertIsNotNone(numeric)
        self.assertEqual(version.group(1), jarvis.__version__)
        expected_numeric = int(
            "10262" + f"{int(jarvis.__version__.rsplit('.', 1)[1]):02d}"
        )
        self.assertEqual(int(numeric.group(1)), expected_numeric)

    def test_kivy_recipe_does_not_pull_host_chardet(self) -> None:
        source = KIVY_RECIPE.read_text(encoding="utf-8")
        self.assertIn("python_depends", source)
        self.assertNotIn("'chardet'", source)


if __name__ == "__main__":
    unittest.main()
