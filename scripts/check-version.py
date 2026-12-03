#!/usr/bin/env python3
"""Fail if the Python package and the Android build do not share a version."""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def read_version() -> str:
    text = (ROOT / "jarvis" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    if not match:
        raise SystemExit("version introuvable dans jarvis/__init__.py")
    return match.group(1)


def main() -> int:
    version = read_version()
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    spec = (ROOT / "android" / "buildozer.spec").read_text(encoding="utf-8")
    match = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, re.MULTILINE)
    py_version = match.group(1) if match else None
    match = re.search(r'^version\s*=\s*(\S+)', spec, re.MULTILINE)
    spec_version = match.group(1).strip() if match else None
    errors = []
    if py_version != version:
        errors.append(f"pyproject.toml={py_version} != jarvis={version}")
    if spec_version != version:
        errors.append(f"buildozer.spec={spec_version} != jarvis={version}")
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(f"version cohérente: {version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
