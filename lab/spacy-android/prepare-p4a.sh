#!/usr/bin/env bash
# Prepare the pinned python-for-android source used by this lab.
#
# The two local patches are required:
#   1. service_only does not define --orientation, but common/build.py reads it;
#   2. target `pip install .` must use --no-deps so spaCy does not pull host
#      wheels (numpy 2.5.4 and x86-64 OpenBLAS) into the Android bundle.
#
# This script is destructive only inside the generated .p4a-patched directory:
# it resets that clone to the pinned commit before applying the patch.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEST="${1:-$HERE/.p4a-patched}"
P4A_COMMIT="58d21141f17c889bf8585f5665921d72028f8831"
PATCH="$HERE/p4a-patches/0001-service-only-runtime-and-target-fixes.patch"

if [ ! -d "$DEST/.git" ]; then
  git clone https://github.com/kivy/python-for-android.git "$DEST"
fi

git -C "$DEST" fetch --tags origin
git -C "$DEST" checkout --force "$P4A_COMMIT"
git -C "$DEST" reset --hard "$P4A_COMMIT"
git -C "$DEST" apply "$PATCH"

echo "Patched p4a at $DEST"
echo "Set p4a.source_dir = $DEST in buildozer.spec (or use .p4a-patched"
echo "when running Buildozer from this directory), then run:"
echo "  buildozer -v android debug"
