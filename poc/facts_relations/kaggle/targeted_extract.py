#!/usr/bin/env python3
"""Targeted extraction for one explicitly selected relation.

No keyword matching is used to choose sections or evidence. The section
selector and the extractor are LLM calls; the relation comes from the caller
(test contract), and every output fact is validated against an exact quote.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[3]
CODE = Path(__file__).resolve().parents[1] / "code"
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(CODE))

from claim import validate_claim  # noqa: E402
from context import build_document  # noqa: E402
from extract_compact import request_json  # noqa: E402
from factbase import DocumentBundle  # noqa: E402
from llm_extract import make_client, section_chunks  # noqa: E402
from query_factbase import answer_one  # noqa: E402
from schema_registry import load_registry  # noqa: E402


def load_artifact(document_dir: Path) -> tuple[DocumentBundle, str]:
    facts = json.loads((document_dir / "facts.json").read_text(encoding="utf-8"))["facts"]
    relations = json.loads((document_dir / "relations.json").read_text(encoding="utf-8"))["relations"]
    contracts = json.loads((document_dir / "contracts.json").read_text(encoding="utf-8"))["contracts"]
    document = json.loads((document_dir / "document.json").read_text(encoding="utf-8"))
    source = (document_dir / "source" / "article.txt").read_text(encoding="utf-8")
    bundle = DocumentBundle(
        document_id=document["document_id"],
        subject=document["subject"],
        title=document["title"],
        language=document["language"],
        revid=document.get("revid"),
        facts=facts,
        relations=relations,
        contracts=contracts,
        metadata=document,
        path=document_dir,
    )
    return bundle, source


def relation_definition(relation: str, bundle: DocumentBundle) -> dict[str, Any]:
    for item in bundle.relations:
        if item.get("name") == relation:
            return item
    for item in load_registry():
        if item.get("name") == relation:
            return item
    raise KeyError(f"relation not found in document or registry: {relation}")


def section_summaries(document, max_chars: int = 420) -> str:
    lines = []
    for section in document.sections:
        body = " ".join(paragraph.text for paragraph in section.paragraphs)
        summary = " ".join(body.split())[:max_chars]
        lines.append(f"[{section.title}]\n{summary}")
    return "\n\n".join(lines)


def select_sections(client, document, subject: str, relation: dict[str, Any]) -> list[str]:
    prompt = f"""You are selecting article sections for a single relation extraction.
Use meaning, not keyword matching.

SUBJECT = "{subject}"
RELATION = {relation.get("name")}
DEFINITION = {relation.get("description")}
OBJECT TYPE = {relation.get("object_type")}
VALUE TYPE = {relation.get("value_type")}

Choose 1 to 3 sections that could contain an explicit statement for this
relation. Do not choose a section just because it shares a word with the
relation.

SECTIONS:
{section_summaries(document)}

Respond only with JSON:
{{"sections":["exact section title", "..."]}}
"""
    raw = request_json(client, prompt, 900)
    print("selector raw:", json.dumps(raw, ensure_ascii=False)[:2000], flush=True)
    selected = raw.get("sections") if isinstance(raw, dict) else None
    if isinstance(selected, str):
        selected = [selected]
    if not isinstance(selected, list) or not selected:
        # One retry, explicitly requiring a semantic choice rather than an
        # empty list. This is still an LLM choice, not a keyword filter.
        retry = prompt + "\nSelect 1 to 3 sections. Do not return an empty list."
        raw = request_json(client, retry, 900)
        print("selector retry raw:", json.dumps(raw, ensure_ascii=False)[:2000], flush=True)
        selected = raw.get("sections") if isinstance(raw, dict) else None
        if isinstance(selected, str):
            selected = [selected]
    if not isinstance(selected, list):
        return []
    by_title = {section.title.casefold(): section.title for section in document.sections}
    result = []
    for title in selected:
        cleaned = str(title).strip().strip("[]").strip()
        canonical = by_title.get(cleaned.casefold())
        if canonical and canonical not in result:
            result.append(canonical)
    return result


def targeted_prompt(text: str, relation: dict[str, Any], subject: str, section_title: str) -> str:
    return f"""Extract facts for one relation only.
