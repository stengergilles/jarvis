# Plan — généralisation factuelle, recherche, actualités et météo

Statut : **socle implémenté dans la source 0.2.54, généralisation 0.2.57
(2026-11-19)**. Les phases 1 à 4 sont livrées dans la source et validées par
les tests locaux, les tests live Open-Meteo/RSS et les contrôles
Wikidata/DDGS en CI/local. Les wheels et APK 0.2.54 ont été construites et
vérifiées hors appareil. La validation fonctionnelle sur appareil a été
confirmée par l'utilisateur en 0.2.55 puis en 0.2.56 (2026-11-19, tous les
tests fonctionnels corrects). La 0.2.57 ajoute la fusion multi-exemples et
de nouvelles variantes ; son APK est construite, installée le 2026-11-20
(hash du `base.apk` et versionCode `1026257` confirmés) et validée
fonctionnellement par l'utilisateur le 2026-11-20. Ce document fixe le
périmètre, l'architecture et l'ordre d'implémentation. Il complète
`docs/ARCHITECTURE.md` et `docs/BACKLOG.md`.

## Objectif

Faire passer Jarvis d'une mémoire de procédures à une mémoire de **faits
paramétrés**, sans perdre les garanties actuelles :

- une question comme « capitale de la France » devient un template
  `capitale de $1` et non une réponse statique liée à la France ;
- si le fait est connu et frais, la réponse vient de la mémoire locale ;
- sinon, Jarvis interroge une source structurée (Wikidata/Wikipedia), puis
  l'outil `search`, puis LLM API en dernier recours ;
- les outils `news` et `weather` sont de vraies sources dynamiques,
  intégrées au même cadre, **sans mock en production** ;
- LLM API reste l'unique backend LLM ; aucun modèle local, GGUF ou
  `llama.cpp` n'est ajouté ;
- `CompositeMemory` reste l'unique moteur de mémoire ; aucune règle n'est
  promue automatiquement.

## État actuel

| Sujet | État | Écart |
|---|---|---|
| Faits | `FactStore` SQLite, template `capital`, Wikidata P36, `search`, `KnowledgeTool`, `defer_to_llm`, `/facts`, requêtes groupées, alias de surface et négatifs (0.2.56) | Types de slots pays/personne/livre/ville non implémentés ; le type `date` météo l'est |
| Recherche | `SearchService`/`SearchTool` DDGS, cache TTL, dédoublonnage URL/titre | Extraction factuelle volontairement limitée au pilote `capital` |
| Actualités | `NewsService` réel DDGS puis RSS, cache TTL, dédoublonnage URL/titre, limite par source, `is_live`/`backend`/`fetched_at`, templates généraux et par sujet | Validation appareil 0.2.56 confirmée |
| Météo | `WeatherTool` réel Open-Meteo : géocodage, WMO, cache court, actuel/prévisions, lieu explicite, erreurs explicites, template mémoire | `ici` n'est pas activé : un lieu explicite est requis ; validation appareil 0.2.56 confirmée |
| Météo dans les docs | `README.md` décrit la météo réelle et ne présente plus de mock | Maintenir lors des prochaines éditions |
| Vérificateur | `grounded_mock` supprimé ; les preuves live sont qualifiées par les statuts existants | Validation de la qualité des réponses live à poursuivre |

Constats vérifiés le 2026-11-19 :

- Open-Meteo répond depuis Termux (géocodage Paris/Lyon/Bruxelles +
  prévision courant/jours) ;
- les flux RSS France Info et Le Monde répondent ;
- DDGS 9.11.4 fonctionne en CI/local pour `text` et `news` ;
- Wikidata P36 fonctionne : pour la France, Paris (Q90) est au rang
  `preferred`, les autres capitales historiques sont au rang `normal` avec
  des qualificatifs de date ;
- la mémoire résout « capitale de la France », la forme groupée
  France/Belgique/Italie, « météo à Paris », « prévisions à Lyon » et
  « lis les actualités » et « les dernières news sur la France » sans appel
  LLM ;
- les erreurs météo/news en chemin mémoire renvoient une abstention
  explicite, sans relance LLM.

## Décisions

1. **Deux classes de connaissance.**
   - Les faits **stables** (capitale, auteur, date de naissance, population)
     passent par le `FactStore` et les sources structurées.
   - Les faits **dynamiques** (météo, actualités, trafic) passent par des
     outils temps réel avec un cache court. Ils ne sont **jamais** stockés
     comme faits durables.
