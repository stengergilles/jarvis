from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from claim import validate_claim
from context import build_document, find_sentence, resolve_subject, sentence_context
from extract_compact import MODEL, request_json
from factbase import BASE, load_bundle
from jarvis.api_llm import OpenAICompatClient
from jarvis.config import Config

KEY_FILE = Path("/data/data/com.termux/files/home/.openrouter_key")
SOURCE = BASE / "factbase" / "documents" / "lyon" / "source" / "article.txt"
RELATIONS_PATH = BASE / "relations_claim_context_v10.json"
CONTRACTS_PATH = BASE / "answer_contracts_v10.json"
SELECTED = [
    "Introduction",
    "Geography",
    "Administration",
    "Economy",
    "Demographics",
    "Transport",
    "International relations",
]


def make_client() -> OpenAICompatClient:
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
        audit_log=str(BASE / "lyon-audit.log"),
        history_file=str(BASE / "lyon-history"),
        slot_dir=str(BASE / "lyon-slots"),
    )
    return OpenAICompatClient(cfg)


def make_prompt(document, relations: list[dict[str, Any]]) -> str:
    catalog = "\n".join(
        f"- {item['name']} | {item.get('value_type')} | aliases={item.get('predicate_aliases')}"
        for item in relations
    )
    blocks = []
    for section in document.sections:
        if section.title not in SELECTED:
            continue
        body = "\n\n".join(paragraph.text for paragraph in section.paragraphs)
        blocks.append(f"## {section.title}\n{body}")
    text = "\n\n".join(blocks)
    return f"""Extract 8 to 12 high-confidence facts about Lyon from this text.
Use only the allowed relations below. Do not invent facts.

SUBJECT = "Lyon"
LANGUAGE = "en"

Allowed relations:
{catalog}

Return only compact JSON:
{{"facts":[{{
  "subject":"Lyon",
  "subject_span":"Lyon",
  "predicate":"relation_name",
  "predicate_span":"exact words in the quote",
  "object":"value",
  "object_span":"exact words in the quote",
  "unit":null,
  "qualifiers":{{}},
  "quote":"exact quote",
  "section":"section title"
}}]}}

Rules:
- subject must be Lyon;
- quote must be an exact substring of the provided text;
- subject_span, predicate_span, object_span must be exact substrings of quote;
- predicate must match one of that relation's predicate_aliases;
- numbers as numbers where the text gives them;
- put date, scope and unit in qualifiers;
- do not turn an external organisation, venue, person or transport operator into a Lyon fact;
- one claim per fact;
- no explanations outside JSON.

TEXT:
{text}
"""


def derive_contracts(facts: list[dict[str, Any]], relations: list[dict[str, Any]], existing: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_relation = {item["relation"]: item for item in existing}
    rel_by_name = {item["name"]: item for item in relations}
    used = {fact["relation"] for fact in facts}
    for name in sorted(used):
        if name in by_relation:
            continue
        relation = rel_by_name.get(name, {})
        value_type = relation.get("value_type")
        if value_type in {"integer", "number"}:
            qtypes = ["how_many"]
        elif name in {"current_mayor", "security_responsibility"}:
            qtypes = ["who", "what", "which", "yes_no"]
        else:
            qtypes = ["what", "which", "yes_no"]
        by_relation[name] = {
            "relation": name,
            "question_types": qtypes,
            "default_scope": None,
            "temporal_policy": "latest_per_scope" if any(
                any(k in (fact.get("qualifiers") or {}) for k in ("date", "year", "as_of", "period"))
                for fact in facts
                if fact["relation"] == name
            ) else "all",
            "ambiguity_policy": "list_with_qualifiers" if len({str(fact.get("value")) for fact in facts if fact["relation"] == name}) > 1 else "scalar",
            "conflict_policy": "show_all_sources",
            "max_items": 4,
            "multi_valued": False,
        }
    return [by_relation[key] for key in sorted(by_relation)]


def extract_lyon(document, source: dict[str, Any]):
    relations = json.loads(RELATIONS_PATH.read_text(encoding="utf-8"))["relations"]
    existing_contracts = json.loads(CONTRACTS_PATH.read_text(encoding="utf-8"))["contracts"]
    client = make_client()
    raw = request_json(client, make_prompt(document, relations), 3000)
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for index, item in enumerate(raw.get("facts") or [], start=1):
        if not isinstance(item, dict):
            continue
        claim, errors = validate_claim(
            item,
            source["text"],
            relations,
            subject="Lyon",
            section_id=None,
        )
        if claim is None:
            rejected.append({"item": item, "errors": errors})
            continue
        sentence = find_sentence(document, claim["source"]["quote"])
        if sentence is not None:
            resolved = resolve_subject(sentence.text, sentence.previous_text, article_subject="Lyon")
            claim["context"] = sentence_context(document, sentence)
            claim["subject_source"] = resolved["subject_source"]
            claim["antecedent_quote"] = resolved["antecedent"]
        else:
            claim["context"] = {"document": "Lyon", "section": claim["source"].get("section")}
            claim["subject_source"] = "unknown"
        claim["source"]["task_id"] = "lyon-llm-1"
        claim["id"] = f"f{index:03d}"
        claim["status"] = "validated"
        accepted.append(claim)
    if not accepted:
        raise RuntimeError(f"no accepted Lyon claims; rejected={rejected[:3]}")
    contracts = derive_contracts(accepted, relations, existing_contracts)
    print(json.dumps({"accepted": len(accepted), "rejected": len(rejected), "rejected_sample": rejected[:3]}, ensure_ascii=False, indent=2))
    return accepted, relations, contracts


if __name__ == "__main__":
    from wikipedia_fetch import read_wikipedia

    bundle = read_wikipedia("Lyon", extractor=extract_lyon)
    print(json.dumps({"document": bundle.document_id, "facts": len(bundle.facts), "contracts": len(bundle.contracts)}, ensure_ascii=False, indent=2))
