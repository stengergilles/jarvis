from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Callable

from claim import normalize_claim_relations, validate_claim
from context import Document, find_sentence, resolve_subject, sentence_context
from extract_compact import MODEL, request_json
from fact_merge import merge_facts
from jarvis.api_llm import OpenAICompatClient
from jarvis.config import Config
from schema import relation_for, slug
from schema_registry import canonicalize_relations, load_registry, registry_prompt

BASE = Path(__file__).resolve().parent
SKIP_SECTIONS = {
    "See also",
    "Notes",
    "References",
    "Further reading",
    "External links",
    "Bibliography",
}


def make_client() -> OpenAICompatClient:
    """Client for a Kaggle-local llama-server OpenAI-compatible endpoint."""
    base_url = os.environ.get("POC_BASE_URL", "http://127.0.0.1:8080/v1")
    model = os.environ.get("POC_MODEL", "local-model")
    api_key = os.environ.get("POC_API_KEY", "")
    cfg = Config(
        llm_provider="openai_compatible",
        llm_base_url=base_url,
        llm_model=model,
        llm_api_key=api_key,
        llm_timeout=300,
        memory_enabled=False,
        file_roots=["/tmp"],
        audit_log=str(BASE / "ingest-audit.log"),
        history_file=str(BASE / "ingest-history"),
        slot_dir=str(BASE / "ingest-slots"),
    )
    return OpenAICompatClient(cfg)


def section_text(section) -> str:
    return "\n\n".join(paragraph.text for paragraph in section.paragraphs).strip()