2. **Pas de mock en production.** Le code livré ne contient aucun scénario
   météo fictif, aucun faux article et aucun faux résultat de recherche.
   Les tests unitaires peuvent injecter un faux backend HTTP pour tester le
   parsing, les erreurs et le cache ; ces fakes restent dans `tests/`.
3. **LLM API reste le seul LLM.** Il propose des templates, des paraphrases et
   des réponses, mais ne participe jamais au matching runtime. Le
   validateur local et la validation humaine disposent.
4. **Aucune promotion automatique.** Un template ou une règle appris reste
   `candidate` jusqu'à validation. Une réponse LLM stockée reste
   `unverified` jusqu'à vérification.
5. **Pas de fallback LLM pour la météo et les actualités.** Si l'outil
   échoue, Jarvis retourne une erreur explicite ou « Je ne sais pas » ; il
   n'invente pas une donnée actuelle.
6. **Pas de stockage durable des données dynamiques.** Météo et actualités
   utilisent un cache TTL en mémoire (ou une table dédiée à TTL court), pas
   la table `facts`.
7. **Groupement par prédicat et par entité.** Les requêtes de la même forme
   sont regroupées (`capital(country=...)`, `news(subject=...)`,
   `weather(location=..., date=...)`), pas par phrase exacte.

## Architecture cible

```text
Tour utilisateur
  │
  ├─ CompositeMemory.match()
  │    ├─ template de fait stable  ──> KnowledgeTool ──> FactStore
  │    │                                             ├─ Wikidata/Wikipedia
  │    │                                             ├─ SearchTool
  │    │                                             └─ defer_to_llm
  │    ├─ template dynamique       ──> NewsTool / WeatherTool
  │    └─ règle procédurale        ──> outils existants
  │
  └─ si aucun match, ou defer_to_llm
       └─ LLM API ──> outils ──> réponse
```

Le chemin mémoire reste le chemin rapide. Le LLM ne reçoit que les schémas
utiles et les résultats d'outils ; un fait déjà résolu par la mémoire ne lui
est pas soumis.

`FactStore`, `SearchService` et `KnowledgeTool` ne sont pas des moteurs de
mémoire : ils ne matchent aucune règle et ne promeuvent rien. Seul
`CompositeMemory` décide qu'un template ou une règle est actif.

## Composants

### 1. `CompositeMemory` — templates de connaissance

`CompositeMemory` reste l'unique moteur. On ajoute une table dans le même
fichier SQLite :

```sql
CREATE TABLE composite_knowledge_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    template_key TEXT NOT NULL,
    predicate TEXT NOT NULL,
    patterns TEXT NOT NULL DEFAULT '[]',
    slot_types TEXT NOT NULL DEFAULT '{}',
    answer_template TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'candidate',
    source TEXT NOT NULL DEFAULT '',
    provenance TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
```

Un `KnowledgeTemplate` contient :

- `predicate` : `capital`, `author`, `birth_date`, etc. ;
- `patterns` : formes normalisées avec slots, par exemple
  `capitale de $country`, `quelle est la capitale de $country` ;
- `slot_types` : `country`, `person`, `book`, etc. ;
- `answer_template` : `{value} est la capitale de {country}.` ;
- `status` : `candidate`, `active`, `rejected` ;
- `provenance` : `seed`, `llm`, `human`, version.

Le matching des templates nominaux sera ajouté à `CompositeMemory.match()`
**avant** le matching des constructions verbales. Il ne remplace pas
`Construction.matches` : les questions sans verbe (« capitale de la
France ») ne peuvent pas être représentées correctement par le moteur
verbal actuel.

Le template `capital` sera livré actif et testé, comme les prédicats
fondamentaux. Les autres templates appris passent par
`/memory review` puis `/memory validate`. Aucun template appris n'est actif
sans validation.

### 2. `FactStore` — faits et provenance

Nouveau module `jarvis/facts.py`, base SQLite séparée
(`facts_file`, par défaut `~/.jarvis/facts.sqlite3`).

