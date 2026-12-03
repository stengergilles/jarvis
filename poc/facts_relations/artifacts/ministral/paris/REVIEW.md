# Ministral Paris — revue rapide

Exécution Kaggle réussie le 2026-12-03, sans compilation CUDA.

```text
modèle         Ministral-3-8B-Instruct-2512-Q5_K_M
runtime        llama.cpp b12110, prebuilt CUDA 12.8
contexte       8192
sections       4 (Introduction, Etymology, History, ...)
faits validés  7
relations      12
contrats       6
```

## Ce qui fonctionne

- téléchargement du prebuilt officiel et du GGUF ;
- serveur OpenAI-compatible local ;
- smoke test JSON `{"ok": true}` ;
- validation des citations et des spans ;
- écriture des artefacts `facts.json`, `relations.json`, `contracts.json`.

## Points à corriger avant de considérer le POC comme stabilisé

- `has_roman_name` est inversé : la valeur extraite est `Paris` alors que le
  nom romain cité est `Parisius`.
- `has_arrondissements_count` vaut la chaîne `twenty`, pas l'entier `20`.
- Les populations de l'introduction (2,04 M ville, 13,3 M métropole) n'ont pas
  été extraites, alors que la relation `has_population` existe.
- `source_url` est `null` : le retour de `fetch_wikipedia()` doit exposer
  l'URL source.
- Ce run ne couvre que 4 sections ; il faut une exécution 8 ou 12 sections
  avant de figer les artefacts.

Ces artefacts sont donc une **preuve de fonctionnement**, pas encore une
base de faits validée manuellement.
