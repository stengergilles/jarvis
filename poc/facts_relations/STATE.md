# État du POC — faits et relations contextuels

Date : **2 décembre 2026**

## 1. Résumé exécutif

Le POC a été développé dans :

```text
/tmp/opencode/facts_relations_poc
```

Au 2 décembre 2026, ce répertoire **n'existe plus**. Le venv associé non plus :

```text
/tmp/opencode/facts_relations_poc        absent
/tmp/opencode/jarvis-proot-final-venv    absent
```

Aucune copie n'a été trouvée dans :

```text
/data/data/com.termux/files/home
/tmp
/sdcard
```

Le nettoyage de `/tmp` a donc supprimé le POC exécutable. Ce document décrit le
**dernier état connu** et sert de base de reprise.

Le seul artefact persistant dans le dépôt `jarvis` est la commande locale :

```text
.opencode/commands/claim-extract.md
```

Elle pointe encore vers le chemin `/tmp` disparu et n'est donc plus utilisable
telle quelle.

Aucun fichier applicatif de `jarvis` n'a été modifié par le POC.

---

## 2. Objectif du POC

Construire une mémoire de faits à partir d'articles Wikipédia, avec :

- découverte du schéma par LLM ;
- extraction de claims avec contexte explicite ;
- validation stricte des citations et des spans ;
- réponses avec portée, date et qualifiers ;
- plusieurs documents sans écrasement mutuel ;
- un seul extracteur générique pour tous les sujets ;
- appels LLM économes et plafonnés.

---

## 3. Dernier état connu des données

### Paris

```text
Document         : paris
Faits            : 59
Relations schéma : 47
Relations usage  : 34
Contrats         : 34
IDs              : paris:f001 … paris:f059
```

Provenance :

```text
Migration de facts_claim_context_v10.json
Schéma découvert lors des passes Paris
```

Quarantaine Paris :

```text
municipal_park_count = "Two"
raison : relation_semantics_not_total_count
```

Le doublon `capital_of = France` avait été classé comme doublon ignoré.

### Lyon

```text
Document         : lyon
Faits            : 4
Relations schéma : 47
Relations usage  : 3
Contrats         : 34
IDs              : lyon:f001 … lyon:f004
```

Faits :

```text
Lyon — capital_of          → the Gauls (période romaine)
Lyon — population          → 519 127 (2023, territoire municipal)
Lyon — hosts_organization  → Interpol
Lyon — hosts_organization  → International Agency for Research on Cancer
```

Faits rejetés :

```text
major_railway_station_count = 2  → "two" non numérique
metro_line_count = 4              → sujet/prédicat/objet invalides
```

Provenance importante :

```text
Lyon a été extrait avec le schéma Paris.
Ce n'est PAS une ingestion générique.
```

---

## 4. Architecture réalisée

### Base documentaire

```text
factbase/
  catalog.json
  documents/
    paris/
      document.json
      facts.json
      relations.json
      contracts.json
      source/article.txt
    lyon/
      document.json
      facts.json
      relations.json
      contracts.json
      source/article.txt
```

Les IDs sont namespacés :

```text
paris:f001
lyon:f001
```

Il n'y a pas de fusion des faits entre documents.

### Catalogue

```json
{
  "documents": {
    "paris": {
      "subject": "Paris",
      "fact_count": 59
    },
    "lyon": {
      "subject": "Lyon",
      "fact_count": 4
    }
  }
}
```

### Schémas et contrats

À la fin, le schéma et les contrats étaient encore **copiés par document**.
Il n'y avait pas encore d'index global unique des relations.

---

## 5. Un seul extracteur générique

Le dernier module d'ingestion était :

```text
llm_extract.py
```

Fonction principale :

```python
extract_document(document, source)
```

Principe :

```text
1. découvrir le schéma à partir de CE document
2. extraire les claims avec CE schéma
3. valider les claims avec CE sujet
4. dériver les contrats depuis CES faits
5. retourner facts + relations + contracts
```