```sql
CREATE TABLE facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    predicate TEXT NOT NULL,
    subject_key TEXT NOT NULL,
    args_json TEXT NOT NULL DEFAULT '{}',
    value_json TEXT NOT NULL,
    value_text TEXT NOT NULL,
    answer_text TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL,
    source_url TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL DEFAULT 0.0,
    status TEXT NOT NULL DEFAULT 'unverified',
    fetched_at TEXT NOT NULL,
    verified_at TEXT NOT NULL DEFAULT '',
    expires_at TEXT NOT NULL DEFAULT '',
    UNIQUE(predicate, subject_key, args_json)
);

CREATE TABLE entity_aliases (
    alias_key TEXT NOT NULL,
    canonical_key TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    lang TEXT NOT NULL DEFAULT 'fr',
    source TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (alias_key, canonical_key)
);

CREATE TABLE fact_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fact_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    old_value TEXT NOT NULL DEFAULT '',
    new_value TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
```

Statuts :

- `verified` : source structurée fiable ou validation humaine ;
- `sourced` : fait extrait d'une recherche avec URL, non confirmé par une
  source structurée ;
- `unverified` : réponse LLM non confirmée ;
- `disputed` : valeurs contradictoires ;
- `stale` : TTL dépassé.

Règles :

- un fait `verified` et frais peut répondre directement ;
- un fait `sourced` peut répondre avec sa source et une mention de
  provenance, mais n'est pas présenté comme vérifié ;
- un fait `unverified` (LLM) n'est pas utilisé comme réponse directe par
  défaut ; il peut servir de contexte à LLM API et apparaît dans `/facts` ;
- un fait `disputed` déclenche une clarification ou une nouvelle recherche ;
- un fait `stale` est rafraîchi avant usage ;
- la provenance (`source`, `source_url`, `fetched_at`) est toujours
  conservée ;
- aucune donnée personnelle (contacts, SMS, position) n'entre dans
  `FactStore`.

TTL indicatifs :

| Prédicat | TTL |
|---|---:|
| `capital` | 365 jours |
| `author`, `birth_date` | 3 650 jours |
| `population` | 90 jours |
| `president`, `head_of_state` | 30 jours |
| `weather`, `news` | jamais dans `FactStore` |

### 3. `KnowledgeTool` — résolution d'un fait

Nouveau module `jarvis/knowledge.py` et outil
`jarvis/tools/knowledge.py`.

Schéma :

```json
{
  "action": "lookup|lookup_many",
  "predicate": "capital",
  "subject": "France",
  "subjects": ["France", "Belgique", "Italie"]
}
```

Pipeline `lookup` :

1. normaliser le sujet et les alias ;
2. chercher dans `FactStore` un fait `verified` et frais ;
3. interroger la source structurée du prédicat (Wikidata P36 pour
   `capital`) ;
4. si absent, interroger `SearchService` (DDGS) et stocker le résultat
   comme `sourced` avec son URL ;
5. si toujours absent, retourner `defer_to_llm=true` avec `missing`.

`lookup_many` regroupe par prédicat, déduplique les sujets et retourne un
résultat partiel : les faits trouvés, les sujets manquants et les erreurs.
Il ne bloque pas l'ensemble si un sujet échoue.

Réponse type :

```json
{
  "outcome": "ok",
  "predicate": "capital",
  "subject": "France",
  "value": "Paris",
  "answer": "Paris est la capitale de la France.",
  "source": "wikidata",
  "source_url": "https://www.wikidata.org/wiki/Q142",
  "confidence": 0.98,
  "status": "verified",
  "cached": false,
  "defer_to_llm": false
}
```

En cas de manque :

```json
{
  "outcome": "missing",
  "predicate": "capital",
  "subject": "Atlantide",
  "defer_to_llm": true,
  "missing": ["Atlantide"]
}
```

### 4. `SearchTool` — recherche web réelle

Nouveau module `jarvis/search.py` et outil `jarvis/tools/search.py`.

- backend principal : DDGS `text` (version testée 9.11.4) ;
- backend optionnel plus tard : Brave/Bing si une clé est fournie ;
- paramètres : `query`, `max_results` (1–10), `timelimit` optionnel ;
- retour : `results` avec `title`, `url`, `snippet`, `source`,
  `published_at` si disponible ;
- cache TTL (par défaut 1 h), dédoublonnage par URL et par titre ;
- timeout, user-agent, limitation de débit, erreurs explicites ;
- les extraits sont traités comme du contenu non fiable : pas d'instruction
  exécutée, pas d'appel d'outil depuis un snippet ;
- pas de fetch de page arbitraire dans le MVP : les snippets suffisent pour
  l'extraction et la citation.

