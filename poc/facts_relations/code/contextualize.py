from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

BASE = Path(__file__).resolve().parent
WIKI = BASE / "wiki_en" / "full"
sys.path.insert(0, str(BASE))

from claim import _object_supported, _predicate_supported, _span_in_span, norm_space
from context import (
    ARTICLE_SUBJECT,
    build_document,
    find_sentence,
    resolve_subject,
    sentence_context,
)
from schema import slug


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    text = (WIKI / "article.txt").read_text(encoding="utf-8")
    document = build_document(text, revid=1387264909)
    relations_payload = load(BASE / "relations_claim_full.json")
    relations = {item["name"]: item for item in relations_payload["relations"]}
    facts = load(BASE / "facts_claim_full.json")["facts"]

    context_index = [
        {
            "id": sentence.id,
            "section_id": sentence.section_id,
            "paragraph_id": sentence.paragraph_id,
            "text": sentence.text,
            "previous": sentence.previous_text,
        }
        for sentence in document.sentences
    ]
    (BASE / "article_context_index.json").write_text(
        json.dumps(context_index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    contextualized = []
    for fact in facts:
        sentence = find_sentence(document, fact.get("source", {}).get("quote", ""))
        context = sentence_context(document, sentence) if sentence else {
            "document": "Paris",
            "section_id": fact.get("source", {}).get("section_id"),
            "section": fact.get("source", {}).get("section_id"),
        }
        subject = resolve_subject(sentence.text if sentence else "", sentence.previous_text if sentence else None)
        enriched = dict(fact)
        enriched["context"] = context
        enriched["subject_source"] = subject["subject_source"]
        enriched["antecedent_quote"] = subject["antecedent"]
        contextualized.append(enriched)

    rejected_payloads = []
    for name in ["claims_rejected.json", "claims_rejected_full.json"]:
        path = BASE / name
        if path.exists():
            rejected_payloads.extend(load(path).get("rejected", []))

    recovered = []
    external = []
    rejected = []
    for entry in rejected_payloads:
        item = entry.get("item", {})
        quote = norm_space(item.get("quote", ""))
        sentence = find_sentence(document, quote)
        resolved = resolve_subject(
            sentence.text if sentence else quote,
            sentence.previous_text if sentence else None,
        )
        relation_name = slug(item.get("predicate", ""))
        relation = relations.get(relation_name)
        if not sentence or relation is None:
            rejected.append({"reason": "no_context_or_relation", "item": item})
            continue
        if resolved["subject"] != ARTICLE_SUBJECT:
            external.append(
                {
                    "reason": "external_subject",
                    "resolved": resolved,
                    "context": sentence_context(document, sentence),
                    "item": item,
                }
            )
            continue
        if not _span_in_span(item.get("predicate_span", ""), quote):
            rejected.append({"reason": "predicate_span_not_in_quote", "item": item})
            continue
        if not _span_in_span(item.get("object_span", ""), quote):
            rejected.append({"reason": "object_span_not_in_quote", "item": item})
            continue
        if not _predicate_supported(item.get("predicate_span", ""), relation):
            rejected.append({"reason": "predicate_not_allowed", "item": item})
            continue
        if not _object_supported(item.get("object"), item.get("object_span", "")):
            rejected.append({"reason": "object_not_supported", "item": item})
            continue
        claim = {
            "subject": ARTICLE_SUBJECT,
            "relation": relation_name,
            "value": item.get("object"),
            "unit": item.get("unit") or relation.get("unit"),
            "qualifiers": item.get("qualifiers") if isinstance(item.get("qualifiers"), dict) else {},
            "claim": {
                "subject_span": item.get("subject_span"),
                "predicate_span": item.get("predicate_span"),
                "object_span": item.get("object_span"),
            },
            "context": sentence_context(document, sentence),
            "subject_source": resolved["subject_source"],
            "antecedent_quote": resolved["antecedent"],
            "source": {
                "section_id": sentence.section_id,
                "section": sentence_context(document, sentence).get("section"),
                "quote": quote,
                "quote_found": True,
                "origin": "llm_claim_context",
            },
            "status": "recovered_inherited",
        }
        recovered.append(claim)

    combined = contextualized + recovered
    seen = set()
    unique = []
    for fact in combined:
        key = (
            fact.get("subject"),
            fact.get("relation"),
            json.dumps(fact.get("value"), ensure_ascii=False, sort_keys=True),
            json.dumps(fact.get("qualifiers") or {}, ensure_ascii=False, sort_keys=True),
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(fact)
    for index, fact in enumerate(unique, start=1):
        fact["id"] = f"f{index:03d}"

    (BASE / "facts_claim_context.json").write_text(
        json.dumps({"version": 1, "language": "en", "article": "Paris", "revid": 1387264909, "facts": unique}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (BASE / "claims_recovered_context.json").write_text(
        json.dumps({"recovered": recovered}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (BASE / "claims_external_context.json").write_text(
        json.dumps({"external": external}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (BASE / "claims_rejected_context.json").write_text(
        json.dumps({"rejected": rejected}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    report = {
        "sections": len(document.sections),
        "paragraphs": sum(len(section.paragraphs) for section in document.sections),
        "sentences": len(document.sentences),
        "input_claims": len(facts),
        "recovered_claims": len(recovered),
        "external_claims": len(external),
        "rejected_claims": len(rejected),
        "final_claims": len(unique),
        "subject_sources": {
            value: sum(1 for fact in unique if fact.get("subject_source") == value)
            for value in sorted({fact.get("subject_source") for fact in unique})
        },
    }
    (BASE / "context_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
