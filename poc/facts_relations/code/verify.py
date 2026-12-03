from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from schema import LANGUAGE, alias_collisions, slug

BASE = Path(__file__).resolve().parent


def load(name: str) -> dict[str, Any]:
    return json.loads((BASE / name).read_text(encoding="utf-8"))


def main() -> int:
    relations_payload = load("relations.json")
    facts_payload = load("facts.json")
    text = (BASE / "input.txt").read_text(encoding="utf-8")
    relations = relations_payload["relations"]
    facts = facts_payload["facts"]
    relation_by_name = {item["name"]: item for item in relations}
    headings = {
        line.lstrip("#").strip()
        for line in text.splitlines()
        if line.strip().startswith("#")
    }
    allowed_sections = headings or {"Introduction"}

    warnings: list[dict[str, Any]] = []
    seen_facts: set[tuple[str, str, str]] = set()

    if relations_payload.get("language") != LANGUAGE:
        warnings.append({"type": "relations_language_mismatch", "value": relations_payload.get("language")})
    if facts_payload.get("language") != LANGUAGE:
        warnings.append({"type": "facts_language_mismatch", "value": facts_payload.get("language")})

    names: set[str] = set()
    for relation_item in relations:
        name = str(relation_item.get("name") or "")
        if not name:
            warnings.append({"type": "empty_relation_name"})
            continue
        if name in names:
            warnings.append({"type": "duplicate_relation_name", "relation": name})
        names.add(name)
        if relation_item.get("language") != LANGUAGE:
            warnings.append(
                {
                    "type": "relation_language_mismatch",
                    "relation": name,
                    "language": relation_item.get("language"),
                }
            )

    for collision in alias_collisions(relations):
        warnings.append({"type": "alias_collision", **collision})

    for fact in facts:
        fid = fact["id"]
        relation_name = fact["relation"]
        relation = relation_by_name.get(relation_name)
        if relation is None:
            warnings.append({"type": "unknown_relation", "fact": fid, "relation": relation_name})
            continue

        value = fact.get("value")
        value_type = relation.get("value_type")
        type_ok = True
        if value_type == "integer":
            type_ok = isinstance(value, int) and not isinstance(value, bool)
        elif value_type == "number":
            type_ok = isinstance(value, (int, float)) and not isinstance(value, bool)
        elif value_type == "list":
            type_ok = isinstance(value, list)
        elif value_type in {"text", "entity", "date"}:
            type_ok = isinstance(value, str)
        if not type_ok:
            warnings.append(
                {
                    "type": "value_type_mismatch",
                    "fact": fid,
                    "relation": relation_name,
                    "expected": value_type,
                    "value": value,
                }
            )

        source = fact.get("source", {})
        if not source.get("quote_found"):
            warnings.append({"type": "quote_not_found", "fact": fid})
        if str(source.get("section_id") or "") not in allowed_sections:
            warnings.append(
                {
                    "type": "invalid_section_id",
                    "fact": fid,
                    "section_id": source.get("section_id"),
                    "expected": sorted(allowed_sections),
                }
            )
        if source.get("section_corrected") and not source.get("llm_section"):
            warnings.append({"type": "section_corrected_without_original", "fact": fid})

        quote = str(source.get("quote") or "")
        if re.search(
            r"\b(about|around|approximately|estimated|some|nearly|more than|less than)\b",
            quote,
            re.IGNORECASE,
        ):
            qualifiers = fact.get("qualifiers") or {}
            if not any(key in qualifiers for key in ("approximate", "approx", "estimation")):
                warnings.append({"type": "approximation_not_qualified", "fact": fid, "quote": quote})

        key = (
            str(fact.get("subject")),
            relation_name,
            json.dumps(value, ensure_ascii=False, sort_keys=True),
        )
        if key in seen_facts:
            warnings.append({"type": "duplicate_fact", "fact": fid})
        seen_facts.add(key)

    report = {
        "language": LANGUAGE,
        "relation_count": len(relations),
        "fact_count": len(facts),
        "warning_count": len(warnings),
        "warnings": warnings,
    }
    (BASE / "verification.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