`SearchService` est utilisé à la fois par `SearchTool` (LLM) et par
`KnowledgeTool` (résolution interne). Le `KnowledgeTool` ne doit pas
appeler l'outil `search` via le registre : il utilise le service directement
pour éviter une exécution d'outil imbriquée et les problèmes de liste
blanche.

### 5. `NewsTool` — actualités réelles

`NewsService` est déjà réel : DDGS news puis flux RSS, cache TTL, limite par
source, âge maximal. Le travail restant est de le rendre **complet et
intégré** :

- ajouter `ddgs==9.11.4` aux dépendances de la wheel (`pyproject.toml`) ;
  l'APK l'inclut déjà dans `android/buildozer.spec` ;
- conserver le repli RSS si DDGS est indisponible ou bloqué ;
- filtrer l'âge des résultats DDGS **avant** de décider du repli : un
  résultat trop ancien ne doit pas empêcher les flux RSS frais d'être
  utilisés ;
- ajouter `is_live=true`, `fetched_at`, `backend` (`ddgs` ou `rss`) et
  `cached` au résultat ;
- regrouper les résultats de la même question :
  - clé de cache = sujet normalisé ;
  - dédoublonnage par URL canonique ;
  - dédoublonnage par similarité de titre (seuil élevé) pour les dépêches
    reprises par plusieurs sources ;
  - maximum par source et diversité des sources ;
  - tri par date décroissante ;
- ne jamais remplacer un échec par un article fictif ;
- contrôle live dédié (voir plus bas) ;
- tests unitaires avec faux DDGS/RSS pour le parsing et le regroupement ;
- test live opt-in avec les vrais flux/DDGS.

Intégration dans le cadre :

- template dynamique `news(subject=$1)` ;
- source policy `tool:news` ;
- aucun stockage dans `FactStore` ;
- si l'outil échoue : erreur explicite, pas de réponse LLM inventée.

### 6. `WeatherTool` — météo réelle Open-Meteo

Le mock actuel sera supprimé. Un nouveau module `jarvis/weather.py` et une
réécriture de `jarvis/tools/weather.py` seront ajoutés.

Provider : **Open-Meteo**, sans clé API.

- géocodage :
  `https://geocoding-api.open-meteo.com/v1/search`
  avec `name`, `count`, `language=fr`, `format=json` ;
- prévision :
  `https://api.open-meteo.com/v1/forecast`
  avec `latitude`, `longitude`, `current`, `daily`, `timezone=auto`,
  `forecast_days` ;
- champs courants : température, ressenti, humidité, précipitation, code
  météo, vent ;
- champs journaliers : code météo, min/max, probabilité de précipitation,
  quantité de neige ;
- codes WMO traduits en français (ensoleillé, nuageux, pluie, averses,
  neige, orage, brouillard) ;
- `field=snow` utilise `snowfall_sum` et les codes neige ; si la donnée
  manque, réponse « Je ne sais pas », jamais une valeur inventée ;
- dates : aujourd'hui, demain, après-demain, ISO ; prévision 1–5 jours ;
  une date historique ou hors prévision produit une erreur explicite ;
- cache : 10 min pour le courant, 30 min pour la prévision, clé
  `(location, date, field)` ;
- provenance : `source="open-meteo"`, `source_url`, `is_live=true`,
  `fetched_at`, `timezone`, `latitude`, `longitude` ;
- aucun champ `mock` ni `is_live=false` dans le code de production.

Localisation :

- `location` texte (ville) ou `latitude`/`longitude` ;
- **aucun défaut Paris** : sans lieu, retour `needs_location` et question à
  l'utilisateur ;
- `location="ici"` : **non activé dans la 0.2.54** ; il nécessiterait un
  provider de localisation injecté sur Android ou une procédure mémoire
  `phone location` → `weather` avec `$prev.latitude` / `$prev.longitude` ;
- la géolocalisation n'est jamais silencieuse : permission et action
  explicite.

Configuration :

```text
weather_enabled = true
weather_timeout = 8.0
weather_ttl_seconds = 600
weather_forecast_days = 5
```

Le provider est fixé à Open-Meteo (sans clé). `weather_mock_enabled` a été
supprimé. Le vérificateur ne produit plus `grounded_mock` ; une réponse météo
sans outil live reste `unverified_live` ou `safe_unknown`.

Intégration dans le cadre :

