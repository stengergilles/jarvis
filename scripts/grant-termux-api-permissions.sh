#!/usr/bin/env bash
# Accorde à Termux:API les permissions nécessaires aux outils phone de Jarvis.
#
# IMPORTANT : ce script doit être lancé depuis Termux Android, PAS depuis
# un conteneur Ubuntu/proot. Dans un proot, /usr/bin/su est un faux root local
# et les commandes Android voient toujours l'UID de Termux (10241).
#
# Usage :
#   ./scripts/grant-termux-api-permissions.sh
#
# Le téléphone doit être rooté (Magisk/KernelSU/APatch). Le script ne modifie
# que les permissions de com.termux.api ; il n'envoie aucun SMS et ne lance
# aucun appel.
set -euo pipefail

PACKAGE="com.termux.api"
CMD="/system/bin/cmd"
DUMPSYS="/system/bin/dumpsys"
FAILED=0

if ! command -v su >/dev/null 2>&1; then
  echo "su introuvable : les droits root Android sont nécessaires." >&2
  exit 1
fi

# id -u peut mentir dans un proot. On lit l'UID réel du noyau Android.
ROOT_UID="$(
  su -c '/system/bin/cat /proc/self/status' 2>/dev/null \
    | awk '/^Uid:/ {print $2; exit}' \
    || true
)"

if [ "$ROOT_UID" != "0" ]; then
  cat >&2 <<EOF
Ce shell n'a pas le root Android.

UID Android vu par su : ${ROOT_UID:-inconnu} (attendu : 0)
Le binaire su utilisé est probablement /usr/bin/su, un faux root de proot.

Fais ceci :
  1. quitte le conteneur Ubuntu/proot avec : exit
  2. depuis Termux Android :
       cd ~/jarvis
       ./scripts/grant-termux-api-permissions.sh

Si tu es déjà dans Termux, vérifie que ton root manager (Magisk/KernelSU)
autorise bien Termux, et que su n'est pas un su de conteneur.
EOF
  exit 1
fi

# Vérification du paquet sans passer par le pm du proot.
if ! "$CMD" package path --user 0 "$PACKAGE" 2>/dev/null \
  | tr -d '\r' \
  | grep -q '^package:'; then
  echo "$PACKAGE introuvable pour l'utilisateur 0. Installe Termux:API." >&2
  exit 1
fi

grant_runtime() {
  local permission="$1"
  if su -c "$CMD package grant --user 0 $PACKAGE $permission" >/dev/null 2>&1; then
    printf '  [OK]    %s\n' "$permission"
  else
    printf '  [ECHEC] %s\n' "$permission" >&2
    FAILED=$((FAILED + 1))
  fi
}

set_appop() {
  local op="$1"
  local mode="${2:-allow}"
  if su -c "$CMD appops set --user 0 $PACKAGE $op $mode" >/dev/null 2>&1; then
    printf '  [OK]    appop %s=%s\n' "$op" "$mode"
  else
    printf '  [ECHEC] appop %s=%s\n' "$op" "$mode" >&2
    FAILED=$((FAILED + 1))
  fi
}

echo "== Permissions runtime =="
grant_runtime android.permission.READ_PHONE_STATE
grant_runtime android.permission.SEND_SMS
grant_runtime android.permission.CALL_PHONE
grant_runtime android.permission.ACCESS_COARSE_LOCATION
grant_runtime android.permission.ACCESS_FINE_LOCATION

echo
echo "== Accès spéciaux / appops =="
set_appop WRITE_SETTINGS allow
set_appop COARSE_LOCATION allow
set_appop FINE_LOCATION allow

echo
echo "== Vérification =="
su -c "$DUMPSYS package $PACKAGE" 2>/dev/null \
  | grep -E 'android.permission.(READ_PHONE_STATE|SEND_SMS|CALL_PHONE|ACCESS_FINE_LOCATION|ACCESS_COARSE_LOCATION)' -A2 \
  || true

for op in WRITE_SETTINGS FINE_LOCATION COARSE_LOCATION; do
  printf '%s: ' "$op"
  su -c "$CMD appops get --user 0 $PACKAGE $op" 2>/dev/null | tr '\n' ' ' || true
  echo
done

echo
if [ "$FAILED" -ne 0 ]; then
  echo "$FAILED opération(s) ont échoué." >&2
  exit 1
fi

cat <<'EOF'
Terminé.

Tests manuels utiles :
  termux-location -r last
  termux-brightness 50

Le script n'envoie aucun SMS et ne lance aucun appel.
EOF