Le prompt de découverte ne contient **pas** le schéma Paris.

Le même extracteur a été testé avec :

```text
Lyon  → schéma synthétique located_in
Ants  → schéma synthétique lives_in
```

Cela vérifie qu'il n'est pas lié à Paris.

### Important

Le code générique existe, mais les données actives Paris/Lyon n'ont pas été
régénérées avec lui :

```text
Paris : migré depuis v10
Lyon  : ancien extracteur avec schéma Paris
```

L'ancien fichier était conservé sous :

```text
legacy_lyon_extract.py
```

Il ne doit plus être utilisé pour de nouvelles ingestions.

---

## 6. `read_wikipedia`

Fonction :

```python
from read_wikipedia import read_wikipedia

bundle = read_wikipedia("Lyon")
```

Comportement final prévu :

```text
fetch Wikipédia
→ cache source
→ build_document
→ extract_document
   → schéma local
   → claims locaux
   → contrats locaux
→ sauvegarde documentaire
```

Sans LLM :

```python
read_wikipedia("Lyon", use_llm=False)
```

Un document existant avec des faits n'est pas remplacé sans `refresh=True`.

---

## 7. Requêtes multi-documents

Moteur final :

```text
query_factbase.py
```

Ancien point d'entrée conservé :

```text
query_contract_engine.py
```

Comportement :

- une question sur Paris reste sur Paris ;
- une question sur Lyon reste sur Lyon ;
- une question nommant les deux produit une comparaison par sujet ;
- les conflits ne sont calculés qu'à l'intérieur d'un même sujet, même relation,
  même scope et même date ;
- aucun merge inter-documents.

### Binding des arguments

Le hardcode `France` a été supprimé.

Exemples validés :

```text
What is the capital of France?
→ Paris uniquement

What is the capital of Italy?
→ abstain

Is Paris twinned with Rome?
→ Rome

Does Paris host UNESCO?
→ UNESCO uniquement

Is Paris in Île-de-France?
→ Île-de-France

Who is the current mayor of Paris?
→ fonctionne toujours

What is the population of Paris?
→ retourne les variantes de population
```

Le moteur :

1. détecte la relation ;
2. détecte le ou les sujets ;
3. détecte l'objet :
   - d'abord par une valeur déjà présente dans les faits ;
   - sinon par la fin de la question après le prédicat ;
4. filtre sur subject et/ou object.

Les relations de mesure (`population`, `area`, etc.) ne prennent pas le sujet
après `of` comme objet.

Limite connue :

```text
Les acronymes OECD / ESA ne sont pas résolus vers leurs noms complets.
```

---

## 8. Politique de retry LLM

Implémentée dans :

```text
llm_extract.py
```

Fonction :

```python
request_json_policy(...)
```

Règles :

```text
429 ou erreur réseau :
  1 retry maximum
  si le retry échoue → arrêt

Sortie vide :
  1 retry maximum
  si le retry échoue → arrêt

JSON invalide :
  2 retries maximum
  température augmentée à chaque retry
  erreur de parsing réinjectée dans le prompt
```

Un budget global d'appels existe :

```text
CallBudget(limit=...)
```

Le script de réingestion utilisait :

```text
41 nouveaux appels maximum
```

pour rester sous la limite de 50.

Tests associés :

- 429 puis succès ;
- réseau puis succès ;
- sortie vide puis succès ;
- JSON invalide avec deux retries ;
- budget hard cap.

---

## 9. Dernière tentative de réingestion générique

Un test des deux documents avec le nouvel extracteur a été lancé.

Coût théorique de base :

```text
Paris : 1 schéma + 12 sections = 13 appels
Lyon  : 1 schéma + 11 sections = 12 appels
Total : 25 appels
```

Le quota permettait ce total.

Résultat réel :

```text
429 provider après 13 appels
Paris : échec partiel
Lyon  : échec au schéma/retry
```

