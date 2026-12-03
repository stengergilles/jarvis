#!/usr/bin/env bash
set -euo pipefail

# Ouvre l'APK Jarvis dans l'installeur Android depuis Termux.
#
# À lancer de préférence dans Termux natif, pas dans le proot Ubuntu :
#   bash ~/jarvis/scripts/install-apk-termux.sh
#
# Le script active allow-external-apps=true dans ~/.termux/termux.properties,
# car sans cela le fournisseur de contenu de Termux refuse de donner l'APK à
# l'installeur Android. L'installeur affiche alors « Problème lors de l'analyse
# du package ».
#
# Après l'installation, restaure la configuration d'origine :
#   bash ~/jarvis/scripts/install-apk-termux.sh --restore

TERMUX_HOME="${TERMUX_HOME:-/data/data/com.termux/files/home}"
TERMUX_PREFIX="${PREFIX:-/data/data/com.termux/files/usr}"
PROP="$TERMUX_HOME/.termux/termux.properties"
BACKUP="$PROP.bak-jarvis"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEFAULT_APK="$SCRIPT_DIR/../android/bin/jarvis-0.2.57-arm64-v8a-debug.apk"
if [ ! -f "$DEFAULT_APK" ]; then
    echo "ERREUR : APK 0.2.57 introuvable : $DEFAULT_APK" >&2
    exit 1
fi
DOWNLOAD_DIR="/sdcard/Download"
EXPECTED_SHA256="460f597f9c8a162d4bdc186f4987db523b58fd21daaf27d261185798adb3d6e0"

termux_open() {
    if command -v termux-open >/dev/null 2>&1; then
        termux-open "$@"
    elif [ -x "$TERMUX_PREFIX/bin/termux-open" ]; then
        "$TERMUX_PREFIX/bin/termux-open" "$@"
    else
        echo "ERREUR : termux-open introuvable. Installe Termux:API." >&2
        return 1
    fi
}

reload_settings() {
    if command -v termux-reload-settings >/dev/null 2>&1; then
        termux-reload-settings || true
    elif [ -x "$TERMUX_PREFIX/bin/termux-reload-settings" ]; then
        "$TERMUX_PREFIX/bin/termux-reload-settings" || true
    else
        echo "Relance Termux pour appliquer termux.properties." >&2
    fi
}

if [ "${1:-}" = "--restore" ]; then
    if [ -f "$BACKUP" ]; then
        cp -p "$BACKUP" "$PROP"
        reload_settings
        echo "Configuration Termux restaurée depuis $BACKUP"
    else
        echo "Aucune sauvegarde trouvée : $BACKUP"
    fi
    exit 0
fi

APK="${1:-$DEFAULT_APK}"

if [ ! -f "$APK" ]; then
    echo "ERREUR : APK introuvable : $APK" >&2
    exit 1
fi

echo "APK : $APK"
if command -v sha256sum >/dev/null 2>&1; then
    ACTUAL_SHA256="$(sha256sum "$APK" | awk '{print $1}')"
    echo "SHA-256 : $ACTUAL_SHA256"
    if [ "$ACTUAL_SHA256" != "$EXPECTED_SHA256" ]; then
        echo "ERREUR : le SHA-256 ne correspond pas à l'APK 0.2.57 attendue." >&2
        exit 1
    fi
fi

mkdir -p "$TERMUX_HOME/.termux"
if [ ! -f "$BACKUP" ] && [ -f "$PROP" ]; then
    cp -p "$PROP" "$BACKUP"
fi

# Autorise l'installeur Android à lire l'APK via le ContentProvider Termux.
if [ -f "$PROP" ] && grep -qE '^[[:space:]]*allow-external-apps[[:space:]]*=' "$PROP"; then
    sed -i -E 's/^[[:space:]]*allow-external-apps[[:space:]]*=.*/allow-external-apps = true/' "$PROP"
else
    TMP_PROP="$(mktemp)"
    {
        echo 'allow-external-apps = true'
        [ -f "$PROP" ] && cat "$PROP"
    } > "$TMP_PROP"
    cat "$TMP_PROP" > "$PROP"
    rm -f "$TMP_PROP"
fi

reload_settings
sleep 1

# Copie de secours dans le stockage partagé. L'installeur peut aussi être
# ouvert directement depuis l'APK d'origine grâce à allow-external-apps.
if [ -d "$DOWNLOAD_DIR" ] && [ -w "$DOWNLOAD_DIR" ]; then
    DEST="$DOWNLOAD_DIR/$(basename "$APK")"
    cp -f "$APK" "$DEST"
    chmod 644 "$DEST" 2>/dev/null || true
    if command -v sha256sum >/dev/null 2>&1; then
        DEST_SHA256="$(sha256sum "$DEST" | awk '{print $1}')"
        echo "Copie : $DEST ($DEST_SHA256)"
    else
        echo "Copie : $DEST"
    fi
    OPEN_TARGET="$DEST"
else
    echo "Stockage partagé non accessible ; ouverture depuis Termux."
    OPEN_TARGET="$APK"
fi

echo "Ouverture de l'installeur Android..."
termux_open --content-type application/vnd.android.package-archive "$OPEN_TARGET"

cat <<'EOF'

L'écran d'installation Android doit s'afficher.
- Appuie sur « Installer ».
- Si Play Protect prévient : « Installer quand même ».
- Si l'analyse échoue encore : redémarre complètement Termux
  (force stop depuis Paramètres Android), puis relance ce script.
- Pour revenir à la configuration Termux d'origine :
  bash ~/jarvis/scripts/install-apk-termux.sh --restore

SMS et appels : ne pas tester sans accord explicite.
EOF