def schema_text(document: Document, subject: str, max_total_chars: int | None = None) -> str:
    max_total_chars = max_total_chars or int(os.environ.get("POC_SCHEMA_CHARS", "9000"))
    blocks = []
    used = 0
    for section in document.sections:
        if section.title in SKIP_SECTIONS:
            continue
        body = section_text(section)
        if not body:
            continue
        allowance = min(len(body), max(600, max_total_chars // 12))
        block = f"## {section.title}\n{body[:allowance]}"
        if used + len(block) > max_total_chars:
            break
        blocks.append(block)
        used += len(block)
    return "\n\n".join(blocks)


def schema_prompt(document: Document, subject: str, known_relations: list[dict[str, Any]] | None = None, max_relations: int = 15) -> str:
    text = schema_text(document, subject)
    known = registry_prompt(known_relations or [])
    return f"""Design a claim-level relation schema for the English Wikipedia article about {subject}.
You choose the relation names yourself. There is no pre-existing vocabulary.
Respond only with JSON.

LANGUAGE = "en"
SUBJECT = "{subject}"

Schema:
{{"relations":[{{
  "name":"snake_case_relation_name",
  "description":"one sentence",
  "subject_type":"entity type",
  "predicate_aliases":["surface form likely in text"],
  "object_type":"entity type",
  "value_type":"text|integer|number|date|list|entity|boolean",
  "unit":null
}}]}}

Rules:
- derive relations from this article;
- 6 to {max_relations} relations maximum;
- one relation per concept;
- do not create separate relations for scopes of the same measure;
- use qualifiers for scope, date and unit;
- include a distinct relation for every explicitly measured value (population, area, density, elevation, date) that the article states;
- value_type must match object_type: use boolean only for a yes/no property, never for a country, region or entity;
- predicate aliases must be surface forms likely to appear in a quote;
- do not turn an external organisation, person, place, or operator into the article subject;
- no explanations outside JSON.

KNOWN CANONICAL RELATIONS (reuse these whenever the concept matches exactly):
{known}

Rules for the known catalog:
- do not create a synonym of a known relation;
- if the article needs a genuinely new concept, add it with a new snake_case name;
- if a known relation has a different scope or unit, use qualifiers rather than a new name;
- the known catalog is authoritative for names, value types and units.

TEXT:
{text}
"""


def facts_prompt(text: str, relations: list[dict[str, Any]], subject: str, section_id: str) -> str:
    catalog = "\n".join(
        f"- {item['name']} | subject={item.get('subject_type')} | object={item.get('object_type')} | predicates={item.get('predicate_aliases')}"
        for item in relations
    )
    return f"""Extract 3 to 8 claims from this section.
A claim must be explicitly asserted by the quote.
Do not extract a fact just because two entities co-occur.
Respond only with JSON.

SUBJECT = "{subject}"
SECTION_ID = "{section_id}"
LANGUAGE = "en"

Allowed relations:
{catalog}

Schema:
{{"facts":[{{
  "subject":"{subject}",
  "subject_span":"exact words in quote",
  "predicate":"relation_name",
  "predicate_span":"exact words in quote",
  "object":"value",
  "object_span":"exact words in quote",
  "unit":null,
  "qualifiers":{{}},
  "quote":"exact quote",
  "section":"{section_id}"
}}]}}

Rules:
- the subject must be {subject};
- subject_span must be exactly the subject surface form (for example "{subject}"), never a whole sentence;
- subject_span, predicate_span and object_span must be exact substrings of quote;
- object_span must use the exact surface form from the quote; do not rewrite "twenty" as "20" in the span;
- the quote must assert the claim, not merely mention entities;
- if the quote is about another entity, do not extract it as a claim about {subject};
- predicate must match one of that relation's predicate_aliases;
- extract every explicit numeric fact in the section, including city and metropolitan population, area, density and dates;
- one claim per fact;
- numbers as numbers where possible, and put units/date/scope in qualifiers;
- section must be exactly SECTION_ID;
- no inference, no outside knowledge;
- no explanations outside JSON.

TEXT:
{text}
"""


def derive_contracts(facts: list[dict[str, Any]], relations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_relation: dict[str, list[dict[str, Any]]] = {}
    for fact in facts:
        by_relation.setdefault(fact["relation"], []).append(fact)
    rel_by_name = {item["name"]: item for item in relations}
    contracts = []
    for name in sorted(by_relation):
        group = by_relation[name]
        relation = rel_by_name.get(name, {})
        value_type = relation.get("value_type")
        if value_type in {"integer", "number"}:
            question_types = ["how_many"]
        elif name in {"current_mayor", "security_responsibility"}:
            question_types = ["who", "what", "which", "yes_no"]
        else:
            question_types = ["what", "which", "yes_no"]
        values = {json.dumps(fact.get("value"), ensure_ascii=False, sort_keys=True) for fact in group}
        dated = any(
            any(key in (fact.get("qualifiers") or {}) for key in ("date", "year", "as_of", "period"))
            for fact in group
        )
        contracts.append(
            {
                "relation": name,
                "question_types": question_types,
                "default_scope": None,
                "temporal_policy": "latest_per_scope" if dated else "all",
                "ambiguity_policy": "list_with_qualifiers" if len(values) > 1 else "scalar",
                "conflict_policy": "show_all_sources",
                "max_items": min(10, max(2, len(values))),
                "multi_valued": False,
            }
        )
    return contracts


def extract_document(
    document: Document,
    source: dict[str, Any],
    *,
    client: OpenAICompatClient | None = None,
    max_sections: int = 12,
    relation_caller: Callable[[str, int], dict[str, Any]] | None = None,
    facts_caller: Callable[[str, int], dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """One generic LLM extractor for any article.

    The schema is discovered from this document only. There is no Paris
    schema or Paris prompt embedded in this function.
    """
    subject = source["title"]
    client = client or make_client()
    relation_caller = relation_caller or (lambda prompt, max_tokens: request_json(client, prompt, max_tokens))
    facts_caller = facts_caller or (lambda prompt, max_tokens: request_json(client, prompt, max_tokens))

    known_relations = load_registry()
    schema_raw = relation_caller(
        schema_prompt(document, subject, known_relations=known_relations),
        2200,
    )
    candidates = normalize_claim_relations(
        schema_raw.get("relations") if isinstance(schema_raw, dict) else []
    )
    relations, _registry = canonicalize_relations(candidates, subject=subject)
    # The registry is the allowed vocabulary for the fact pass. Include all
    # canonical and previously discovered relations, not only the subset the
    # schema model happened to return for this article.
    relations = list(_registry)
    if not relations:
        raise RuntimeError("schema discovery returned no relations")

    facts: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    sections = [
        section
        for section in document.sections
        if section.title not in SKIP_SECTIONS and section_text(section)
    ][:max_sections]
    for section in sections:
        text = section_text(section)[:3500]
        raw = facts_caller(facts_prompt(text, relations, subject, section.title), 2200)
        for item in ((raw.get("facts") or []) if isinstance(raw, dict) else []):
            if not isinstance(item, dict):
                continue
            item = dict(item)
            item["predicate"] = relation_for(str(item.get("predicate") or ""), relations)
            claim, errors = validate_claim(
                item,
                text,
                relations,
                subject=subject,
                section_id=section.title,
            )
            if claim is None:
                rejected.append({"section": section.title, "item": item, "errors": errors})
                continue
            sentence = find_sentence(document, claim["source"]["quote"])
            if sentence is not None:
                resolved = resolve_subject(
                    sentence.text,
                    sentence.previous_text,
                    article_subject=subject,
                )
                claim["context"] = sentence_context(document, sentence)
                claim["subject_source"] = resolved["subject_source"]
                claim["antecedent_quote"] = resolved["antecedent"]
            else:
                claim["context"] = {"document": subject, "section": section.title}
                claim["subject_source"] = "unknown"
            claim["source"]["task_id"] = f"{slug(subject)}-llm"
            claim["status"] = "validated"
            facts.append(claim)

    merged, report = merge_facts(facts)
    for index, fact in enumerate(merged, start=1):
        fact["id"] = f"f{index:03d}"
    contracts = derive_contracts(merged, relations)
    if not merged:
        raise RuntimeError(f"no validated claims; rejected={rejected[:3]}")
    return merged, relations, contracts
