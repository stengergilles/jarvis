from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from fact_merge import merge_facts

BASE = Path(__file__).resolve().parent
OUT = BASE / "mcp_output"
AUDIT = BASE / "audit"

FACTS_V9 = BASE / "facts_claim_context_v9.json"
RELATIONS_V9 = BASE / "relations_claim_context_v9.json"
CONTRACTS_V9 = BASE / "answer_contracts_v9.json"


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def find_claim(path: Path, relation: str, value: Any | None = None) -> dict[str, Any] | None:
    payload = load(path)
    for claim in payload.get("claims") or []:
        if claim.get("relation") != relation:
            continue
        if value is not None and claim.get("value") != value:
            continue
        return claim
    return None


def main() -> int:
    facts_payload = load(FACTS_V9)
    relations_payload = load(RELATIONS_V9)
    contracts_payload = load(CONTRACTS_V9)
    facts = list(facts_payload["facts"])
    relations = list(relations_payload["relations"])
    contracts = list(contracts_payload["contracts"])

    normalized: list[dict[str, Any]] = []
    additions: list[dict[str, Any]] = []

    for relation, source_file, old_value in [
        ("commercial_airport_count", OUT / "infrastructure-1.accepted.json", "three"),
        ("major_railway_station_count", OUT / "infrastructure-1.accepted.json", "six"),
    ]:
        claim = find_claim(source_file, relation, old_value)
        if claim is None:
            raise SystemExit(f"claim not found: {relation} = {old_value}")
        count = (claim.get("qualifiers") or {}).get("count")
        if not isinstance(count, int) or isinstance(count, bool):
            raise SystemExit(f"numeric qualifier missing for {relation}")
        fixed = dict(claim)
        fixed["value"] = count
        fixed["normalization"] = {
            "from": old_value,
            "to": count,
            "method": "qualifiers.count",
        }
        source = dict(fixed.get("source") or {})
        source["task_id"] = load(source_file).get("task_id")
        fixed["source"] = source
        additions.append(fixed)
        normalized.append(
            {
                "relation": relation,
                "from": old_value,
                "to": count,
                "method": "qualifiers.count",
                "source_file": source_file.name,
            }
        )

    duplicate = find_claim(OUT / "administration-2.accepted.json", "capital_of", "France")
    if duplicate is None:
        raise SystemExit("duplicate claim not found")
    ignored_duplicate = {
        "relation": "capital_of",
        "value": "France",
        "qualifiers": duplicate.get("qualifiers") or {},
        "reason": "exact_duplicate_of_active_fact",
        "source_file": "administration-2.accepted.json",
    }

    two = find_claim(OUT / "infrastructure-3.accepted.json", "municipal_park_count", "Two")
    if two is None:
        raise SystemExit("quarantined Two claim not found")
    quarantine = {
        "relation": "municipal_park_count",
        "value": "Two",
        "qualifiers": two.get("qualifiers") or {},
        "reason": "relation_semantics_not_total_count",
        "source_file": "infrastructure-3.accepted.json",
    }

    merged, report = merge_facts(facts + additions)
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
        "version": 10,
        "language": "en",
        "article": facts_payload.get("article", "Paris"),
        "revid": facts_payload.get("revid", 1387264909),
        "facts": merged,
    }
    (BASE / "facts_claim_context_v10.json").write_text(
        json.dumps(facts_out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (BASE / "relations_claim_context_v10.json").write_text(
        json.dumps(
            {
                "version": 10,
                "language": "en",
                "article": relations_payload.get("article", "Paris"),
                "revid": relations_payload.get("revid", 1387264909),
                "relations": relations,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    by_contract = {item["relation"]: item for item in contracts}
    for relation in ["commercial_airport_count", "major_railway_station_count"]:
        if relation not in by_contract:
            contracts.append(
                {
                    "relation": relation,
                    "question_types": ["how_many"],
                    "default_scope": None,
                    "temporal_policy": "all",
                    "ambiguity_policy": "scalar",
                    "conflict_policy": "show_all_sources",
                    "max_items": 2,
                    "multi_valued": False,
                }
            )
    (BASE / "answer_contracts_v10.json").write_text(
        json.dumps({"version": 10, "language": "en", "contracts": contracts}, ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf-8",
    )

    used_relations = len({fact["relation"] for fact in merged})
    audit = {
        "version": 10,
        "facts_before": len(facts),
        "normalized": normalized,
        "ignored_duplicates": [ignored_duplicate],
        "quarantine": [quarantine],
        "quarantined_count": len([quarantine]),
        "facts_after": len(merged),
        "used_relations": used_relations,
        "contracts": len(contracts),
        "section_counts": dict(
            Counter(
                (fact.get("context") or {}).get("section")
                or (fact.get("source") or {}).get("section")
                for fact in merged
            )
        ),
        "merge_report": report,
    }
    (AUDIT / "new_claims_audit_v10.json").write_text(
        json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (AUDIT / "quarantined_claims_v10.json").write_text(
        json.dumps({"ignored_duplicates": [ignored_duplicate], "quarantine": [quarantine]}, ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "facts_before": len(facts),
                "normalized": len(normalized),
                "quarantined": 1,
                "facts_after": len(merged),
                "used_relations": used_relations,
                "contracts": len(contracts),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
