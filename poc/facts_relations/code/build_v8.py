from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from fact_merge import merge_facts

BASE = Path(__file__).resolve().parent
OUT = BASE / "mcp_output"
AUDIT = BASE / "audit"
AUDIT.mkdir(exist_ok=True)

ACTIVE_FACTS = BASE / "facts_claim_context_v4.json"
RELATIONS_V7 = BASE / "relations_claim_context_v7.json"

NEW_ACCEPTED_GLOBS = [
    "administration-*.accepted.json",
    "infrastructure-*.accepted.json",
]

NUMERIC_WORDS = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def value_key(fact: dict[str, Any]) -> tuple[str, str, str, str]:
    return (
        str(fact.get("subject") or ""),
        str(fact.get("relation") or ""),
        json.dumps(fact.get("value"), ensure_ascii=False, sort_keys=True),
        json.dumps(fact.get("qualifiers") or {}, ensure_ascii=False, sort_keys=True),
    )


def value_type_ok(relation: dict[str, Any], value: Any) -> bool:
    value_type = str(relation.get("value_type") or "text")
    if value_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if value_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if value_type == "list":
        return isinstance(value, list)
    if value_type in {"entity", "text", "string", "qualitative_assessment"}:
        return isinstance(value, str)
    return True


def load_new_claims() -> list[dict[str, Any]]:
    claims: list[dict[str, Any]] = []
    paths: list[Path] = []
    for pattern in NEW_ACCEPTED_GLOBS:
        paths.extend(sorted(OUT.glob(pattern)))
    for path in paths:
        payload = load_json(path)
        for item in payload.get("claims") or []:
            if not isinstance(item, dict):
                continue
            claim = dict(item)
            claim["_audit_file"] = path.name
            claim["_audit_task_id"] = payload.get("task_id") or path.stem.replace(".accepted", "")
            claims.append(claim)
    return claims


