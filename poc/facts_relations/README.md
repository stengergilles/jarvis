# POC — mémoire de faits et relations

Ce répertoire est l'emplacement définitif du POC. Il ne doit plus être placé
sous `/tmp`.

## Règle actuelle

```text
code POC          : dans ce répertoire
appels LLM        : Kaggle uniquement
build APK/TUI     : GitHub Actions
APK/TUI runtime   : API compatible OpenAI, sans LLM de build
```

## État historique

Le premier POC a été développé sous :

```text
/tmp/opencode/facts_relations_poc
```

Ce répertoire a été supprimé par le nettoyage de `/tmp`, mais le code a été
retrouvé dans la base de sessions OpenCode et récupéré dans :

```text
code/
```

La récupération est décrite dans `RECOVERY.md`. Les données générées et
certaines versions intermédiaires manquent encore ; le code doit être
stabilisé ici, sans revenir à `/tmp`.

## Architecture cible

```text
poc/facts_relations/
  factbase/              documents, faits, schémas, contrats
  context.py             document, sections, paragraphes, phrases
  claim.py               validation des claims
  schema.py              schémas et réconciliation
  extract.py             extraction LLM à exécuter sur Kaggle
  query.py               requêtes multi-documents
  kaggle/                notebooks et scripts Kaggle
  artifacts/             exports produits par Kaggle
```

## Principes

- schéma découvert par document, jamais imposé par Paris ;
- un seul extracteur générique ;
- sortie LLM validée par citations et spans ;
- IDs préfixés par document ;
- aucune fusion entre documents ;
- contrats et requêtes par document ;
- aucun appel LLM dans le build APK/TUI.

## Reprise

1. reconstruire les modules dans ce répertoire ;
2. utiliser Kaggle pour toute découverte de schéma et extraction ;
3. exporter les faits validés dans `artifacts/` ;
4. charger ces artefacts dans le code local sans appel LLM au runtime.

Voir :

```text
STATE.md
KAGGLE.md
```
