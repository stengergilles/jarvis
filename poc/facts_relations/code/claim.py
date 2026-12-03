from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any

from quantity import normalize_value, parse_number
from schema import slug

LANGUAGE = "en"


def norm_space(value: str) -> str:
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = re.sub(r"[\u200b-\u200d\ufeff]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def lower(value: str) -> str:
    return norm_space(value).lower()


def normalize_claim_relations(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    result = []
    seen = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = slug(item.get("name") or "")
        if not name or name in seen:
            continue
        seen.add(name)
        result.append(
            {
                "name": name,
                "description": str(item.get("description") or "").strip(),
                "subject_type": str(item.get("subject_type") or "entity").strip(),
                "object_type": str(item.get("object_type") or "text").strip(),
                "predicate_aliases": [
                    str(alias).strip()
                    for alias in (item.get("predicate_aliases") or [])
                    if str(alias).strip()
                ],
                "value_type": str(item.get("value_type") or "text").strip(),
                "unit": str(item.get("unit") or "").strip() or None,
                "aliases": [
                    str(alias).strip()
                    for alias in (item.get("aliases") or [])
                    if str(alias).strip()
                ],
                "language": LANGUAGE,
            }
        )
    return result


def relation_prompt(text: str, max_relations: int = 15) -> str:
    return f"""Design a claim-level relation schema for this text.
A relation must describe a predicate with a subject and an object, not a topic.
Respond only with JSON.

LANGUAGE = "{LANGUAGE}"

Schema:
{{"relations":[
  {{
    "name": "located_in_region",
    "description": "The city is located in an administrative region.",
    "subject_type": "city",
    "predicate_aliases": ["located in", "situated in", "part of"],
    "object_type": "administrative_region",
    "value_type": "entity",
    "unit": null,
    "aliases": ["region"]
  }}
]}}

Rules:
- derive relations from the text, no pre-existing relation list;
- 6 to {max_relations} relations maximum;
- predicate_aliases must be surface forms likely to appear in a quote;
- subject_type and object_type must constrain the claim;
- avoid topic relations such as "region" alone;
- for scalar measures use value_type number/integer;
- no explanations outside JSON.

TEXT:
{text}
"""


def facts_prompt(text: str, relations: list[dict[str, Any]], section_id: str) -> str:
    catalog = "\n".join(
        f"- {item['name']} | subject={item.get('subject_type')} | object={item.get('object_type')} | predicates={item.get('predicate_aliases')}"
        for item in relations
    )
    return f"""Extract claims from this text.
A claim must be explicitly asserted by the quote.
Do not extract a fact just because two entities co-occur.
Respond only with JSON.

SUBJECT = "Paris"
SECTION_ID = "{section_id}"
LANGUAGE = "{LANGUAGE}"

Allowed relations:
{catalog}

Schema:
{{"facts":[{{
  "subject": "Paris",
  "subject_span": "Paris",
  "predicate": "relation_name",
  "predicate_span": "exact words in the quote",
  "object": "value",
  "object_span": "exact words in the quote",
  "unit": null,
  "qualifiers": {{}},
  "quote": "exact quote",
  "section": "{section_id}"
}}]}}

Rules:
- subject must be Paris;
- subject_span, predicate_span and object_span must be exact substrings of quote;
- the quote must assert the claim, not merely mention the entities;
- if the quote is about another entity (museum, network, company), do not extract it as a Paris claim;
- predicate must match one of the relation predicate_aliases;
- one claim per fact;
- numbers as numbers where possible; put units/scope/date in qualifiers;
- no inference, no outside knowledge;
- section must be exactly SECTION_ID.

TEXT:
{text}
"""


def _span_in_span(span: str, quote: str) -> bool:
    return bool(norm_space(span)) and norm_space(span).lower() in norm_space(quote).lower()


def _predicate_supported(predicate_span: str, relation: dict[str, Any]) -> bool:
    span = lower(predicate_span)
    aliases = [lower(alias) for alias in relation.get("predicate_aliases") or []]
    return any(alias and (alias in span or span in alias) for alias in aliases)


def _object_supported(obj: Any, object_span: str) -> bool:
    if isinstance(obj, (int, float)) and not isinstance(obj, bool):
        parsed = parse_number(object_span)
        if parsed is not None:
            return abs(parsed[0] - float(obj)) <= max(0.5, abs(parsed[0]) * 1e-6)
        return str(obj) in object_span
    if isinstance(obj, list):
        return all(str(item).lower() in object_span.lower() for item in obj)
    return lower(str(obj)) in lower(object_span) or lower(object_span) in lower(str(obj))


def validate_claim(
    item: dict[str, Any],
    text: str,
    relations: list[dict[str, Any]],
    subject: str = "Paris",
    section_id: str | None = None,
) -> tuple[dict[str, Any] | None, list[str]]:
    errors: list[str] = []
    quote = norm_space(str(item.get("quote") or ""))
    if not quote or quote.lower() not in norm_space(text).lower():
        errors.append("quote_not_in_source")
    relation_name = slug(item.get("predicate") or "")
    relation = next((rel for rel in relations if rel["name"] == relation_name), None)
    if relation is None:
        errors.append("unknown_relation")
    if str(item.get("subject") or "").strip() != subject:
        errors.append("wrong_subject")

    # Local models sometimes return a full sentence as subject_span, or
    # normalize a number ("twenty" -> "20"). Keep the validator strict about
    # facts, but repair spans when the exact value is present in the quote.
    subject_span = norm_space(str(item.get("subject_span") or ""))
    predicate_span = norm_space(str(item.get("predicate_span") or ""))
    object_span = norm_space(str(item.get("object_span") or ""))
    raw_obj = item["value"] if "value" in item else item.get("object")
    normalized, normalized_unit, normalized_qualifiers, precision, value_error = normalize_value(
        raw_obj,
        item.get("unit"),
        object_span,
        relation,
    )
    if value_error:
        errors.append(value_error)
    obj = normalized
    if not _span_in_span(subject_span, quote) and _span_in_span(subject, quote):
        subject_span = subject
    if not _span_in_span(predicate_span, quote) and relation:
        for alias in relation.get("predicate_aliases") or []:
            if _span_in_span(alias, quote):
                predicate_span = alias
                break
    if not _span_in_span(object_span, quote):
        if isinstance(raw_obj, str) and _span_in_span(raw_obj, quote):
            object_span = raw_obj
        elif isinstance(raw_obj, (int, float)) and not isinstance(raw_obj, bool) and _span_in_span(str(raw_obj), quote):
            object_span = str(raw_obj)

    if not _span_in_span(subject_span, quote):
        errors.append("subject_span_not_in_quote")
    if subject.lower() not in subject_span.lower():
        errors.append("subject_span_does_not_match_subject")
    if not _span_in_span(predicate_span, quote):
        errors.append("predicate_span_not_in_quote")
    if not _span_in_span(object_span, quote):
        errors.append("object_span_not_in_quote")
    if relation and not _predicate_supported(predicate_span, relation):
        errors.append("predicate_not_allowed")
    if not value_error and not _object_supported(obj, object_span):
        errors.append("object_not_in_object_span")
    if section_id and str(item.get("section") or section_id) != section_id:
        errors.append("wrong_section")
    if errors:
        return None, errors
    assert relation is not None
    claim = {
        "subject": subject,
        "relation": relation_name,
        "value": obj,
        "unit": normalized_unit,
        "precision": precision,
        "qualifiers": {**normalized_qualifiers, **(
            item.get("qualifiers") if isinstance(item.get("qualifiers"), dict) else {}
        )},
        "claim": {
            "subject_span": subject_span,
            "predicate_span": predicate_span,
            "object_span": object_span,
        },
        "source": {
            "section_id": section_id or item.get("section"),
            "section": section_id or item.get("section"),
            "quote": quote,
            "quote_found": True,
            "origin": "llm_claim",
        },
        "status": "validated",
    }
    return claim, []
