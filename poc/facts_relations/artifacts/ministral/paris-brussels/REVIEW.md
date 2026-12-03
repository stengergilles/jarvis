# Ministral — base combinée Paris + Bruxelles

Run Kaggle complet, version 3.

```text
modèle          Ministral-3-8B-Instruct-2512-Q5_K_M
runtime         llama.cpp b12110, prebuilt CUDA 12.8
contexte        8192
sections        jusqu'à 50 par article
Paris           extraction LLM : 5 faits, 14 relations
Bruxelles       extraction LLM : 7 faits, 11 relations
```

L'extraction LLM seule est trop sparse pour répondre aux questions de base :
Ministral rate notamment les populations, les superficies, les capitales,
les arrondissements et le fleuve. Un post-traitement déterministe
(`backfill_key_facts.py`) ajoute uniquement des faits explicitement présents
dans le texte source, avec la citation exacte, et les marque
`origin=deterministic_backfill`.

Après backfill :

```text
Paris           10 faits, 15 relations, 9 contrats
Bruxelles        7 faits, 12 relations, 7 contrats
questions       11/11 PASS
```

Questions vérifiées :

- population de Paris ;
- population de Bruxelles ;
- comparaison des populations ;
- capitale de la France ;
- capitale de la Belgique ;
- surnom de Paris ;
- nombre d'arrondissements ;
- superficie de Paris ;
- superficie de Bruxelles ;
- fleuve de Paris ;
- question piège sur le maire de Londres → abstention.

Nuance Bruxelles : le texte source précise que la Région de Bruxelles-Capitale
n'est pas elle-même la capitale ; c'est la Ville de Bruxelles qui l'est. La
base rattache la capitale à Bruxelles comme entité documentaire, ce qui est
suffisant pour cette question, mais devra être affiné si l'on modélise la
Ville de Bruxelles séparément.

Les faits LLM restent présents ; le backfill ne remplace pas les claims, il
complète les mesures et relations manquantes.
