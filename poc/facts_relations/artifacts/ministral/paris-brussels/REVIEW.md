# Ministral — base combinée Paris + Bruxelles

Run Kaggle complet, version 3, **sans backfill**.

```text
modèle     Ministral-3-8B-Instruct-2512-Q5_K_M
runtime    llama.cpp b12110, prebuilt CUDA 12.8
contexte   8192
sections   jusqu'à 50 par article
Paris      5 faits, 14 relations, 3 contrats
Bruxelles  7 faits, 11 relations, 6 contrats
```

## Constat

L'extraction LLM seule est insuffisante pour les questions de base. Les
mesures explicites (population, superficie), la capitale et le fleuve ne sont
pas ou mal extraits. La vérification combinée ne passe que 2 cas sur 11.

Le backfill déterministe a été retiré : la base contient uniquement les
claims produits par Ministral. Les échecs de vérification doivent être
traités par une amélioration de l'extraction avec le même modèle, pas par
une correction manuelle des faits.

## Prochain plan

Sans changer de modèle :

1. renforcer le schéma et le prompt d'extraction ;
2. ajouter des passes ciblées pour les relations manquantes ;
3. ajouter des retries par section quand la réponse est vide ;
4. relancer Paris/Bruxelles et refaire les 11 questions.
