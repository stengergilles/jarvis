#!/usr/bin/env bash
# Vérifie et accorde les permissions téléphone/personnelles de Jarvis via
# root Android (SMS, contacts, calendrier).
#
# Ce script ne lit aucune donnée et n'envoie aucun SMS.
# Il doit être lancé depuis Termux natif (hors proot) pour que `su` atteigne
# réellement le système Android.
set -euo pipefail

PACKAGE="org.gstenger.jarvis"
USER_ID="0"
MODE="check"
INCLUDE_READ=0
INCLUDE_PERSONAL=0
DRY_RUN=0
APK=""

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" >/dev/null 2>&1 && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/.." >/dev/null 2>&1 && pwd)"
DEFAULT_APK="$REPO_ROOT/android/bin/jarvis-0.2.57-arm64-v8a-debug.apk"
if [ ! -f "$DEFAULT_APK" ]; then
  DEFAULT_APK="$REPO_ROOT/android/bin/jarvis-0.2.8-arm64-v8a-debug.apk"
fi
if [ ! -f "$DEFAULT_APK" ]; then
  DEFAULT_APK="$REPO_ROOT/android/bin/jarvis-0.2.7-arm64-v8a-debug.apk"
fi

die() {
  printf 'ERREUR: %s\n' "$*" >&2
  exit 1
}

warn() {
  printf 'ATTENTION: %s\n' "$*" >&2
}

usage() {
  cat <<'EOF'
Usage :
  bash scripts/android-sms-permissions.sh [commande] [options]

Commandes :
  check       affiche l'état des permissions SMS (défaut)
  grant       accorde SEND_SMS
  reinstall   réinstalle l'APK puis accorde les permissions

Options :
  --read          ajoute READ_SMS et RECEIVE_SMS (APK 0.2.5+)
  --personal      ajoute READ_SMS, RECEIVE_SMS, READ_CONTACTS et
                  READ_CALENDAR (APK 0.2.5+)
  --apk CHEMIN    APK à utiliser avec la commande reinstall
  --package PKG   package Android (défaut : org.gstenger.jarvis)
  --user ID       utilisateur Android (défaut : 0)
  --dry-run       affiche les commandes sans les exécuter
  -h, --help      affiche cette aide

Exemples :
  bash scripts/android-sms-permissions.sh
  bash scripts/android-sms-permissions.sh grant
  bash scripts/android-sms-permissions.sh grant --read
  bash scripts/android-sms-permissions.sh grant --personal
  bash scripts/android-sms-permissions.sh reinstall --apk android/bin/jarvis-0.2.57-arm64-v8a-debug.apk

Remarque :
  SEND_SMS est une permission restreinte sur Android 15. Si `pm grant`
  échoue, il faut d'abord whitelister les permissions restreintes, réinstaller
  via `pm install`, ou passer par une APK `priv-app`.
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    check|grant|reinstall)
      MODE="$1"
      shift
      ;;
    --read)
      INCLUDE_READ=1
      shift
      ;;
    --personal)
      INCLUDE_READ=1
      INCLUDE_PERSONAL=1
      shift
      ;;
    --apk)
      [ "$#" -ge 2 ] || die "--apk attend un chemin"
      APK="$2"
      shift 2
      ;;
    --package)
      [ "$#" -ge 2 ] || die "--package attend un nom de package"
      PACKAGE="$2"
      shift 2
      ;;
    --user)
      [ "$#" -ge 2 ] || die "--user attend un identifiant"
      USER_ID="$2"
      shift 2
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      die "option ou commande inconnue: $1 (voir --help)"
      ;;
  esac
done

[[ "$PACKAGE" =~ ^[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)+$ ]] \
  || die "nom de package invalide: $PACKAGE"
[[ "$USER_ID" =~ ^[0-9]+$ ]] \
  || die "identifiant utilisateur invalide: $USER_ID"
[ -n "$APK" ] || APK="$DEFAULT_APK"

if [ -n "${PROOT_TMP_DIR:-}" ]; then
  warn "PROOT_TMP_DIR est défini : le root Android réel peut être indisponible."
fi

SU_BIN="$(command -v su 2>/dev/null || true)"
if [ -z "$SU_BIN" ]; then
  for candidate in /system/bin/su /system/xbin/su /sbin/su; do
    if [ -x "$candidate" ]; then
      SU_BIN="$candidate"
      break
    fi
  done
fi

root_cmd() {
  local cmd="$1"
  # Termux peut exporter LD_LIBRARY_PATH/LD_PRELOAD vers le shell root.
  # Les binaires système (surtout `cmd`, utilisé par `pm`) échouent alors
  # avec « Failed transaction ». On repart d'un environnement système.
  local wrapped="unset LD_LIBRARY_PATH LD_PRELOAD; PATH=/system/bin:/system/xbin:/vendor/bin; export PATH; $cmd"

  if [ "$DRY_RUN" -eq 1 ]; then
    printf '[dry-run] su -c %q\n' "$wrapped" >&2
    return 0
  fi
  if [ -n "$SU_BIN" ]; then
    "$SU_BIN" -c "$wrapped"
  else
    /system/bin/sh -c "$wrapped"
  fi
}