- templates mémoire `fr.weather.current.v1` et `fr.weather.forecast.v1`
  (`location=$1`) ; les formes relatives ou multi-lieux passent par le LLM ;
- source policy `tool:weather` ;
- aucun stockage dans `FactStore` ;
- si l'API échoue : erreur explicite, pas de réponse LLM inventée ;
- `WeatherTool` est `SAFE` en lecture seule.

### 7. Agent, toolset et vérificateur

- `_run_memory_decision` :
  - si un résultat `knowledge` porte `defer_to_llm=true` et qu'aucune étape
    à effet de bord n'a été exécutée, abandonner la mémoire et continuer
    vers LLM API ;
  - si `weather`/`news` retourne une erreur, répondre l'erreur sans appeler
    LLM API ;
  - si `weather` retourne `needs_location`, demander la ville sans appeler
    LLM API ;
  - formater `knowledge.answer`, `weather.summary_fr`, `news.answer` et
    `search.results` dans `_format_memory_step`.
- `toolset.py` : ajouter les groupes `search` et `knowledge` ; conserver
  `news` et `weather`. Détecter les questions factuelles
  (« capitale », « qui a écrit », « combien d'habitants ») et les demandes
  météo/actualités.
- `prompts.py` : demander à LLM API d'utiliser `knowledge` pour les faits,
  `search` pour le web, `weather` pour la météo, `news` pour les
  actualités ; ne jamais inventer une donnée actuelle ; citer la source.
- `verifier.py` : preuves live pour météo/actualités/recherche ; plus de
  `grounded_mock` pour la météo ; une réponse actuelle sans outil reste
  `unverified_live`.
- `capture.py` : capturer les étapes `knowledge`, `weather`, `news`,
  `search` ; ne pas capturer un tour avec `needs_location`, erreur ou
  `defer_to_llm` non résolu.
- `commands.py` : `/facts status`, `/facts list`, `/facts show`, `/facts
  verify`, `/facts delete`, `/facts clear confirm` sont implémentés ;
  `/tools check weather|news|search` reste optionnel et non implémenté.

## Intégration des templates dynamiques

Templates prévus ou appris :

```text
capitale de $country              -> knowledge.lookup(predicate="capital", subject=$country)
quelle est la capitale de $country -> knowledge.lookup(predicate="capital", subject=$country)
quel temps fait-il à $city        -> weather(location=$city)
météo à $city demain              -> weather(location=$city, date="demain")
les news sur $subject             -> news(subject=$subject)
les dernières actualités sur $subject -> news(subject=$subject)
```

Les templates `weather` et `news` sont dynamiques : ils appellent l'outil,
pas le `FactStore`. Ils permettent un hit mémoire à 0 appel LLM, mais
nécessitent le réseau. Si le réseau est absent, l'outil retourne une erreur
explicite.

## Généralisation des requêtes apprises

Après le pilote `capital` :

1. **Synonymes et alternances** : ajouter des variantes de surface
   (`capitale`, `capitale actuelle`, `quel est le chef-lieu`) sans changer
   le prédicat. Le matching reste déterministe.
2. **Types de slots** : `country`, `person`, `book`, `city`, `date` avec
   normalisation et alias. Les types sont vérifiés au matching, pas par un
   LLM.
3. **Fusion multi-exemples** : plusieurs formulations validées pour un même
   prédicat sont fusionnées en un template avec positives/négatives.
4. **Paraphrases et négatifs générés par LLM API** : à la revue uniquement ;
   le validateur local rejette les propositions ambiguës ou trop larges ;
   aucun appel LLM au runtime.
5. **Retrieval spaCy** : utiliser les vecteurs déjà embarqués
   (`fr_core_news_md`) pour proposer des candidats de templates, sans
   nouveau modèle ni téléchargement.
6. **Mode `shadow`** : journaliser les désaccords entre templates et LLM
   avant d'activer un nouveau template.
7. **Sous-procédures** : réutiliser une procédure validée comme étape d'une
   autre, avec les mêmes garde-fous.

Métriques : taux de match exact, liaisons de slots, faux positifs, appels
LLM évités, latence, taux de réponses avec provenance.

## Ordre d'implémentation

### Phase 1 — Socle des faits

- [x] `FactStore` SQLite, provenance, TTL, audit.
- [x] Template `capital` + slot texte `country` (alias avancés non
      implémentés).
- [x] `WikidataBackend` P36 (rang `preferred`, puis valeur courante).
- [x] `SearchService` DDGS et `SearchTool`.
- [x] `KnowledgeTool` `lookup` / `lookup_many`.
- [x] `defer_to_llm` dans l'agent.
- [x] Tests France/Belgique/Italie, requêtes groupées et `unverified`.
- [x] `/facts` minimal (`status`, `list`, `show`, `verify`, `delete`,
      `clear confirm`).

### Phase 2 — Météo réelle

- [x] Supprimer le mock et `weather_mock_enabled`.
- [x] `OpenMeteoBackend` + géocodage + WMO + cache.
- [x] `WeatherTool` réel, `SAFE`, provenance live.
- [x] Localisation : ville et coordonnées, `needs_location` ; `ici` reste
      volontairement non activé pour ne jamais supposer Paris.
- [x] Tests unitaires avec faux HTTP + test live opt-in.
- [x] Intégration toolset, template `weather`, vérificateur.
- [x] Docs : README, ARCHITECTURE, BACKLOG, PACKAGING.

### Phase 3 — Actualités complètes

- [x] Ajouter `ddgs` aux dépendances de la wheel.
- [x] Résultat `is_live`, `fetched_at`, `backend`, `cached`.
- [x] Regroupement par sujet et similarité de titre.
- [x] Test live opt-in DDGS + RSS.
- [x] Intégration toolset, template `news`, vérificateur.
- [x] Docs et packaging.

### Phase 4 — Templates dynamiques et intégration

- [x] Templates `weather` et `news` dans `CompositeMemory`.
- [x] `KnowledgeTemplate` matching nominal.
- [x] `_run_memory_decision` : `defer_to_llm`, erreurs dynamiques,
      `needs_location`.
- [x] `_format_memory_step` et `ResponsePlanner`.
- [ ] `/tools check` et journalisation détaillée des sources.

### Phase 5 — Généralisation

- [x] Synonymes/alternances et négatifs déclaratifs (0.2.56 :
      capital/météo/prévisions/actualités).
- [x] Premier type de slot supplémentaire : `date` relative pour la météo
      (0.2.56 ; pays/personne/livre/ville restent à faire).
- [x] Fusion multi-exemples (0.2.57 : mêmes outil/slot/arguments, patterns
      et négatifs mis en commun).
- [ ] Paraphrases/négatifs LLM API à la revue.
- [ ] Retrieval spaCy et mode `shadow`.
- [ ] Sous-procédures.

Implémenté en 0.2.56 : alias déclaratifs `{capital}`, `{weather}`,
`{forecast}` et `{news}` ; négatifs regex appliqués avant les positifs ;
groupes nommés supplémentaires (`date`) liés aux placeholders `$2` ; formes
« météo à Paris demain / pour demain / de demain / demain à Paris » et
« prévisions à Marseille demain / pour demain » ; actualités nues
(`actualité`, `les actus`, `les infos`). Le matching reste déterministe et
les dates sont limitées à `demain`, `après-demain` et `aujourd'hui`.

Implémenté en 0.2.57 : fusion au chargement des exemples compatibles d'un
même prédicat, avec union dédupliquée des patterns et négatifs ; variantes
supplémentaires de capitale, météo et actualités par sujet ; les gabarits
aux arguments différents restent séparés.

### Phase 6 — Validation et livraison

- [x] Suite de tests complète source (276 tests, 3 live skippés).
- [x] Campagne live source : faits, météo, actualités, recherche.
- [x] Wheels 0.2.54 aarch64 et x86_64 sans mock météo, avec `ddgs`,
      installées et smoke-testées.
- [x] APK 0.2.54 sans mock météo, avec `ddgs`, construite et vérifiée hors appareil.
- [x] APK 0.2.54 installée sur l'appareil (hash du `base.apk` vérifié).
- [x] Vérification fonctionnelle appareil : météo Paris, actualités
      générales/par sujet, capitale (confirmée sur 0.2.55/0.2.56).
- [x] Docs et hashes de l'APK 0.2.54.
- [x] Suite 0.2.56 (**292 tests, 3 live skippés par défaut**), relance
      opt-in météo/actualités/recherche (**40 tests, 0 échec**, DDGS inclus)
      et APK 0.2.56 construite,
      vérifiée hors appareil, copiée dans `/sdcard/Jarvis/` et installée
      (hash du `base.apk` vérifié).
- [x] APK 0.2.55 installée et validée sur l'appareil (capitales, météo,
      actualités).
