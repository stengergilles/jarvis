#!/usr/bin/env bash
# Installe le paquet Termux:API et récupère l'APK Termux:API depuis F-Droid.
#
# Deux cas :
#   - Termux normal (non-root) : utilise `pkg install termux-api`.
#   - proot/root : `pkg` et `apt` refusent de tourner en root ; le script
#     télécharge alors le .deb officiel et l'extrait dans $PREFIX.
#
# L'APK doit être installé manuellement (Android demandera confirmation).
set -euo pipefail

say() { printf '\033[1;36m%s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m%s\033[0m\n' "$*" >&2; }
die() { printf '\033[1;31m%s\033[0m\n' "$*" >&2; exit 1; }

PREFIX="${PREFIX:-/data/data/com.termux/files/usr}"
REPO_BASE="${TERMUX_REPO_BASE:-https://packages.termux.dev/apt/termux-main}"
TMPBASE="${TMPDIR:-}"
if [ -z "$TMPBASE" ] || [ ! -d "$TMPBASE" ]; then
  TMPBASE="$PREFIX/tmp"
fi
mkdir -p "$TMPBASE"
TMP_DIR="$(mktemp -d "$TMPBASE/jarvis-termux-api.XXXXXX")"
trap 'rm -rf "$TMP_DIR"' EXIT

say "Jarvis — installation de Termux:API"

[ -d "$PREFIX" ] || die "Préfixe Termux introuvable: $PREFIX"

case "$(uname -m)" in
  aarch64|arm64) ARCH=aarch64 ;;
  armv7l|armv8l|arm) ARCH=arm ;;
  x86_64|amd64) ARCH=x86_64 ;;
  i686|i386) ARCH=i686 ;;
  *) die "Architecture non supportée: $(uname -m)" ;;
esac

install_cli_manual() {
  say "Installation manuelle du .deb termux-api ($ARCH)…"

  command -v curl >/dev/null 2>&1 || die "curl est requis pour l'installation manuelle."
  command -v python3 >/dev/null 2>&1 || die "python3 est requis pour l'installation manuelle."

  local meta version filename sha256 deb actual data_member src
  meta="$(curl -fsSL --retry 2 --max-time 60 \
    "$REPO_BASE/dists/stable/main/binary-$ARCH/Packages" \
    | python3 -c '
import sys
want = "termux-api"
for block in sys.stdin.read().split("\n\n"):
    lines = block.splitlines()
    if not lines or lines[0].strip() != "Package: " + want:
        continue
    fields = {}
    for line in lines:
        if ": " in line:
            key, value = line.split(": ", 1)
            fields[key] = value
    if "Version" in fields and "Filename" in fields and "SHA256" in fields:
        print(fields["Version"], fields["Filename"], fields["SHA256"], sep="\t")
        break
else:
    sys.exit(1)
')" || die "Impossible de trouver termux-api dans le dépôt Termux."

  IFS=$'\t' read -r version filename sha256 <<< "$meta"
  [ -n "$version" ] && [ -n "$filename" ] && [ -n "$sha256" ] \
    || die "Métadonnées termux-api invalides."

  deb="$TMP_DIR/termux-api_${version}_${ARCH}.deb"
  say "Téléchargement de termux-api $version…"
  curl -fL --retry 2 --max-time 120 -o "$deb" "$REPO_BASE/$filename"

  if command -v sha256sum >/dev/null 2>&1; then
    actual="$(sha256sum "$deb" | awk '{print $1}')"
  else
    actual="$(python3 -c 'import hashlib, sys; print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest())' "$deb")"
  fi
  [ "$actual" = "$sha256" ] || die "SHA256 invalide pour $deb"

  mkdir -p "$TMP_DIR/extract"
  if command -v dpkg-deb >/dev/null 2>&1; then
    dpkg-deb -x "$deb" "$TMP_DIR/extract"
  else
    command -v ar >/dev/null 2>&1 || die "Ni dpkg-deb ni ar ne sont disponibles."
    data_member="$(ar t "$deb" | grep -E '^data\.tar' | head -n 1)"
    [ -n "$data_member" ] || die "Archive .deb invalide."
    ar p "$deb" "$data_member" > "$TMP_DIR/$data_member"
    case "$data_member" in
      *.xz) tar -xJf "$TMP_DIR/$data_member" -C "$TMP_DIR/extract" ;;
      *.gz) tar -xzf "$TMP_DIR/$data_member" -C "$TMP_DIR/extract" ;;
      *.zst) tar --zstd -xf "$TMP_DIR/$data_member" -C "$TMP_DIR/extract" ;;
      *.bz2) tar -xjf "$TMP_DIR/$data_member" -C "$TMP_DIR/extract" ;;
      *) tar -xf "$TMP_DIR/$data_member" -C "$TMP_DIR/extract" ;;
    esac
  fi

  src="$TMP_DIR/extract/data/data/com.termux/files/usr"
  [ -d "$src" ] || die "Contenu de l'archive inattendu."
  cp -a "$src/." "$PREFIX/"
  hash -r

  warn "Paquet installé manuellement : il n'apparaît pas dans dpkg."
  warn "Une installation ultérieure via pkg peut remplacer ces fichiers."
}

