from __future__ import annotations

import json
from collections import defaultdict
from typing import Any


def _value_key(fact: dict[str, Any]) -> tuple[str, str, str, str]:
    return (
        str(fact.get("subject") or ""),
        str(fact.get("relation") or ""),
        json.dumps(fact.get("value"), ensure_ascii=False, sort_keys=True),
        json.dumps(fact.get("qualifiers") or {}, ensure_ascii=False, sort_keys=True),
    )


def _conflict_key(fact: dict[str, Any]) -> tuple[str, str, str]:
    qualifiers = dict(fact.get("qualifiers") or {})
    qualifiers.pop("approximate", None)
    return (
        str(fact.get("subject") or ""),
        str(fact.get("relation") or ""),
        json.dumps(qualifiers, ensure_ascii=False, sort_keys=True),
    )


def merge_facts(facts: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()
    duplicates = 0
    conflicts: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)

    for fact in facts:
        key = _value_key(fact)
        if key in seen:
            duplicates += 1
            continue
        seen.add(key)
        merged.append(fact)
        conflicts[_conflict_key(fact)].append(fact)

    conflict_groups = []
    for key, group in conflicts.items():
        values = {json.dumps(item.get("value"), ensure_ascii=False, sort_keys=True) for item in group}
        if len(values) > 1:
            conflict_groups.append(
                {
                    "subject": key[0],
                    "relation": key[1],
                    "qualifiers": json.loads(key[2]),
                    "values": [item.get("value") for item in group],
                    "fact_ids": [item.get("id") for item in group],
                }
            )

    return merged, {
        "input_count": len(facts),
        "output_count": len(merged),
        "duplicates_removed": duplicates,
        "conflict_groups": conflict_groups,
    }