Aucun document actif n'a été écrasé.

Rapport conservé (avant disparition de /tmp) :

```text
audit/reingest_generic/report.json
```

Aucun `paris.json` ou `lyon.json` de réingestion n'avait été produit.

Dernière mesure du quota OpenRouter :

```text
9/50 utilisés
41 restants
```

Cette mesure date du 26 novembre 2026. La date est maintenant le 2 décembre 2026 ;
le quota journalier a probablement été réinitialisé, mais il n'a pas été
revérifié après la disparition du venv.

---

## 10. Tests

Dernier résultat connu :

```text
101 tests OK
```

Couverture :

- extraction et validation des claims ;
- contexte ;
- fusion de faits ;
- normalisation de noms ;
- WordNet ;
- récupération de schéma ;
- contrats ;
- requêtes multi-documents ;
- isolation Paris/Lyon ;
- binding des arguments ;
- politique de retry ;
- budget LLM.

---

## 11. Limites et points ouverts

1. **Le POC exécutable est perdu** : `/tmp` a été nettoyé.
2. Les données actives Paris/Lyon ne sont plus accessibles.
3. Paris et Lyon n'ont pas été régénérés avec le dernier extracteur générique.
4. Les schémas/contrats sont encore dupliqués par document.
5. Pas d'index global unique des relations.
6. Pas de résolution d'acronymes (`OECD`, `ESA`).
7. Lyon n'a que 4 faits et reste une démo.
8. Le réingestion complète peut produire des 429 même sous la limite de quota.
9. Le code de réingestion n'a pas de reprise partielle après 429.
10. La commande OpenCode pointe vers un chemin `/tmp` disparu.

---

## 12. Recommandations pour la suite

### Stockage

Ne plus stocker le POC uniquement dans `/tmp`.

Cible recommandée :

```text
/data/data/com.termux/files/home/jarvis/poc/facts_relations/
```

ou un dépôt Git dédié.

### Reprise

1. Recréer le répertoire POC dans le dépôt persistant.
2. Restaurer les sources Paris et Lyon.
3. Reconstruire les modules à partir de ce document et de l'historique.
4. Refaire tourner les tests.
5. Utiliser `llm_extract.extract_document` comme unique extracteur.
6. Ingérer Paris et Lyon avec un budget explicite et une reprise par section.
7. Ajouter un index global des relations et des contrats.
8. Mettre à jour `.opencode/commands/claim-extract.md` vers le nouveau chemin.

### Priorité si on reprend

```text
1. Persistance du code et des données
2. Extracteur générique par article
3. Réingestion contrôlée de Paris
4. Réingestion contrôlée de Lyon
5. Comparaison des schémas Paris/Lyon
6. Query engine multi-documents
```

---

## 13. Fichiers du dernier état connu

Ces chemins sont historiques et ne sont plus présents aujourd'hui.

```text
facts_claim_context_v10.json
relations_claim_context_v10.json
answer_contracts_v10.json
factbase/catalog.json
factbase/documents/paris/
factbase/documents/lyon/
llm_extract.py
wikipedia_fetch.py
read_wikipedia.py
query_factbase.py
query_contract_engine.py
factbase.py
reingest_generic.py
legacy_lyon_extract.py
test_argument_binding.py
test_llm_extract.py
test_llm_request.py
audit/reingest_generic/report.json
.opencode/commands/claim-extract.md
```

---

## 14. Conclusion

Le POC a atteint un état fonctionnel mono- puis multi-document :

```text
Paris : 59 faits
Lyon  : 4 faits
101 tests
un extracteur générique
query multi-documents avec binding d'arguments
retry policy plafonnée
```

Mais son emplacement `/tmp` a été nettoyé. La prochaine action n'est donc pas
une nouvelle extraction : c'est d'abord de **restaurer le POC dans un stockage
persistant** et de remettre la commande OpenCode sur ce chemin.
