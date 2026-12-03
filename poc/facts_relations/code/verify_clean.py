from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from schema import alias_collisions

BASE = Path(__file__).resolve().parent
SECTIONS = {
    "Introduction", "History", "Geography", "Administration", "Cityscape",
    "Demographics", "Economy", "Culture", "Infrastructure", "International relations",
}


def main() -> int:
    facts = json.loads((BASE / "facts_full_clean.json").read_text(encoding="utf-8"))["facts"]
    relations = json.loads((BASE / "relations_full_clean.json").read_text(encoding="utf-8"))["relations"]
    by_name = {item["name"]: item for item in relations}
    warnings: list[dict[str, Any]] = []
    for fact in facts:
        fid = fact.get("id")
        relation = by_name.get(fact.get("relation"))
        if relation is None:
            warnings.append({"type": "unknown_relation", "fact": fid, "relation": fact.get("relation")})
            continue
        if not fact.get("source", {}).get("quote_found"):
            warnings.append({"type": "quote_not_found", "fact": fid})
        if fact.get("source", {}).get("section_id") not in SECTIONS:
            warnings.append({"type": "invalid_section_id", "fact": fid, "section_id": fact.get("source", {}).get("section_id")})
        kind = relation.get("value_type")
        value = fact.get("value")
        expected = {
            "integer": lambda value: isinstance(value, int) and not isinstance(value, bool),
            "number": lambda value: isinstance(value, (int, float)) and not isinstance(value, bool),
            "list": lambda value: isinstance(value, list),
            "text": lambda value: isinstance(value, str),
            "entity": lambda value: isinstance(value, str),
            "date": lambda value: isinstance(value, str),
            "boolean": lambda value: isinstance(value, bool),
        }.get(kind)
        if expected and not expected(value):
            warnings.append({"type": "value_type_mismatch", "fact": fid, "relation": fact.get("relation"), "expected": kind, "value": value})
    for collision in alias_collisions(relations):
        warnings.append({"type": "alias_collision", **collision})
    report = {"relation_count": len(relations), "fact_count": len(facts), "warning_count": len(warnings), "warnings": warnings}
    (BASE / "verification_clean.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
