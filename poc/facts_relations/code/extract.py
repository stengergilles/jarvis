from __future__ import annotations

import json
import re
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any

BASE = Path(__file__).resolve().parent
REPO = Path("/data/data/com.termux/files/home/jarvis")
sys.path.insert(0, str(REPO))

from jarvis.api_llm import OpenAICompatClient  # noqa: E402
from jarvis.config import Config  # noqa: E402

MODEL = "particle-ai/particle-1:free"
KEY_FILE = Path("/data/data/com.termux/files/home/.openrouter_key")


def strip_accents(value: str) -> str:
    value = unicodedata.normalize("NFKD", value)
    return "".join(char for char in value if not unicodedata.combining(char))


def normalize_space(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def relation_slug(value: str) -> str:
    value = strip_accents(str(value)).lower()
    value = re.sub(r"[^a-z0-9]+", "_", value)
    return value.strip("_") or "relation"


def load_input() -> str:
    return (BASE / "input.txt").read_text(encoding="utf-8")


def prompt_for(text: str) -> str:
    return f"""Tu construis une base de faits et son vocabulaire de relations à partir d'un texte.
Tu peux proposer toi-même les relations. Réponds uniquement avec un objet JSON.

TEXTE:
--- DEBUT ---
{text}
--- FIN ---

Schéma exact:
{{
  "relations": [
    {{
      "name": "population",
      "description": "Nombre d'habitants d'une entité.",
      "value_type": "integer",
      "unit": "habitants",
      "aliases": ["population", "habitants", "combien d'habitants"],
      "examples": ["Quelle est la population de Paris ?"]
    }}
  ],
  "facts": [
    {{
      "subject": "Paris",
      "relation": "population",
      "value": 2047602,
      "unit": "habitants",
      "qualifiers": {{"date": "2023-01-01", "scope": "commune"}},
      "quote": "citation exacte présente dans le texte",
      "section": "Introduction",
      "confidence": 0.9
    }}
  ]
}}

Règles:
- invente les relations nécessaires, en snake_case, avec des noms stables;
- ne crée pas deux relations pour le même sens;
- chaque fait doit référencer une relation déclarée;
- ne déduis rien qui ne soit écrit dans le texte;
- la citation doit être une sous-chaîne exacte du texte;
- mets les dates et les portées dans qualifiers;
- les nombres doivent être des nombres, les listes des listes;
- 8 à 20 relations et 20 à 40 faits maximum;
- si une information est absente, ne l'invente pas.
"""


def request_json(client: OpenAICompatClient, prompt: str) -> dict[str, Any]:
    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 4000,
        "temperature": 0.0,
        "stream": False,
        "response_format": {"type": "json_object"},
    }
    data = client._request(
        "POST", client.chat_url, payload, timeout=client.timeout, retries=1
    )
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ValueError("aucun choix")
    choice = choices[0] if isinstance(choices[0], dict) else {}
    message = choice.get("message") if isinstance(choice, dict) else {}
    if not isinstance(message, dict):
        message = {}
    content = message.get("content")
    if isinstance(content, list):
        content = "".join(
            str(part.get("text") or "") if isinstance(part, dict) else str(part)
            for part in content
        )
    text = str(content or "").strip()
    if not text:
        raise ValueError("contenu vide")
    return json.loads(text)


