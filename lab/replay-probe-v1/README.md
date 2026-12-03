# Banc v1 — match prompt → prompt par frame

Date : 2026-11-11  
Statut : **expérience de principe intégrée dans la source Jarvis ; APK 0.2.45
construite, étapes 1–5 du test appareil rapportées OK**.

## Objectif

Vérifier le principe suivant :

```text
prompt courant
  → extraction d'un frame de prompt
  → comparaison avec les frames des prompts validés
  → replay de la trajectoire associée, sinon LLM
```

Le matcher **ne détecte pas les outils**. Il ne lit pas la trajectoire.

La mémoire est une table :

```text
clé   = prompt validé + frame + slots
valeur = trajectoire opaque
```

La valeur peut contenir :

```text
0 outil
1 outil
N outils
outils + réponse directe
```

Le matcher ne compare que la clé. La trajectoire est exécutée plus tard par le
replay engine, qui est aussi responsable de la sécurité.

## Ce que le parser extrait

Le banc utilise spaCy `fr_core_news_md` :

```text
lemme du prédicat
slots : personne, date, lieu, rendez-vous
polarité
acte de langage : request / question / assertion / reminder
modalité : ability / desire / obligation / future
temps : present / past / future / conditional / infinitive
actionabilité : now / query / later / past / statement
voix : active / passive
conditions
```

Le frame ne contient **aucun nom d'outil**.

## Dimensions dures et souples

Le comparateur applique :

```text
dures :
  concept
  polarité
  acte de langage
  actionabilité
  modalité
  temps
  slots
  rôles
  conditions

souples :
  voix
  politesse
```

La voix est détectée et affichée, mais ce sont les rôles et l'acte de langage
qui décident. Une passive d'assertion ne doit pas rejouer une requête active.

## Installation

Le banc tourne dans un venv Ubuntu/PRoot, pas dans le Python Termux, car spaCy
n'a pas de wheel Android.

```bash
/usr/bin/python3 -m venv /tmp/opencode/jarvis-v1
/tmp/opencode/jarvis-v1/bin/pip install -r lab/replay-probe-v1/requirements.txt
```

Le modèle est installé par `requirements.txt` (`fr-core-news-md`).

## Lancement

```bash
/tmp/opencode/jarvis-v1/bin/python lab/replay-probe-v1/probe.py
```

Avec les frames des cas en échec :

```bash
/tmp/opencode/jarvis-v1/bin/python lab/replay-probe-v1/probe.py --debug
```

En JSON :

```bash
/tmp/opencode/jarvis-v1/bin/python lab/replay-probe-v1/probe.py --json
```

Pour tester le frame seul, sans le chemin exact/alias :

```bash
/tmp/opencode/jarvis-v1/bin/python lab/replay-probe-v1/probe.py --no-exact
```

## Premier passage (2026-11-11)

Fixture : 12 entrées, 58 cas, dont :

- une trajectoire multi-outils (`confirm_appointment`) ;
- une réponse directe candidate-only (`identity`) ;
- une lecture d'heure outillée (`time_now` → `clock.get`, pas un texte
  stocké) ;
- des lectures read-only (`battery_status`, `wifi_status`) ;
- des trajectoires à un seul outil ;
- des cas négatifs, passifs, futurs, questions, obligations, slots manquants
  ou non supportés ;
- des cas multi-clauses et dépendants du contexte, qui doivent fallback LLM ;
- des coordinations et compléments non supportés (`et moi`, `avec moi`).

| Mode | Faux replay | Manqués | OK |
|---|---:|---:|---:|
| exact/alias + frame | 0 | 0 | 58/58 |
| frame seul | 0 | 1 | 57/58 |

Le seul manqué du mode frame seul est `call Josette` : le parser est français,
et l'alias anglais est couvert par le chemin exact/alias. C'est acceptable.

Le code du matcher (`frame.py`, `probe.py`) ne contient ni `trajectory` ni
`tool` : il ne lit donc jamais la valeur de la mémoire.

## Coût du parser dans le lab

Mesure sur le venv Ubuntu/PRoot aarch64, pas sur Android :

```text
modèle fr_core_news_md : 62,1 Mio
chargement             : 4,85 s
parse warm             : médiane 6,8 ms, p95 7,3 ms
RSS max observé        : ~517 Mio
```

Ce n'est **pas** une option Android sans garde-fou : spaCy n'a pas de wheel
pour le Python Termux et le couple modèle/runtime est lourd. Le runtime spaCy
a depuis été compilé pour Android dans `lab/spacy-android/` et le modèle
français est ajouté à la configuration de production pour la future APK
0.2.45. Décision : conserver `fr_core_news_md` en local avec le garde-fou
mémoire de 2048 Mio ; `fr_core_news_sm` est rejeté (3 faux replays / 58).
Le parser côté VPS reste une option de repli, pas le chemin principal.

## Limites

- Fixture écrit à la main, 12 entrées et 58 cas.
- `identity` est marquée `candidate_only` : la fixture ne vaut pas promotion.
- `time_now` rejoue `clock.get`, pas un texte d'heure stocké.
- Un seul parser, une seule langue.
- Les rôles sont mappés par concept pour cette v1 ; un vrai parseur de rôles
  serait la suite.
- Les prompts dépendants du contexte (`et pour Paul ?`) ne sont pas couverts :
  ils fallback LLM.
- Les prompts multi-clauses sont détectés et renvoyés au LLM ; aucune entrée
  mémoire multi-clause n'est encore modélisée.
- Le parser peut se tromper ; le banc est conservateur et fallback LLM.
- Ne prouve pas la généralisation.