- [x] APK 0.2.56 : validation fonctionnelle appareil des alias et des
      formes météo avec date (`météo à Paris demain`,
      `prévisions à Marseille pour demain`), confirmée par l'utilisateur
      le 2026-11-19 (tous les tests fonctionnels corrects).
- [x] APK 0.2.57 : fusion multi-exemples, suite **297 tests** (+ live 41) ;
      build `0.2.57-20261119-210432`, **105 644 547 octets**, versionCode
      `1026257`, SHA-256
      `460f597f9c8a162d4bdc186f4987db523b58fd21daaf27d261185798adb3d6e0` ;
      installée le 2026-11-20 (hash du `base.apk` identique, versionCode
      confirmé), validation fonctionnelle confirmée par l'utilisateur le
      2026-11-20.

## Critères d'acceptation

### Faits

- « capitale de la France » répond depuis le `FactStore` après la première
  résolution ; aucun appel LLM au second tour.
- « capitale de la Belgique » et « capitale de l'Italie » fonctionnent avec
  le même template.
- « capitale de la France, de la Belgique et de l'Italie » est regroupé et
  retourne trois résultats.
- un sujet inconnu produit `defer_to_llm`, puis LLM API ; la réponse LLM est
  stockée `unverified`.
- une contradiction entre deux sources produit `disputed` ou une
  clarification, jamais une réponse silencieuse.
