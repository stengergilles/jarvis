#!/usr/bin/env bash
set -euo pipefail

# Installation de la wheel TUI Jarvis dans Termux.
# Les dépendances natives (spaCy, thinc, blis, etc.) ne sont pas embarquées
# dans la wheel générique. Installe-les avec les paquets Termux/TUR ou un
# wheelhouse Android dédié.
WHEEL="${1:?usage: install-termux.sh jarvis_tui_termux.whl}"
python -m pip install --no-deps "$WHEEL"
echo
echo "Wheel Jarvis installée. Vérifie les dépendances natives :"
echo "  python -c 'import spacy, thinc, numpy'"
echo "  jarvis --version"
echo "  jarvis --selftest"
