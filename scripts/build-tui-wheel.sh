#!/usr/bin/env bash
set -euo pipefail

# Construit une wheel TUI pour une cible donnée.
#   PLATFORM_TAG=linux_aarch64 scripts/build-tui-wheel.sh
#   PLATFORM_TAG=manylinux_2_28_x86_64 scripts/build-tui-wheel.sh
#   PLATFORM_TAG= scripts/build-tui-wheel.sh   # py3-none-any
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${PYTHON:-python3}"
PLATFORM_TAG="${PLATFORM_TAG:-}"
OUT="${OUT:-$ROOT/dist/tui}"

"$PYTHON" "$ROOT/scripts/check-version.py"
"$PYTHON" -m pip install -q --upgrade build wheel
mkdir -p "$OUT"
find "$OUT" -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +
"$PYTHON" -m build --wheel --outdir "$OUT" "$ROOT"
wheel="$(find "$OUT" -maxdepth 1 -name '*.whl' | head -1)"
if [[ -z "$wheel" ]]; then
  echo "Aucune wheel produite." >&2
  exit 1
fi
if [[ -n "$PLATFORM_TAG" ]]; then
  "$PYTHON" -m wheel tags --platform-tag "$PLATFORM_TAG" --remove "$wheel"
  wheel="$(find "$OUT" -maxdepth 1 -name '*.whl' | head -1)"
fi
sha256sum "$wheel" > "$wheel.sha256"
echo "Wheel: $wheel"
cat "$wheel.sha256"
