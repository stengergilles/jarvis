from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from context import build_document
from factbase import BASE
from llm_extract import CallBudget, extract_document

SOURCES = [
    ("paris", "factbase/documents/paris/source/article.txt", 1387264909),
    ("lyon", "factbase/documents/lyon/source/article.txt", 1386842076),
]
OUT = BASE / "audit" / "reingest_generic"
OUT.mkdir(parents=True, exist_ok=True)
BUDGET = CallBudget(limit=44)


def main() -> int:
    report = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "budget_limit": BUDGET.limit,
        "documents": [],
        "budget_used": 0,
        "budget_calls": [],
    }
    for document_id, source_path, revid in SOURCES:
        text = (BASE / source_path).read_text(encoding="utf-8")
        document = build_document(text, title=document_id.capitalize(), revid=revid)
        entry = {"document_id": document_id}
        try:
            facts, relations, contracts = extract_document(
                document,
                {"title": document_id.capitalize(), "document_id": document_id},
                max_sections=12,
                budget=BUDGET,
            )
            (OUT / f"{document_id}.json").write_text(
                json.dumps(
                    {
                        "document_id": document_id,
                        "facts": facts,
                        "relations": relations,
                        "contracts": contracts,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            entry.update(
                {
                    "status": "ok",
                    "facts": len(facts),
                    "relations": len(relations),
                    "contracts": len(contracts),
                }
            )
        except Exception as exc:
            entry.update({"status": "error", "error": f"{type(exc).__name__}: {str(exc)[:500]}"})
        entry["budget_used_after"] = BUDGET.used
        report["documents"].append(entry)
        print(json.dumps(entry, ensure_ascii=False, indent=2))
    report["budget_used"] = BUDGET.used
    report["budget_calls"] = BUDGET.calls
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"budget_used": BUDGET.used, "limit": BUDGET.limit}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
