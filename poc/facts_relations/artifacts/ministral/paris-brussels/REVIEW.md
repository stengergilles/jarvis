# Ministral — base combinée Paris + Bruxelles

Run Kaggle version 5.

```text
modèle       Ministral-3-8B-Instruct-2512-Q5_K_M
runtime      llama.cpp b12110, prebuilt CUDA 12.8
contexte     8192
sections     jusqu'à 50 par article
registre     37 relations canoniques/découvertes
Paris        15 faits, 35 relations, 8 contrats
Bruxelles    12 faits, 37 relations, 7 contrats
questions    9/11 PASS
```

## Corrections appliquées

- découpage des sections longues par paragraphes/phrases ;
- retry et sous-découpage quand `facts` est vide ;
- valeurs numériques normalisées ;
- unités canoniques ;
- précision de la valeur ;
- qualifiers `approximate`, `at_least`, `at_most` ;
- registre de relations partagé entre Paris et Bruxelles.

## Échecs restants

```text
area Paris      87 et 78 km² trouvés, 105,4 km² manquant
river Paris     aucun fait
```

Le test area Paris n’est pas un simple problème de fusion : les faits 87/78
correspondent à d’autres scopes, et le fait 105,4 n’a pas été extrait.

Le test arrondissements passe mais la base contient plusieurs valeurs
(20, 8, 4) avec des scopes différents ; il faudra resserrer les qualifiers.

La capitale belge est extraite sous la relation découverte
`capital_of_belgium` au lieu de `capital_of`; la réponse est correcte mais
l’alignement de schéma doit être amélioré.

## Prochaine étape

Les deux échecs restants justifient une passe ciblée (point 1) sur :

```text
area Paris
river Paris
```

avec récupération des passages contenant `105.4`, `Seine`, `area`, `river`.
