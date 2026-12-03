#!/usr/bin/env bash
# Raccroche l'appel téléphonique en cours.
#
# À lancer depuis Termux Android (pas depuis un conteneur Ubuntu/proot),
# car INJECT_EVENTS est une permission signature : Termux ne peut pas
# l'obtenir, mais root peut exécuter /system/bin/input.
set -euo pipefail

if ! command -v su >/dev/null 2>&1; then
  echo "su introuvable : root Android nécessaire." >&2
  exit 1
fi

ROOT_UID="$(
  su -c '/system/bin/cat /proc/self/status' 2>/dev/null \
    | awk '/^Uid:/ {print $2; exit}' \
    || true
)"

if [ "$ROOT_UID" != "0" ]; then
  cat >&2 <<EOF
Ce shell n'a pas le root Android (UID vu : ${ROOT_UID:-inconnu}).
Lance ce script depuis Termux Android, pas depuis Ubuntu/proot.
EOF
  exit 1
fi

su -c '/system/bin/input keyevent 6'
echo "Commande de raccrochage envoyée."
