# Kaggle — modèles et exécution du POC

Objectif : exécuter **tous les appels LLM du POC sur Kaggle**, jamais sur le
téléphone, dans OpenCode ou dans la CI de build.

## Modèles

Deux modèles sont prévus, dans deux notebooks ou deux exécutions séparées :

```text
Olala v1.0 mini 7A1B   (OVHai LLM)
Ministral 3 8B Instruct 2512 (Mistral AI)
```

Ils ne doivent pas être chargés simultanément sur un seul GPU 16 Go.

## Olala — contrainte importante

Olala utilise une architecture **`olala`** qui n'est pas supportée par le
llama.cpp upstream actuel, Ollama ou LM Studio.

Il faut :

```text
dépôt   : https://github.com/OVHai-LLM/llama.cpp
branche : olala-master
```

Le modèle GGUF doit être chargé avec ce fork. Sur GPU, la carte impose le
fichier **BF16** ; les quantifications peuvent produire des NaN/garbage sur
CUDA/Metal. Sur CPU, utiliser q5_k_m ou q6_k.

Fichier GPU conseillé :

```text
Olala-v1.0-mini-7A1B-bf16.gguf   (~13.6 GB)
```

Sampling Olala :

```text
temperature = 0.8
top_p       = 0.9
top_k       = 40
reasoning_effort = low|medium|high
```

Contexte maximum : 32 768 tokens. Sur une T4 16 Go, rester à `-c 4096` ou
`-c 8192`, avec un seul slot.

## Ministral 3

Ministral 3 8B Instruct est une architecture `mistral3` supportée par le
llama.cpp upstream récent.

Fichier conseillé :

```text
Ministral-3-8B-Instruct-2512-Q5_K_M.gguf   (~8.5 GB)
```

Sampling Instruct :

```text
temperature = 0.15 (ou 0.1)
top_p       = valeur par défaut
```

Avec `--jinja` pour le chat template et le tool calling.

## Prebuilt CUDA vs compilation

Kaggle ne fournit pas de binaire `llama-server` utilisable directement dans
l'image GPU. Les anciens notebooks ESUS utilisaient déjà le **prebuilt CUDA
officiel** de `ggml-org/llama.cpp`, avec l'archive `cudart` séparée.

- **Ministral** : `setup_ministral.sh` télécharge le prebuilt upstream
  (`b12110`, CUDA 12.8). Aucune compilation CUDA, aucune consommation de quota
  GPU pour un build.
- **Olala** : le fork OVH (`olala-master`) n'a pas de release binaire et
  l'architecture n'existe pas dans le llama.cpp upstream. Il faut donc le
  compiler. C'est une contrainte du modèle, pas de Kaggle.

La compilation Olala ne doit être faite qu'une fois. Le binaire produit dans
`llama.cpp-olala/build-cuda/bin/` peut être archivé dans un dataset Kaggle
privé ou une release du dépôt, puis réutilisé par les exécutions suivantes.
Sans cache, chaque nouvelle session Kaggle repart d'un disque vide et
recompile.

## Scripts

```text
poc/facts_relations/kaggle/setup_olala.sh
poc/facts_relations/kaggle/setup_ministral.sh
poc/facts_relations/kaggle/run_poc.py
```

### Notebook Olala

Cellule Kaggle, avec Internet activé et un GPU :

```bash
git clone https://github.com/stengergilles/jarvis.git
cd jarvis
CUDA_VISIBLE_DEVICES=0 CTX=4096 PORT=8080 \
  bash poc/facts_relations/kaggle/setup_olala.sh
```

Puis :

```bash
export POC_BASE_URL=http://127.0.0.1:8080/v1
export POC_MODEL=olala
python poc/facts_relations/kaggle/run_poc.py Paris --max-sections 8
```

### Notebook Ministral

```bash
git clone https://github.com/stengergilles/jarvis.git
cd jarvis
CUDA_VISIBLE_DEVICES=0 CTX=8192 PORT=8080 \
  bash poc/facts_relations/kaggle/setup_ministral.sh
```

Puis :

```bash
export POC_BASE_URL=http://127.0.0.1:8080/v1
export POC_MODEL=ministral
python poc/facts_relations/kaggle/run_poc.py Paris --max-sections 8
```

## Deux modèles en parallèle

Avec un accélérateur Kaggle **GPU T4 x2** :

```bash
# Terminal/cellule 1
CUDA_VISIBLE_DEVICES=0 CTX=4096 PORT=8080 \
  bash poc/facts_relations/kaggle/setup_olala.sh

# Terminal/cellule 2
CUDA_VISIBLE_DEVICES=1 CTX=8192 PORT=8081 \
  bash poc/facts_relations/kaggle/setup_ministral.sh
```

Puis choisir l'endpoint :

```bash
POC_BASE_URL=http://127.0.0.1:8080/v1 POC_MODEL=olala \
  python poc/facts_relations/kaggle/run_poc.py Paris
```

ou :

```bash
POC_BASE_URL=http://127.0.0.1:8081/v1 POC_MODEL=ministral \
  python poc/facts_relations/kaggle/run_poc.py Paris
```

## Contraintes Kaggle

- Activer **Internet** pour cloner llama.cpp et télécharger les GGUF.
- Vérifier l'espace disque : Olala BF16 + Ministral Q5 + builds dépassent
  largement 20 Go si les deux modèles sont téléchargés dans la même session.
- Pour comparer les deux modèles, préférer deux notebooks/sessions ou deux
  disques de travail séparés.
- Les serveurs écoutent uniquement sur `127.0.0.1`.
- Aucune clé API n'est nécessaire pour `llama-server`.
- Ne pas exposer les ports sur Internet.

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

Ces artefacts sont ensuite téléchargeables depuis `/kaggle/working` et
peuvent être copiés dans le dépôt sous `poc/facts_relations/artifacts/`
après revue.

## Ce qui n'est plus utilisé

- pas d'appel LLM sur le téléphone pour le POC ;
- pas de commande OpenCode d'extraction ;
- pas de Prism ou de tunnel SSH ;
- pas de clé OpenRouter dans le POC : le endpoint est local à Kaggle.
