# Packaging

## Principe

Le dépôt produit trois familles d'artefacts à partir de la même version source :

```text
APK Android
TUI Linux x86_64
TUI Linux aarch64 / PRoot
TUI Termux
```

Aucun artefact ne contient de modèle GGUF, de runtime `llama.cpp`, de tunnel
SSH, de fournisseur auto-hébergé ou de clé API.

## GitHub Actions

```text
.github/workflows/build-apk.yml   → APK
.github/workflows/build-tui.yml   → wheels TUI x86_64, aarch64, Termux
```

La version est vérifiée avant chaque job :

```bash
python scripts/check-version.py
```

## APK

Voir `android/README.md`.

## TUI Linux / PRoot

```bash
PLATFORM_TAG=linux_aarch64 scripts/build-tui-wheel.sh
```

ou :

```bash
PLATFORM_TAG=manylinux_2_28_x86_64 scripts/build-tui-wheel.sh
```

Le workflow utilise :

```text
ubuntu-24.04       pour x86_64
ubuntu-24.04-arm   pour aarch64/PRoot
```

## TUI Termux

Le job `termux` construit une wheel Python générique dans
`termux/termux-docker:aarch64` sur un runner ARM64.

La wheel Jarvis est pure Python. Les dépendances natives (`spacy`, `thinc`,
`blis`, etc.) ne sont pas embarquées et doivent être fournies par Termux/TUR
ou un wheelhouse Android dédié.

## Clés et secrets

Aucune clé n'est nécessaire à la CI de build. La clé API est saisie au runtime
et stockée dans la configuration privée de l'application en `0600`.
