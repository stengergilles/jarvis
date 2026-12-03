# Ministral — base combinée Paris + Bruxelles

Run Kaggle version 4, **sans backfill**.

```text
modèle     Ministral-3-8B-Instruct-2512-Q5_K_M
runtime    llama.cpp b12110, prebuilt CUDA 12.8
contexte   8192
sections   jusqu'à 50 par article
registre   34 relations canoniques/découvertes
Paris      11 faits, 27 relations, 9 contrats
Bruxelles  15 faits, 34 relations, 7 contrats
```

## Ce que le registre partagé a corrigé

Le schéma de Paris est présenté à Bruxelles, et les concepts déjà connus sont
réutilisés :

```text
population
area
capital_of
river
arrondissements
nickname
elevation
...
```

Les variantes proposées par le modèle (`city_population`, `has_population`,
`city_area`, `has_urban_area_extent`, `capital_of_country`,
`has_legal_capital_status`, etc.) sont résolues vers ces relations canoniques.
La vérification passe de 2/11 à 6/11 sans ajouter de faits manuellement.

## Échecs restants

```text
population de Paris       absente
comparaison populations   Paris manquant
superficie de Paris       scopes 87/78 extraits, pas 105,4
fleuve de Paris           absent
population de Bruxelles   deux valeurs approximatives en conflit
```

Ces échecs sont des problèmes de rappel et de formulation du modèle, pas de
divergence de schéma. Le plan continue avec le même modèle :

1. passe ciblée sur les relations manquantes ;
2. retries par section quand `facts` est vide ;
3. découpage plus fin des sections longues ;
4. relance Paris/Bruxelles et vérification.
