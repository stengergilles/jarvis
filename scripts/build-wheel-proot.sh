#!/usr/bin/env bash
# Construit une wheel Linux aarch64/PRoot SANS runtime LLM embarqué.
#
# Cette wheel est destinée à un PRoot Ubuntu/Debian aarch64 qui utilise une
# API compatible OpenAI et le parser spaCy installé par pip. Elle ne contient
# aucun binaire natif : le tag `py3-none-linux_aarch64` évite seulement de
# l'installer par erreur sur une autre plateforme.
#
# Prérequis dans le Python de build (idéalement un venv) :
#   python3 -m pip install build wheel
#
# Usage :
#   scripts/build-wheel-proot.sh
#   PYTHON=/chemin/venv/bin/python scripts/build-wheel-proot.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${PYTHON:-python3}"
DIST="${DIST:-$ROOT/dist}"
PLATFORM_TAG="${PLATFORM_TAG:-linux_aarch64}"

"$PYTHON" - <<'PY'
import platform
import sys

if not sys.platform.startswith("linux"):
    raise SystemExit(
        f"Ce build doit être lancé sous Linux aarch64/PRoot, pas {sys.platform}."
    )
machine = platform.machine().lower()
if machine not in {"aarch64", "arm64"}:
    raise SystemExit(
        f"Ce build doit être lancé sur aarch64/PRoot, pas {machine}."
    )
PY

if ! "$PYTHON" -m build --version >/dev/null 2>&1; then
  echo "Le module build est requis : $PYTHON -m pip install build wheel" >&2
  exit 1
fi
if ! "$PYTHON" -m wheel --help >/dev/null 2>&1; then
  echo "Le module wheel est requis : $PYTHON -m pip install build wheel" >&2
  exit 1
fi

# Une wheel PRoot ne doit embarquer aucun runtime natif : le LLM vient d'une
# API distante et spaCy est installé par pip. Si un runtime a été préparé
# localement, on refuse pour ne pas produire une wheel trompeuse.
extra_runtime=""
if [[ -d "$ROOT/jarvis/_runtime" ]]; then
  extra_runtime="$(
    find "$ROOT/jarvis/_runtime" -type f ! -name README.md -print -quit
  )"
fi
if [[ -n "$extra_runtime" ]]; then
  echo "Runtime embarqué détecté : $extra_runtime" >&2
  echo "Cette wheel ne doit contenir aucun binaire LLM local." >&2
  exit 1
fi

tmp="$(mktemp -d "${TMPDIR:-/tmp}/jarvis-proot-wheel.XXXXXX")"
trap 'rm -rf "$tmp"' EXIT

# Un ancien build/ peut contenir les modules du runtime local supprimé ;
# setuptools le réutilise et produirait une wheel trompeuse.
rm -rf "$ROOT/build" "$ROOT/jarvis_agent.egg-info"

cd "$ROOT"
"$PYTHON" -m build --wheel --no-isolation --outdir "$tmp"

wheel="$(find "$tmp" -maxdepth 1 -name '*.whl' | head -1)"
if [[ -z "$wheel" ]]; then
  echo "Aucune wheel produite." >&2
  exit 1
fi

# Le code est pur Python, mais on cible explicitement Linux aarch64 pour
# distinguer cette wheel de la wheel x86_64 avec runtime.
"$PYTHON" -m wheel tags --platform-tag "$PLATFORM_TAG" --remove "$wheel"
wheel="$(find "$tmp" -maxdepth 1 -name '*.whl' | head -1)"

"$PYTHON" - "$wheel" <<'PY'
import sys
import zipfile
from pathlib import Path

wheel = Path(sys.argv[1])
with zipfile.ZipFile(wheel) as archive:
    names = archive.namelist()
    native = [
        name
        for name in names
        if name.endswith(".so")
        or name.endswith(".so.1")
        or name.endswith("/llama-server")
    ]
    if native:
        raise SystemExit(f"Binaire natif inattendu dans la wheel : {native}")
    forbidden = [
        name
        for name in names
        if name.startswith("jarvis/runtime/")
        or (name.startswith("jarvis/_runtime/") and not name.endswith("README.md"))
        or name.endswith("memory_guard.py")
        or name.endswith("battery.py")
    ]
    if forbidden:
        raise SystemExit(f"Module de runtime local inattendu : {forbidden}")
    if not any(name.endswith(".dist-info/WHEEL") for name in names):
        raise SystemExit("WHEEL manquant")
print(f"Contenu vérifié : {len(names)} entrées, aucun binaire ni runtime local.")
PY

mkdir -p "$DIST"
cp -f "$wheel" "$DIST/"
(
  cd "$DIST"
  sha256sum "$(basename "$wheel")" > "$(basename "$wheel").sha256"
)

echo "Wheel PRoot prête : $DIST/$(basename "$wheel")"
cat "$DIST/$(basename "$wheel").sha256"
