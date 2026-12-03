# Jarvis

[![Build APK](https://github.com/stengergilles/jarvis/actions/workflows/build-apk.yml/badge.svg)](https://github.com/stengergilles/jarvis/actions/workflows/build-apk.yml)
[![Build TUI](https://github.com/stengergilles/jarvis/actions/workflows/build-tui.yml/badge.svg)](https://github.com/stengergilles/jarvis/actions/workflows/build-tui.yml)
[![Release](https://img.shields.io/github/v/release/stengergilles/jarvis?label=release)](https://github.com/stengergilles/jarvis/releases/latest)

Agent personnel en Python, avec TUI et APK Android. Le backend LLM est une API
compatible OpenAI ; l'APK est API-only et ne contient aucun runtime LLM local.

## Release courante

```text
v0.2.75
```

Elle contient :

```text
APK Android arm64
TUI Linux x86_64
TUI Linux aarch64 / PRoot
TUI Termux
```

## Installation depuis la release

Téléchargement avec GitHub CLI :

```bash
mkdir -p jarvis-0.2.75
gh release download v0.2.75 \
  --repo stengergilles/jarvis \
  -D jarvis-0.2.75
cd jarvis-0.2.75
sha256sum -c SHA256SUMS
```

Ou depuis la page GitHub :

```text
https://github.com/stengergilles/jarvis/releases/latest
```

### APK Android

Télécharger :

```text
jarvis-0.2.75-arm64-v8a-debug.apk
```

Vérifier :

```bash
sha256sum -c SHA256SUMS --ignore-missing
```

Installer :

```bash
termux-open jarvis-0.2.75-arm64-v8a-debug.apk
```

ou ouvrir le fichier depuis le gestionnaire de fichiers Android.
L'installation nécessite l'autorisation « installer des applications inconnues »
pour le gestionnaire de fichiers ou Termux.

### TUI Linux x86_64

```bash
python -m venv .venv
. .venv/bin/activate
python -m pip install -U pip
python -m pip install jarvis_agent-0.2.75-py3-none-manylinux_2_28_x86_64.whl
jarvis --selftest
jarvis
```

### TUI Linux aarch64 / PRoot

Dans Ubuntu PRoot aarch64 :

```bash
python -m venv .venv
. .venv/bin/activate
python -m pip install -U pip
python -m pip install jarvis_agent-0.2.75-py3-none-linux_aarch64.whl
jarvis --selftest
```

### TUI Termux

```bash
bash install-termux.sh jarvis_agent-0.2.75-py3-none-any.whl
```

La wheel Jarvis est pure Python. Les dépendances natives (`spacy`, `thinc`,
`blis`, etc.) doivent être fournies par Termux/TUR ou un wheelhouse Android
dédié.

## Configuration

```bash
jarvis --config /chemin/config.json
# ou
/model
```

Fichier minimal :

```json
{
  "llm_provider": "openrouter",
  "llm_base_url": "https://openrouter.ai/api/v1",
  "llm_model": "openrouter/auto",
  "llm_api_key": "sk-..."
}
```

La clé API est stockée dans la configuration privée (`0600`), jamais dans le
dépôt ni dans l'APK.

## CI

Derniers builds validés :

```text
Build APK #47064853351 : success — 24m02s
Build TUI #47061710299 : success — 1m32s
```

Workflows :

```text
.github/workflows/build-apk.yml   → APK
.github/workflows/build-tui.yml   → wheels TUI x86_64, aarch64, Termux
```

Guide complet : `docs/GITHUB_CI.md`.

## Tests

```bash
python scripts/check-version.py
python -m unittest discover -s tests -q
```

Certains tests nécessitent les dépendances de développement (`spacy`, `certifi`,
etc.) et un environnement Linux compatible.

## Structure

```text
jarvis/                  code de l'agent, TUI, GUI, outils
android/                 projet python-for-android / Buildozer
.github/workflows/       APK et TUI
poc/facts_relations/     POC mémoire de faits (Kaggle pour les LLM)
scripts/                 builds et diagnostics
docs/                    architecture, packaging, CI
```

## POC faits et relations

Le POC est séparé de l'agent principal. Les appels LLM du POC doivent être
exécutés sur **Kaggle**, pas dans la CI de build ni dans l'APK.

Voir :

```text
poc/facts_relations/README.md
poc/facts_relations/KAGGLE.md
```
