# Kaggle — exécution du POC (Ministral)

Objectif : exécuter les appels LLM du POC sur Kaggle, jamais sur le téléphone,
dans OpenCode ou dans la CI de build.

## Modèle retenu

```text
Ministral 3 8B Instruct 2512
fichier : Ministral-3-8B-Instruct-2512-Q5_K_M.gguf
taille  : ~8.5 GB
```

Architecture `mistral3`, supportée par llama.cpp upstream récent.

## Pourquoi aucun build CUDA pour Ministral

Kaggle ne fournit pas de binaire `llama-server` dans l'image GPU. Les anciens
notebooks ESUS utilisaient déjà le **prebuilt CUDA officiel** de
`ggml-org/llama.cpp` :

```text
llama-b12110-bin-ubuntu-cuda-12.8-x64.tar.gz
cudart-llama-b12110-bin-ubuntu-cuda-12.8-x64.tar.gz
```

`setup_ministral.sh` télécharge ces deux archives et lance directement
`llama-server`. Il n'y a **aucune compilation CUDA** et donc aucune dépense de
quota GPU pour un build.

## Olala — abandonné

Olala a été construit et chargé sur T4, mais l'extraction n'a produit aucun
fait validé : le modèle générait des spans qui ne respectaient pas les
citations, et la validation stricte a rejeté toutes les claims. Le notebook
Kaggle et le binaire temporaire ont été supprimés. Olala n'est plus un modèle
actif du POC.

## Scripts

```text
poc/facts_relations/kaggle/setup_ministral.sh
poc/facts_relations/kaggle/run_poc.py
```

## Exécution Kaggle

Le notebook privé est poussé avec :

```bash
kaggle kernels push \
  -p poc/facts_relations/kaggle/kernels/jarvis-poc-ministral \
  --accelerator NvidiaTeslaP100
```

Le flag `NvidiaTeslaP100` est accepté comme alias de la route T4 x2 par Kaggle.
Le notebook utilise un seul T4, avec un contexte de 8192.

Cellules exécutées :

```bash
CUDA_VISIBLE_DEVICES=0 CTX=8192 PORT=8080 \
  bash poc/facts_relations/kaggle/setup_ministral.sh /kaggle/working

POC_BASE_URL=http://127.0.0.1:8080/v1 \
POC_MODEL=ministral \
POC_SCHEMA_CHARS=9000 \
  python poc/facts_relations/kaggle/run_poc.py Paris --max-sections 50

POC_BASE_URL=http://127.0.0.1:8080/v1 \
POC_MODEL=ministral \
POC_SCHEMA_CHARS=9000 \
  python poc/facts_relations/kaggle/run_poc.py Brussels --max-sections 50
```

Le notebook contient aussi un smoke test qui vérifie une réponse JSON avant de
lancer le POC complet.

## Résultat de référence — Paris + Bruxelles

```text
run      : jarvis-poc-ministral, version 5
statut   : COMPLETE
serveur  : llama.cpp b12110 prebuilt CUDA 12.8
sections : jusqu'à 50 par article
registre : 37 relations canoniques/découvertes
Paris    : 15 faits, 35 relations, 8 contrats
Bruxelles: 12 faits, 37 relations, 7 contrats
questions: 9/11 PASS
```

Le pipeline découpe les sections longues, retente les réponses vides,
normalise `value/unit/precision/qualifiers`, et charge le registre de
relations avant chaque sujet. La comparaison Paris/Bruxelles ne passe
encore que 9 questions sur 11 : la superficie 105,4 km² et le fleuve de
Paris manquent à l'extraction. Le prochain levier est une passe ciblée sur
ces deux relations, avec le même modèle.

Artefacts versionnés :

```text
poc/facts_relations/artifacts/ministral/paris-brussels/
```

Le rapport de vérification est dans `verification.json`; la revue détaillée
est dans `REVIEW.md`.

## Contraintes Kaggle

- Activer Internet pour télécharger le prebuilt et le GGUF.
- Un seul T4 suffit pour Ministral Q5.
- Le disque `/kaggle/working` fait 20 Go ; le GGUF de 8,5 Go passe largement.
- Les serveurs écoutent uniquement sur `127.0.0.1`.
- Aucune clé API n'est nécessaire pour `llama-server`.
- Ne pas exposer les ports sur Internet.
- La file GPU T4 x2 peut être longue ; le kernel peut rester `QUEUED` avant de
  démarrer.
- Ne pas télécharger plusieurs modèles dans la même session.

## Sorties POC

`run_poc.py` écrit un document dans :

```text
poc/facts_relations/code/factbase/documents/<subject>/
```

Il contient :

```text
facts.json
relations.json
contracts.json
document.json
source/article.txt
```

Ces artefacts sont téléchargeables depuis `/kaggle/working` avec
`kaggle kernels output` et peuvent être copiés sous
`poc/facts_relations/artifacts/` après revue.

## Ce qui n'est plus utilisé

- pas d'appel LLM sur le téléphone pour le POC ;
- pas de commande OpenCode d'extraction ;
- pas de Prism ou de tunnel SSH ;
- pas de clé OpenRouter dans le POC : le endpoint est local à Kaggle ;
- pas de notebook ni de binaire Olala.
