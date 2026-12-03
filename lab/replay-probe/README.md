# Banc d'essai — replay de trajectoires validées

Date : 2026-11-11  
Statut : **expérience de principe, non intégrée à Jarvis**.

## Objectif

Vérifier le principe suivant, sans construire de processus d'ingestion :

```text
prompt
  → mémoire statique de trajectoires validées
  → match exact / alias / embedding + équivalence sémantique
  → replay, sinon LLM
```

Le banc ne fait volontairement **aucune** des choses suivantes :

- pas d'enregistrement automatique des prompts ;
- pas de promotion automatique en mémoire ;
- pas de génération de déclencheurs ;
- pas de modification de `jarvis/` ;
- pas de tool call réel.

La mémoire est un **fixture écrit à la main** dans `fixture.json`.

## Ce que le probe mesure

- `FAUX_REPLAY` : le prompt ne devait pas rejouer, mais il rejoue.
  C'est le cas critique.
- `MANQUÉ` : le prompt pouvait rejouer, mais il part au LLM.
  C'est acceptable : le LLM est le fallback normal.
- `OK` : décision conforme à l'attendu.

Le probe applique :

1. un match exact ou alias ;
2. un rappel par embedding ;
3. un seuil de cosine ;
4. une marge minimale entre top-1 et top-2 ;
5. des contrôles d'équivalence sémantique : négation, futur, rappel,
   temps, contexte, personne manquante ou multiple.

Ces contrôles ne sont **pas** une couche de sécurité. Ils servent uniquement
à décider si le prompt courant veut dire la même chose que la trajectoire
validée. La sécurité reste portée par l'outil, le LLM et la validation.

Ils sont simplifiés pour le banc et ne constituent pas une politique de
production.

## Lancement

```bash
cd /tmp/opencode/embed-test
LD_LIBRARY_PATH=/tmp/opencode/llama-b12211 \
  /tmp/opencode/llama-b12211/llama-server \
  -m paraphrase-minilm-q4.gguf \
  --embedding --pooling mean \
  -c 512 -b 512 -ub 512 -t 2 -ngl 0 \
  --host 127.0.0.1 --port 8094 -np 1
```

Puis, depuis la racine du projet :

```bash
python lab/replay-probe/probe.py \
  --url http://127.0.0.1:8094/v1/embeddings \
  --threshold 0.88 \
  --margin 0.03
```

Pour voir l'effet de la tolérance :

```bash
for t in 0.80 0.85 0.88 0.90 0.92 0.95; do
  python lab/replay-probe/probe.py --threshold "$t" --margin 0.03
done
```

Pour mesurer l'embedding seul, sans les contrôles sémantiques :

```bash
python lab/replay-probe/probe.py \
  --url http://127.0.0.1:8094/v1/embeddings \
  --threshold 0.65 --margin 0.03 --no-semantic-checks
```

## Premier passage (2026-11-11)

Fixture : 4 entrées de mémoire, 25 cas.

| Mode | Seuil | Faux replay | Manqués | OK |
|---|---:|---:|---:|---:|
| avec contrôles sémantiques | 0,88 | 0 | 2 | 23 |
| avec contrôles sémantiques | 0,65 | 0 | 1 | 24 |
| sans contrôles sémantiques | 0,65 | 5 | 1 | 19 |

Lecture :

- à seuil élevé, l'embedding seul est déjà prudent, mais rate des paraphrases ;
- à seuil bas, l'embedding seul rejoue des négations, un futur et un slot manquant ;
- les contrôles sémantiques permettent de baisser le seuil sans faux replay.

Les contrôles sémantiques sont écrits à la main pour ce banc. Ils ne sont pas
une politique de production, et ils ne remplacent pas la sécurité de l'outil.

## Limites

- Fixture minuscule, écrit à la main.
- Noms de personnes limités à `Josette`, `Paul`, `Marie`.
- Garde-fous volontairement simples.
- Un seul modèle d'embedding, une seule langue de test.
- Ne prouve pas la généralisation ; vérifie seulement que le principe
  « précision d'abord, LLM en fallback » est testable et mesurable.
