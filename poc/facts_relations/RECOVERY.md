# Récupération du code POC

Date : 2026-12-03

Le code du premier POC a été retrouvé dans la base de sessions OpenCode :

```text
/root/.local/share/opencode/opencode.db
session: ses_e9bd0ec40ffekmjCKhfMdFW4k4
```

La récupération a rejoué les appels d'outils `write` et `edit` de la session,
puis extrait les fichiers créés par les commandes shell `cat > ... <<EOF`.

## Résultat

```text
63 fichiers Python/JSON récupérés
répertoire : poc/facts_relations/code/
```

Le code couvre notamment :

```text
context.py
claim.py
claim_cli.py
factbase.py
query_factbase.py
query_contract_engine.py
wikipedia_fetch.py
llm_extract.py
build_v8.py / build_v9.py / build_v10.py
scripts de découverte et de fusion
tests unitaires du POC
```

## Limites

- Les données générées (`facts_claim_context_v10.json`, `relations_*`,
  `answer_contracts_*`, sources Wikipédia, `mcp_output/`) ne sont pas toutes
  récupérées.
- Certaines éditions ont échoué pendant le rejeu (`oldString not found`), donc
  certains fichiers peuvent être dans une version intermédiaire.
- Les chemins `/tmp/opencode/facts_relations_poc` ont été remplacés par le
  répertoire `code/`.
- Les tests récupérés ne sont pas tous exécutables sans les données d'origine.

Le code est maintenant dans l'arborescence principale et ne doit plus être
stocké uniquement sous `/tmp`.