probe_root() {
  [ "$DRY_RUN" -eq 1 ] && return 0

  local out
  out="$(root_cmd "/system/bin/dumpsys package $PACKAGE" 2>&1 || true)"

  if printf '%s\n' "$out" | grep -Eqi 'Permission Denial|SecurityException|permission denied|not found'; then
    die "root Android réel indisponible (proot ?). Lance ce script depuis Termux natif."
  fi
  if printf '%s\n' "$out" | grep -q 'Unable to find package'; then
    die "package non installé: $PACKAGE"
  fi
  if [ -z "$out" ]; then
    die "aucune réponse de dumpsys; root Android indisponible ?"
  fi
}

show_state() {
  local state appops

  if [ "$DRY_RUN" -eq 1 ]; then
    echo "=== Commandes de diagnostic (dry-run) ==="
    root_cmd "/system/bin/pm path $PACKAGE"
    root_cmd "/system/bin/dumpsys package $PACKAGE"
    root_cmd "/system/bin/cmd appops get $PACKAGE"
    return 0
  fi

  echo "=== Package ==="
  root_cmd "/system/bin/pm path $PACKAGE" || true

  echo
  echo "=== Permissions téléphone et personnelles ==="
  state="$(root_cmd "/system/bin/dumpsys package $PACKAGE" 2>&1 || true)"
  if printf '%s\n' "$state" | grep -Eq 'SEND_SMS|READ_SMS|RECEIVE_SMS|READ_CONTACTS|READ_CALENDAR'; then
    printf '%s\n' "$state" | grep -E 'SEND_SMS|READ_SMS|RECEIVE_SMS|READ_CONTACTS|READ_CALENDAR'
  else
    echo "aucune permission SMS/contacts/calendrier déclarée dans le package"
  fi

  echo
  echo "=== AppOps SMS ==="
  appops="$(root_cmd "/system/bin/cmd appops get $PACKAGE" 2>&1 || true)"
  if printf '%s\n' "$appops" | grep -Eiq 'sms'; then
    printf '%s\n' "$appops" | grep -Ei 'sms'
  else
    echo "aucune AppOp SMS visible"
  fi
}

grant_one() {
  local short_name="$1"
  local permission="android.permission.$short_name"
  local output rc

  echo "→ $permission"
  if [ "$DRY_RUN" -eq 1 ]; then
    root_cmd "/system/bin/pm grant --user $USER_ID $PACKAGE $permission"
    echo "  (dry-run)"
    return 0
  fi

  set +e
  output="$(root_cmd "/system/bin/pm grant --user $USER_ID $PACKAGE $permission" 2>&1)"
  rc=$?
  set -e

  if [ -n "$output" ]; then
    printf '%s\n' "$output"
  fi

  if [ "$rc" -eq 0 ]; then
    echo "  accordée (ou déjà accordée)"
    return 0
  fi

  echo "  ÉCHEC"
  FAILED=1
  if printf '%s\n' "$output" | grep -q 'Failed transaction'; then
    warn "échec Binder de \`cmd\` : ce n'est pas un refus de permission."
    warn "Vérifie que tu n'es pas dans proot et relance depuis Termux natif."
    warn "Si l'échec persiste, le grant peut être fait via l'interface Android."
  fi
}

grant_permissions() {
  local permissions=(SEND_SMS)
  if [ "$INCLUDE_READ" -eq 1 ]; then
    permissions+=(READ_SMS RECEIVE_SMS)
    warn "READ_SMS et RECEIVE_SMS doivent être déclarées dans l'APK (0.2.5+)."
  fi
  if [ "$INCLUDE_PERSONAL" -eq 1 ]; then
    permissions+=(READ_CONTACTS READ_CALENDAR)
    warn "READ_CONTACTS et READ_CALENDAR doivent être déclarées dans l'APK (0.2.5+)."
  fi

  FAILED=0
  for permission in "${permissions[@]}"; do
    grant_one "$permission"
  done

  echo
  show_state

  if [ "$FAILED" -ne 0 ]; then
    cat >&2 <<'EOF'

Au moins une permission n'a pas pu être accordée.
Pistes, dans l'ordre :
  1. réinstaller via `pm install` pour whitelister les permissions restreintes ;
  2. vérifier que la permission est bien déclarée dans le manifeste ;
  3. si Android refuse encore, passer par une APK `priv-app` via Magisk.
EOF
    exit 1
  fi
}

probe_root

case "$MODE" in
  check)
    show_state
    ;;
  grant)
    grant_permissions
    ;;
  reinstall)
    [ -f "$APK" ] || die "APK introuvable: $APK"
    printf -v APK_Q '%q' "$APK"
    echo "Réinstallation de $APK"
    root_cmd "/system/bin/pm install -r --user $USER_ID $APK_Q" \
      || die "pm install a échoué"
    grant_permissions
    ;;
esac
