# Kaggle — exécution des appels LLM du POC

Tous les appels LLM du POC sont exécutés dans Kaggle. Le dépôt, l'APK et la CI
de packaging ne doivent contenir aucune clé API et ne doivent lancer aucun
appel LLM.

## Principe

```text
GitHub / dépôt
  → source et code sans clé
Kaggle
  → dataset d'entrée + notebook
  → appels LLM
  → JSON validé
téléphone / dépôt
  → consommation des JSON, sans LLM
```

## Secret Kaggle

Créer un secret de notebook :

```text
OPENROUTER_API_KEY
```

Ne jamais écrire la clé dans une cellule, un fichier exporté ou un commit.

## Notebook type

1. installer les dépendances ;
2. charger l'article ou le corpus depuis un dataset Kaggle ;
3. découvrir le schéma propre au document ;
4. extraire les claims ;
5. valider les citations et les spans ;
6. écrire des JSON dans `/kaggle/working/artifacts/`.

## Données d'entrée

Option recommandée :

```text
dataset Kaggle contenant les textes sources
```

Ne pas dépendre d'un accès réseau fragile depuis le notebook pour les textes
déjà disponibles.

## Sorties

```text
facts.json
relations.json
contracts.json
rejected.json
run_metadata.json
```

Chaque fait doit conserver :

```text
subject
relation
value
qualifiers
source quote
context
document_id
```

## Rapatriement

Télécharger l'artefact Kaggle, puis le placer sous :

```text
poc/facts_relations/artifacts/<document>/
```

Le chargement et les requêtes locales ne doivent pas rappeler le LLM.

## Budget

Le notebook doit fixer :

```text
max_schema_calls
max_claim_calls
max_retries
```

et écrire le nombre d'appels dans `run_metadata.json`.