- `/facts show` affiche la source, la date et le statut.

### Météo

- « Quel temps fait-il à Paris ? » retourne une météo Open-Meteo réelle,
  `is_live=true`, sans champ `mock`.
- « Météo à Paris demain » retourne une prévision réelle.
- « Quel temps fait-il ? » sans lieu retourne `needs_location` et demande
  une ville ; aucun défaut Paris.
- une ville inconnue retourne une erreur explicite.
- une panne réseau/API retourne une erreur explicite, pas une météo
  inventée.
- le cache est utilisé pour la même ville/date.
- un test live vérifie le provider réel.

### Actualités

- « lis les news » retourne de vrais articles avec URLs et sources.
- « les news sur X » filtre par sujet et regroupe les dépêches similaires.
- DDGS est installé dans la wheel ; le repli RSS fonctionne sans DDGS.
- aucun article fictif en production.
- un test live vérifie DDGS et les flux RSS.

### Généralisation

- les variantes de surface validées matchent sans LLM ;
- les faux positifs restent sous contrôle ;
- le mode `shadow` journalise les désaccords ;
- aucune règle n'est promue automatiquement.

### Packaging

- APK et wheel sans bibliothèque `llama.cpp`/GGUF ;
- `ddgs` présent dans la wheel et l'APK ;
- aucun code de mock météo dans l'artefact ;
- tests source et wheel au vert ;
- documentation à jour.

## Tests prévus

- `tests/test_facts.py` : TTL, provenance, statuts `sourced`/`unverified`,
  conflits, alias, audit.
- `tests/test_knowledge.py` : `capital` France/Belgique/Italie, batch,
  `defer_to_llm`, source structurée, source search.
- `tests/test_search.py` : backend DDGS factice, cache, dédoublonnage,
  erreurs, timeout.
- `tests/test_weather.py` : géocodage, courant, prévision, WMO, neige,
  ville inconnue, `needs_location`, panne API, cache, absence de `mock`.
- `tests/test_news.py` : DDGS/RSS factices, regroupement, similarité de
  titre, sources, cache.
- `tests/test_agent_knowledge.py` : hit mémoire, `defer_to_llm`, erreur
  météo/news sans LLM, `needs_location`.
- `tests/test_toolset.py` : groupes `search` et `knowledge`.
- `scripts/check_live_tools.py` : contrôle réseau réel, hors suite unitaire.

## Contrôle live

Nouveau script `scripts/check_live_tools.py` :

```text
python scripts/check_live_tools.py --facts France Belgique Italie
python scripts/check_live_tools.py --weather Paris --forecast 3
python scripts/check_live_tools.py --news
python scripts/check_live_tools.py --news "inflation"
python scripts/check_live_tools.py --search "capitale de la Belgique"
```

Sortie JSON avec `ok`, `latency_ms`, `source`, `cached`, `error`. Le script
échoue avec un code non nul si un provider est indisponible. Il n'est pas
exécuté par la suite unitaire par défaut ; il sert aux campagnes de
validation et au diagnostic.

