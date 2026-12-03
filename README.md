# Jarvis

Agent personnel en Python, avec TUI et APK Android. Le backend LLM est une API
compatible OpenAI ; l'APK est API-only et ne contient aucun runtime LLM local.

## Backend LLM

Fournisseurs supportés :

```text
OpenRouter
API compatible OpenAI Chat Completions
```

La clé API est stockée dans la configuration privée (`0600`), jamais dans le
dépôt ni dans l'APK.

## Installation TUI

```bash
python -m venv .venv
. .venv/bin/activate
python -m pip install -U pip
python -m pip install -e .
jarvis --selftest
jarvis
```

Configuration :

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

## APK Android

L'APK est construite par GitHub Actions. Guide complet :
`docs/GITHUB_CI.md`.

Le workflow :

```text
.github/workflows/build-apk.yml
```

Il produit :

```text
jarvis-apk-<version>
```

L'APK ne contient :

- ni backend LLM local ;
- ni tunnel SSH ;
- ni modèle GGUF ;
- ni runtime `llama.cpp` ;
- ni clé SSH ou clé API.

## TUI multi-cibles

Workflow :

```text
.github/workflows/build-tui.yml
```

Artefacts :

```text
jarvis-tui-linux-x86_64-<version>
jarvis-tui-proot-aarch64-<version>
jarvis-tui-termux-<version>
```

Les trois artefacts utilisent la même version source. Le paquet Termux est une
wheel Python générique ; les dépendances natives spaCy doivent venir de
Termux/TUR ou d'un wheelhouse Android dédié.

## Version

```text
0.2.75
```

La cohérence est vérifiée par :

```bash
python scripts/check-version.py
```

## Tests

```bash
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