Use only the supplied text.
Respond only with JSON.

SUBJECT = "{subject}"
SECTION_ID = "{section_title}"
RELATION = {relation.get("name")}
DEFINITION = {relation.get("description")}
OBJECT TYPE = {relation.get("object_type")}
VALUE TYPE = {relation.get("value_type")}
UNIT = {relation.get("unit")}

Schema:
{{"facts":[{{
  "subject":"{subject}",
  "subject_span":"exact words in quote",
  "predicate":"{relation.get("name")}",
  "predicate_span":"exact words in quote",
  "value":"normalized value",
  "object_span":"exact words in quote",
  "unit":"canonical unit or null",
  "precision":null,
  "qualifiers":{{}},
  "quote":"exact quote",
  "section":"{section_title}"
}}]}}

Rules:
- only the relation above;
- quote must be an exact substring of the supplied text;
- quote must contain the subject surface form and the object_span, preferably the complete sentence;
- subject_span must be exactly the subject surface form and must occur in quote;
- predicate_span and object_span must be exact substrings of quote;
- value must be normalized, and unit/precision/qualifiers must be consistent;
- do not infer values from outside knowledge;
- if no explicit fact exists, return {{"facts":[]}}.

TEXT:
{text}
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--document-dir", required=True)
    parser.add_argument("--relation", required=True)
    parser.add_argument("--subject", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    document_dir = Path(args.document_dir)
    bundle, source = load_artifact(document_dir)
    document = build_document(source, title=bundle.title, revid=bundle.revid)
    relation = relation_definition(args.relation, bundle)
    client = make_client()

    selected = select_sections(client, document, args.subject, relation)
    print("selected sections:", selected, flush=True)
    if not selected:
        print("no section selected", flush=True)
        return 2

    new_facts: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for section in document.sections:
        if section.title not in selected:
            continue
        for chunk in section_chunks(section):
            raw = request_json(client, targeted_prompt(chunk, relation, args.subject, section.title), 1600)
            items = raw.get("facts") if isinstance(raw, dict) else None
            for item in items or []:
                if not isinstance(item, dict):
                    continue
                claim, errors = validate_claim(
                    item,
                    chunk,
                    [relation],
                    subject=args.subject,
                    section_id=section.title,
                )
                if claim is None:
                    rejected.append({"section": section.title, "errors": errors, "item": item})
                    continue
                claim["source"]["origin"] = "llm_targeted"
                new_facts.append(claim)

    # Merge by relation/value/scope for display; keep the original base.
    merged = []
    seen = set()
    for fact in [*bundle.facts, *new_facts]:
        key = (
            fact.get("relation"),
            json.dumps(fact.get("value"), ensure_ascii=False, sort_keys=True),
            json.dumps(fact.get("qualifiers") or {}, ensure_ascii=False, sort_keys=True),
        )
        if key in seen:
            continue
        seen.add(key)
        merged.append(fact)

    bundle.facts = merged
    contract = next((item for item in bundle.contracts if item.get("relation") == args.relation), {})
    answer = answer_one(
        f"What is the {args.relation.replace('_', ' ')} of {args.subject}?",
        bundle,
        args.relation,
        contract,
    )
    payload = {
        "subject": args.subject,
        "relation": args.relation,
        "selected_sections": selected,
        "new_facts": new_facts,
        "rejected": rejected,
        "answer": answer,
        "total_facts": len(merged),
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "new_facts": len(new_facts),
        "rejected": len(rejected),
        "answer": answer,
        "out": str(out),
    }, ensure_ascii=False, indent=2))
    return 0 if new_facts else 2


if __name__ == "__main__":
    raise SystemExit(main())