## Sécurité et confidentialité

- `weather` et `news` sont `SAFE` en lecture seule.
- `search` est `SAFE`, mais ses extraits sont non fiables : pas
  d'instruction exécutée, pas d'ouverture automatique d'URL.
- La localisation « ici » nécessite une action explicite ; pas de
  géolocalisation silencieuse.
- Les requêtes de recherche peuvent contenir des données personnelles :
  journalisation minimale, pas de stockage durable.
- `FactStore` ne contient pas de contacts, SMS, calendrier ou position.
- Les réponses LLM stockées restent `unverified` ; elles ne sont pas
  présentées comme des faits vérifiés.
- Les sources et dates sont toujours affichées pour les données actuelles.

## Risques et questions ouvertes

1. **Provider météo** : Open-Meteo est retenu pour le MVP (sans clé). Un
   provider officiel Météo-France pourra être ajouté plus tard pour les
   alertes.
2. **Recherche** : DDGS peut être rate-limité ou bloqué. Le repli RSS
   couvre les actualités, pas la recherche générale. Une clé Brave/Bing
   pourra être ajoutée sans changer l'interface.
3. **Extraction search** : les snippets peuvent être ambigus. Pour
   `capital`, Wikidata reste prioritaire ; search est un secours, pas une
   vérité.
4. **Faits non vérifiés** : distinguer `sourced` (recherche avec URL,
   affichable avec provenance) et `unverified` (LLM, contexte seulement).
   Recommandation : ne pas présenter une réponse LLM comme un fait vérifié.
5. **Portée du pilote `capital`** : capitales actuelles uniquement. Les
   capitales historiques (« capitale de la France en 1800 ») sont hors
   périmètre et doivent être déférées.
6. **Localisation** : choisir entre provider injecté Android et procédure
   `phone location` → `weather`. Recommandation : commencer par la
   procédure, puis injecter un provider si l'expérience est trop lente.
7. **TTL** : les valeurs ci-dessus sont des points de départ ; à ajuster
   selon les sources.
8. **Version** : la livraison peut être une 0.3.0, avec migration des
   bases existantes.

## Fichiers prévus

Nouveaux :

- `jarvis/facts.py`
- `jarvis/knowledge.py`
- `jarvis/knowledge_sources.py`
- `jarvis/search.py`
- `jarvis/weather.py`
- `jarvis/tools/knowledge.py`
- `jarvis/tools/search.py`
- `jarvis/data/knowledge_templates.json`
- `scripts/check_live_tools.py`
- `tests/test_facts.py`
- `tests/test_knowledge.py`
- `tests/test_search.py`
- `tests/test_weather.py`
- `tests/test_agent_knowledge.py`

Modifiés :

- `jarvis/composite_memory.py`
- `jarvis/composite_builder.py`
- `jarvis/agent.py`
- `jarvis/toolset.py`
- `jarvis/tools/__init__.py`
- `jarvis/tools/weather.py`
- `jarvis/tools/news.py`
- `jarvis/news.py`
- `jarvis/verifier.py`
- `jarvis/commands.py`
- `jarvis/config.py`
- `config.example.json`
- `pyproject.toml`
- `android/buildozer.spec` (vérification `ddgs`)
- `README.md`
- `docs/ARCHITECTURE.md`
- `docs/BACKLOG.md`
- `docs/PACKAGING.md`
- `android/README.md`

## Définition de terminé

- [x] Le pilote `capital` fonctionne sur desktop, avec provenance et cache.
- [x] Le pilote `capital` est revalidé sur Android après reconstruction de
      l'APK 0.2.54, puis sur 0.2.55 et 0.2.56 (validation utilisateur du
      2026-11-19).
- [x] La météo réelle Open-Meteo fonctionne, sans mock, avec erreurs
      explicites et test live.
- [x] Les actualités réelles fonctionnent avec DDGS et RSS, avec
      regroupement et test live.
- [x] `search` est un vrai outil, réutilisé par `knowledge`.
- [x] Les templates `weather` et `news` permettent un hit mémoire sans
      LLM.
- [x] Aucun échec météo/news ne déclenche une réponse LLM inventée.
- [x] Aucune règle apprise n'est active sans validation humaine.
- [x] Les tests source passent ; la campagne live source est documentée.
- [x] La wheel 0.2.54 est construite, inspectée et smoke-testée.
- [x] Les docs ne disent plus que la météo est un mock ou absente.