say "1/3 Installation du paquet CLI termux-api…"
if [ "$(id -u)" -eq 0 ]; then
  say "root détecté : pkg/apt ne peuvent pas être utilisés."
  install_cli_manual
elif command -v pkg >/dev/null 2>&1; then
  if ! pkg install -y termux-api; then
    warn "pkg a échoué ; tentative d'installation manuelle…"
    install_cli_manual
  fi
else
  warn "pkg introuvable ; tentative d'installation manuelle…"
  install_cli_manual
fi

[ -x "$PREFIX/bin/termux-battery-status" ] \
  || die "termux-battery-status est absent après installation."

say "2/3 Vérification de l'application Termux:API…"
app_installed=false
if command -v pm >/dev/null 2>&1; then
  if pm list packages </dev/null 2>/dev/null | grep -qx 'package:com\.termux\.api'; then
    app_installed=true
  fi
fi

if [ "$app_installed" = true ]; then
  say "Application Termux:API déjà installée."
else
  command -v curl >/dev/null 2>&1 || die "curl est requis pour télécharger l'APK."
  command -v python3 >/dev/null 2>&1 || die "python3 est requis pour lire les métadonnées F-Droid."

  say "Récupération des métadonnées F-Droid…"
  api_json="$(curl -fsSL --retry 2 --max-time 30 https://f-droid.org/api/v1/packages/com.termux.api)"
  version="$(printf '%s' "$api_json" | python3 -c '
import json, sys
data = json.load(sys.stdin)
print(data.get("suggestedVersionCode") or data["packages"][0]["versionCode"])
')"

  dest="/sdcard/Download/termux-api.apk"
  if ! mkdir -p /sdcard/Download 2>/dev/null || [ ! -w /sdcard/Download ]; then
    dest="$HOME/termux-api.apk"
  fi
  say "Téléchargement de l'APK (version $version)…"
  curl -fL --retry 2 --max-time 180 -o "$dest" \
    "https://f-droid.org/repo/com.termux.api_${version}.apk"

  say "APK enregistré: $dest"
  say "Ouverture de l'installeur Android…"
  if command -v termux-open >/dev/null 2>&1; then
    timeout 20 termux-open "$dest" || warn "termux-open a échoué ; ouvre l'APK manuellement."
  else
    warn "termux-open absent. Ouvre l'APK manuellement depuis $dest"
  fi

  cat <<EOF

Action manuelle :
  1. Autorise Termux à installer des applications inconnues si demandé.
  2. Installe l'APK Termux:API.
  3. Ouvre l'application Termux:API une fois et accorde les permissions
     (batterie, SMS, téléphone, localisation, etc. selon ton usage).
  4. Relance ce script pour vérifier que l'app répond.

EOF
fi

say "3/3 Test de l'application…"
battery_out="$TMP_DIR/battery.json"
if timeout 20 "$PREFIX/bin/termux-battery-status" >"$battery_out" 2>&1; then
  head -c 500 "$battery_out"
  echo
  say "Termux:API répond."
else
  warn "La commande existe mais l'app ne répond pas encore."
  head -c 300 "$battery_out" 2>/dev/null || true
  echo
  warn "Ouvre Termux:API et accorde les permissions, puis réessaie."
fi

say "Terminé. Redémarre Jarvis (python3 -m jarvis) pour détecter les nouvelles actions."
