from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fact_merge import merge_facts

BASE = Path(__file__).resolve().parent
OUT = BASE / "mcp_output"
AUDIT = BASE / "audit"

FACTS_V8 = BASE / "facts_claim_context_v8.json"
RELATIONS_V8 = BASE / "relations_claim_context_v8.json"
CONTRACTS_V8 = BASE / "answer_contracts_v8.json"
ACCEPTED = OUT / "in_popular_culture-1.accepted.json"


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def value_key(fact: dict[str, Any]) -> tuple[str, str, str, str]:
    return (
        str(fact.get("subject") or ""),
        str(fact.get("relation") or ""),
        json.dumps(fact.get("value"), ensure_ascii=False, sort_keys=True),
        json.dumps(fact.get("qualifiers") or {}, ensure_ascii=False, sort_keys=True),
    )


def main() -> int:
    facts_payload = load(FACTS_V8)
    relations_payload = load(RELATIONS_V8)
    contracts_payload = load(CONTRACTS_V8)
    facts = list(facts_payload["facts"])
    relations = list(relations_payload["relations"])
    relation_by_name = {item["name"]: item for item in relations}
    existing_keys = {value_key(fact) for fact in facts}

    accepted = load(ACCEPTED)
    retained: list[dict[str, Any]] = []
    quarantine: list[dict[str, Any]] = []
    for item in accepted.get("claims") or []:
        relation = relation_by_name.get(str(item.get("relation") or ""))
        if relation is None:
            quarantine.append({"relation": item.get("relation"), "reason": "unknown_relation"})
            continue
        if item.get("subject") != "Paris":
            quarantine.append({"relation": item.get("relation"), "reason": "wrong_subject"})
            continue
        if relation.get("value_type") == "entity" and not isinstance(item.get("value"), str):
            quarantine.append({"relation": item.get("relation"), "reason": "invalid_value_type"})
            continue
        key = value_key(item)
        if key in existing_keys:
            quarantine.append(
                {
                    "relation": item.get("relation"),
                    "value": item.get("value"),
                    "qualifiers": item.get("qualifiers") or {},
                    "reason": "exact_duplicate",
                }
            )
            continue
        claim = dict(item)
        source = dict(claim.get("source") or {})
        source["task_id"] = accepted.get("task_id") or "in_popular_culture-1"
        claim["source"] = source
        retained.append(claim)
        existing_keys.add(key)

    merged, report = merge_facts(facts + retained)
    used_ids = {
        int(str(fact.get("id", ""))[1:])
        for fact in merged
        if str(fact.get("id", "")).startswith("f") and str(fact.get("id", ""))[1:].isdigit()
    }
    next_id = max(used_ids) + 1 if used_ids else 1
    for fact in merged:
        if not fact.get("id"):
            fact["id"] = f"f{next_id:03d}"
            next_id += 1
    report = merge_facts(merged)[1]

    facts_out = {
        "version": 9,
        "language": "en",
        "article": facts_payload.get("article", "Paris"),
        "revid": facts_payload.get("revid", 1387264909),
        "facts": merged,
    }
    (BASE / "facts_claim_context_v9.json").write_text(
        json.dumps(facts_out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    relations_out = {
        "version": 9,
        "language": "en",
        "article": relations_payload.get("article", "Paris"),
        "revid": relations_payload.get("revid", 1387264909),
        "relations": relations,
    }
    (BASE / "relations_claim_context_v9.json").write_text(
        json.dumps(relations_out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    contracts = list(contracts_payload.get("contracts") or [])
    by_contract = {item["relation"]: item for item in contracts}
    if "media_setting" not in by_contract:
        contracts.append(
            {
                "relation": "media_setting",
                "question_types": ["what", "which", "yes_no"],
                "default_scope": None,
                "temporal_policy": "all",
                "ambiguity_policy": "list_with_qualifiers",
                "conflict_policy": "show_all_sources",
                "max_items": 2,
                "multi_valued": True,
            }
        )
    contracts_out = {"version": 9, "language": "en", "contracts": contracts}
    (BASE / "answer_contracts_v9.json").write_text(
        json.dumps(contracts_out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    audit = {
        "version": 9,
        "accepted_input": len(accepted.get("claims") or []),
        "merged_new": len(retained),
        "quarantined": len(quarantine),
        "facts_before": len(facts),
        "facts_after": len(merged),
        "quarantine": quarantine,
        "merge_report": report,
    }
    (AUDIT / "new_claims_audit_v9.json").write_text(
        json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (AUDIT / "fusion_report_v9.json").write_text(
        json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({k: audit[k] for k in ["accepted_input", "merged_new", "quarantined", "facts_before", "facts_after"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