def audit_and_merge() -> dict[str, Any]:
    active_payload = load_json(ACTIVE_FACTS)
    active_facts = list(active_payload.get("facts") or [])
    relations_payload = load_json(RELATIONS_V7)
    relations = list(relations_payload.get("relations") or [])
    relation_by_name = {item["name"]: item for item in relations}

    new_claims = load_new_claims()
    existing_keys = {value_key(fact) for fact in active_facts}
    retained: list[dict[str, Any]] = []
    duplicate: list[dict[str, Any]] = []
    invalid: list[dict[str, Any]] = []
    unknown_relation: list[dict[str, Any]] = []

    for claim in new_claims:
        relation = relation_by_name.get(str(claim.get("relation") or ""))
        if relation is None:
            unknown_relation.append(
                {
                    "file": claim["_audit_file"],
                    "task_id": claim["_audit_task_id"],
                    "relation": claim.get("relation"),
                    "value": claim.get("value"),
                    "reason": "unknown_relation",
                }
            )
            continue
        if str(claim.get("subject") or "") != "Paris":
            invalid.append(
                {
                    "file": claim["_audit_file"],
                    "task_id": claim["_audit_task_id"],
                    "relation": claim.get("relation"),
                    "value": claim.get("value"),
                    "reason": "wrong_subject",
                }
            )
            continue
        key = value_key(claim)
        if key in existing_keys:
            duplicate.append(
                {
                    "file": claim["_audit_file"],
                    "task_id": claim["_audit_task_id"],
                    "relation": claim.get("relation"),
                    "value": claim.get("value"),
                    "qualifiers": claim.get("qualifiers") or {},
                    "reason": "exact_duplicate_of_active_fact",
                }
            )
            continue
        if not value_type_ok(relation, claim.get("value")):
            invalid.append(
                {
                    "file": claim["_audit_file"],
                    "task_id": claim["_audit_task_id"],
                    "relation": claim.get("relation"),
                    "value": claim.get("value"),
                    "value_type": relation.get("value_type"),
                    "reason": "invalid_value_type",
                    "qualifiers": claim.get("qualifiers") or {},
                }
            )
            continue
        task_id = claim.pop("_audit_task_id", None)
        claim.pop("_audit_file", None)
        source = claim.setdefault("source", {})
        source["task_id"] = task_id
        retained.append(claim)
        existing_keys.add(key)

    merged, merge_report = merge_facts(active_facts + retained)

    next_id = 1
    used_ids = {
        int(str(fact.get("id", ""))[1:])
        for fact in merged
        if str(fact.get("id", "")).startswith("f") and str(fact.get("id", ""))[1:].isdigit()
    }
    if used_ids:
        next_id = max(used_ids) + 1
    for fact in merged:
        if not fact.get("id"):
            fact["id"] = f"f{next_id:03d}"
            next_id += 1

    # Recompute the report after assigning IDs so conflict groups reference
    # stable fact IDs.
    merge_report = merge_facts(merged)[1]

    facts_payload = {
        "version": 8,
        "language": "en",
        "article": active_payload.get("article", "Paris"),
        "revid": active_payload.get("revid", 1387264909),
        "facts": merged,
    }
    (BASE / "facts_claim_context_v8.json").write_text(
        json.dumps(facts_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    relations_v8 = {
        "version": 8,
        "language": "en",
        "article": relations_payload.get("article", "Paris"),
        "revid": relations_payload.get("revid", 1387264909),
        "relations": relations,
    }
    (BASE / "relations_claim_context_v8.json").write_text(
        json.dumps(relations_v8, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    audit = {
        "version": 8,
        "input_new_claims": len(new_claims),
        "active_facts_before": len(active_facts),
        "merged_new_claims": len(retained),
        "facts_after": len(merged),
        "duplicates": duplicate,
        "invalid": invalid,
        "unknown_relation": unknown_relation,
        "merge_report": merge_report,
        "quarantined_count": len(duplicate) + len(invalid) + len(unknown_relation),
    }
    (AUDIT / "new_claims_audit_v8.json").write_text(
        json.dumps(audit, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (AUDIT / "quarantined_claims_v8.json").write_text(
        json.dumps(
            {
                "duplicates": duplicate,
                "invalid": invalid,
                "unknown_relation": unknown_relation,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (AUDIT / "merge_report_v8.json").write_text(
        json.dumps(merge_report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return audit


def infer_contracts() -> dict[str, Any]:
    facts = load_json(BASE / "facts_claim_context_v8.json")["facts"]
    relations = load_json(BASE / "relations_claim_context_v8.json")["relations"]
    existing = {
        item["relation"]: item
        for item in load_json(BASE / "answer_contracts.json").get("contracts", [])
    }
    by_relation: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for fact in facts:
        by_relation[fact["relation"]].append(fact)

    def norm_scope(value: str) -> str:
        words = [
            token
            for token in __import__("re").findall(r"[a-z0-9]+", str(value).lower())
            if token not in {"paris", "of", "the", "de", "d", "la", "le", "les", "city"}
        ]
        return "_".join(words) or ("city" if "city" in str(value).lower() else "default")

    def date_present(group: list[dict[str, Any]]) -> bool:
        date_keys = {"date", "year", "as_of", "period", "elected"}
        return any(
            any(key in (fact.get("qualifiers") or {}) for key in date_keys)
            for fact in group
        )

    def multi_valued(group: list[dict[str, Any]]) -> bool:
        buckets: dict[str, set[str]] = defaultdict(set)
        for fact in group:
            qualifiers = dict(fact.get("qualifiers") or {})
            buckets[json.dumps(qualifiers, ensure_ascii=False, sort_keys=True)].add(
                json.dumps(fact.get("value"), ensure_ascii=False, sort_keys=True)
            )
        return any(len(values) > 1 for values in buckets.values())

    defined_contracts: list[dict[str, Any]] = []
    used_names = set(by_relation)
    for relation in relations:
        name = relation["name"]
        if name not in used_names:
            continue
        group = by_relation[name]
        values = {json.dumps(fact.get("value"), ensure_ascii=False, sort_keys=True) for fact in group}
        scopes = {
            norm_scope(str((fact.get("qualifiers") or {}).get("scope") or ""))
            for fact in group
        }
        multi = multi_valued(group)
        value_type = str(relation.get("value_type") or "text")
        if name in {"current_mayor", "security_responsibility"}:
            question_types = ["who", "what", "which", "yes_no"]
        elif value_type in {"integer", "number"}:
            question_types = ["how_many"]
        else:
            question_types = ["what", "which", "yes_no"]
        old = existing.get(name)
        if old:
            contract = {
                "relation": name,
                "question_types": list(old.get("question_types") or question_types),
                "default_scope": old.get("default_scope"),
                "temporal_policy": old.get("temporal_policy") or ("latest_per_scope" if date_present(group) else "all"),
                "ambiguity_policy": old.get("ambiguity_policy") or ("list_with_qualifiers" if multi or len(values) > 1 or len(scopes) > 1 else "scalar"),
                "conflict_policy": old.get("conflict_policy") or "show_all_sources",
                "max_items": old.get("max_items") or 4,
                "multi_valued": multi,
            }
            if multi:
                contract["max_items"] = max(int(contract["max_items"]), min(12, len(group)))
        else:
            ambiguity = "list_with_qualifiers" if multi or len(values) > 1 or len(scopes) > 1 else "scalar"
            contract = {
                "relation": name,
                "question_types": question_types,
                "default_scope": None,
                "temporal_policy": "latest_per_scope" if date_present(group) else "all",
                "ambiguity_policy": ambiguity,
                "conflict_policy": "show_all_sources",
                "max_items": min(10, max(2, len(values))) if ambiguity == "list_with_qualifiers" else 2,
                "multi_valued": multi,
            }
        defined_contracts.append(contract)

    payload = {"version": 8, "language": "en", "contracts": defined_contracts}
    (BASE / "answer_contracts_v8.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return payload


def main() -> int:
    audit = audit_and_merge()
    contracts = infer_contracts()
    print(
        json.dumps(
            {
                "input_new_claims": audit["input_new_claims"],
                "merged_new_claims": audit["merged_new_claims"],
                "facts_after": audit["facts_after"],
                "quarantined": audit["quarantined_count"],
                "contracts": len(contracts["contracts"]),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