def normalize_relations(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = relation_slug(item.get("name") or "")
        if not name or name in seen:
            continue
        seen.add(name)
        result.append(
            {
                "name": name,
                "description": str(item.get("description") or "").strip(),
                "value_type": str(item.get("value_type") or "text").strip(),
                "unit": str(item.get("unit") or "").strip() or None,
                "aliases": [
                    str(alias).strip()
                    for alias in (item.get("aliases") or [])
                    if str(alias).strip()
                ],
                "examples": [
                    str(example).strip()
                    for example in (item.get("examples") or [])
                    if str(example).strip()
                ],
                "origin": "llm",
            }
        )
    return result


def infer_value_type(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "object"
    return "text"


def normalize_facts(raw: Any, text: str, relation_names: set[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not isinstance(raw, list):
        return [], []
    source_norm = normalize_space(text)
    facts: list[dict[str, Any]] = []
    auto_relations: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()

    for item in raw:
        if not isinstance(item, dict):
            continue
        subject = str(item.get("subject") or "Paris").strip()
        relation = relation_slug(item.get("relation") or "")
        value = item.get("value")
        if not subject or not relation or value in (None, "", []):
            continue

        if relation not in relation_names:
            relation_names.add(relation)
            auto_relations.append(
                {
                    "name": relation,
                    "description": "Relation créée automatiquement car citée par un fait.",
                    "value_type": infer_value_type(value),
                    "unit": str(item.get("unit") or "").strip() or None,
                    "aliases": [],
                    "examples": [],
                    "origin": "fact_only",
                }
            )

        quote = normalize_space(str(item.get("quote") or ""))
        quote_found = bool(quote) and quote in source_norm
        qualifiers = item.get("qualifiers")
        if not isinstance(qualifiers, dict):
            qualifiers = {}
        unit = str(item.get("unit") or "").strip() or None
        key = (
            subject,
            relation,
            json.dumps(value, ensure_ascii=False, sort_keys=True),
            json.dumps(qualifiers, ensure_ascii=False, sort_keys=True),
        )
        if key in seen:
            continue
        seen.add(key)
        facts.append(
            {
                "subject": subject,
                "relation": relation,
                "value": value,
                "unit": unit,
                "qualifiers": qualifiers,
                "source": {
                    "section": str(item.get("section") or "extrait").strip(),
                    "quote": quote,
                    "quote_found": quote_found,
                    "origin": "llm",
                },
                "confidence": float(item.get("confidence") or 0.0),
            }
        )
    return facts, auto_relations


def main() -> int:
    text = load_input()
    key = KEY_FILE.read_text(encoding="utf-8").strip()
    cfg = Config(
        llm_provider="openai_compatible",
        llm_base_url="https://openrouter.ai/api/v1",
        llm_model=MODEL,
        llm_api_key=key,
        llm_timeout=150,
        memory_enabled=False,
        remote_llm_enabled=False,
        file_roots=["/tmp"],
        audit_log=str(BASE / "audit.log"),
        history_file=str(BASE / "history"),
        slot_dir=str(BASE / "slots"),
    )
    client = OpenAICompatClient(cfg)

    raw_path = BASE / "raw_extraction.json"
    if raw_path.exists():
        print("Réponse brute en cache.")
        raw = json.loads(raw_path.read_text(encoding="utf-8"))
    else:
        prompt = prompt_for(text)
        last_error: Exception | None = None
        raw = {}
        for attempt in range(1, 3):
            try:
                print(f"Appel LLM free, tentative {attempt}…")
                raw = request_json(client, prompt)
                raw_path.write_text(
                    json.dumps(raw, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
                break
            except Exception as exc:
                last_error = exc
                print(f"Échec: {type(exc).__name__}: {str(exc)[:300]}")
                time.sleep(2)
        if not raw:
            print("Extraction impossible.")
            return 2

    relations = normalize_relations(raw.get("relations"))
    relation_names = {item["name"] for item in relations}
    facts, auto_relations = normalize_facts(raw.get("facts"), text, relation_names)
    relations.extend(auto_relations)

    for index, relation in enumerate(relations, start=1):
        relation["id"] = f"r{index:03d}"
    for index, fact in enumerate(facts, start=1):
        fact["id"] = f"f{index:03d}"

    relations_payload = {
        "version": 1,
        "source": "Paris / extrait Wikipédia",
        "model": MODEL,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "relations": relations,
    }
    facts_payload = {
        "version": 1,
        "source": "Paris / extrait Wikipédia",
        "model": MODEL,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "facts": facts,
    }
    (BASE / "relations.json").write_text(
        json.dumps(relations_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (BASE / "facts.json").write_text(
        json.dumps(facts_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    report = {
        "relation_count": len(relations),
        "fact_count": len(facts),
        "auto_relations": [item["name"] for item in auto_relations],
        "quotes_not_found": [
            {"id": fact["id"], "quote": fact["source"]["quote"]}
            for fact in facts
            if not fact["source"]["quote_found"]
        ],
        "low_confidence": [
            {"id": fact["id"], "confidence": fact["confidence"]}
            for fact in facts
            if fact["confidence"] < 0.5
        ],
    }
    (BASE / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    print(f"Relations: {len(relations)}")
    print(f"Faits: {len(facts)}")
    print(f"Citations non trouvées: {len(report['quotes_not_found'])}")
    print(f"Relations auto: {report['auto_relations']}")
    print("Fichiers écrits: relations.json, facts.json, report.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
