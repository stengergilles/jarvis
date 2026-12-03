from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

BASE = Path(__file__).resolve().parent
SCHEMA = BASE / "mcp_output" / "schema_global_discovery.json"
OUT = BASE / "mcp_output" / "schema_global_discovery_normalized.json"
ARTICLE = (BASE / "wiki_en" / "full" / "article.txt").read_text(encoding="utf-8")


def slug(value: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "_", str(value).lower()).strip("_")
    return value or "relation"


def norm(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def main() -> int:
    payload = json.loads(SCHEMA.read_text(encoding="utf-8"))
    article_norm = norm(ARTICLE)
    relations = []
    issues = []
    seen = set()
    for item in payload.get("relations", []):
        if not isinstance(item, dict):
            continue
        name = slug(item.get("name") or "")
        if not name or name in seen:
            issues.append({"type": "duplicate_or_empty_name", "name": name})
            continue
        seen.add(name)
        aliases = [str(value).strip() for value in item.get("predicate_aliases") or [] if str(value).strip()]
        if not aliases:
            issues.append({"type": "missing_predicate_aliases", "relation": name})
        examples = []
        for example in item.get("examples") or []:
            if not isinstance(example, dict):
                continue
            quote = norm(example.get("quote") or "")
            found = bool(quote) and norm(quote) in article_norm
            if not found:
                issues.append({"type": "quote_not_found", "relation": name, "quote": quote[:160]})
            examples.append({"section": example.get("section"), "quote": quote, "quote_found": found})
        relations.append(
            {
                "name": name,
                "description": str(item.get("description") or "").strip(),
                "subject_type": str(item.get("subject_type") or "entity").strip(),
                "object_type": str(item.get("object_type") or "text").strip(),
                "predicate_aliases": aliases,
                "value_type": str(item.get("value_type") or "text").strip(),
                "unit": str(item.get("unit") or "").strip() or None,
                "examples": examples,
                "origin": "llm_global_discovery",
                "language": "en",
            }
        )
    normalized = {"version": 1, "language": "en", "article": "Paris", "relations": relations}
    OUT.write_text(json.dumps(normalized, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report = {"relation_count": len(relations), "issue_count": len(issues), "issues": issues}
    (BASE / "mcp_output" / "schema_global_discovery_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
