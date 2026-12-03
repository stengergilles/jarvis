# Architecture

## Composants

```text
jarvis/
  agent.py          boucle LLM et outils
  api_llm.py        client API compatible OpenAI / OpenRouter
  session.py        session TUI/GUI
  cli.py            TUI
  gui/              APK Kivy
  commands.py       commandes /
  tools/            outils Android, fichiers, recherche, météo, news
  memory*.py        mémoire composite
  facts.py          faits SQLite
```

## Backend LLM

Un seul type de backend distant :

```text
API compatible OpenAI Chat Completions
```

Fournisseurs :

```text
OpenRouter
API compatible OpenAI
```

Pas de runtime LLM local, pas de serveur auto-hébergé, pas de tunnel SSH.

## Flux d'un tour

```text
mémoire composite
→ dispatcher déterministe
→ agent LLM API
→ outils avec confirmation/risque
→ vérification de réponse
```

## APK

Le GUI Kivy appelle la même session que la TUI. Les réglages Android écrivent
la configuration dans le stockage privé de l'application. La clé API n'est
jamais dans l'APK.

## Builds

```text
GitHub Actions
  build-apk.yml   APK
  build-tui.yml   TUI x86_64 / aarch64 / Termux
```

Toutes les builds vérifient la même version source.

## POC faits et relations

Le POC est dans `poc/facts_relations/`. Les appels LLM du POC sont exécutés sur
Kaggle, pas dans l'APK ni dans la CI de packaging.
