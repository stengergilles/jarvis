from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from dictionary import same_synset, shared_hypernyms
from name_norm import normalize_name
from schema import slug

BASE = Path(__file__).resolve().parent
DEFAULT_PATH = BASE / "schema_store.json"
NUMBER_TYPES = {"integer", "number"}


def relation_aliases(relation: dict[str, Any]) -> set[str]:
    return {slug(value) for value in [relation.get("name"), *(relation.get("aliases") or [])] if value}


def type_compatible(left: dict[str, Any], right: dict[str, Any]) -> bool:
    left_type = str(left.get("value_type") or "").lower()
    right_type = str(right.get("value_type") or "").lower()
    if left_type == right_type:
        return True
    return left_type in NUMBER_TYPES and right_type in NUMBER_TYPES


def unit_compatible(left: dict[str, Any], right: dict[str, Any]) -> bool:
    left_unit = str(left.get("unit") or "").strip().lower()
    right_unit = str(right.get("unit") or "").strip().lower()
    if not left_unit or not right_unit:
        return True
    return left_unit == right_unit


def role_compatible(left: dict[str, Any], right: dict[str, Any]) -> bool:
    left_role = left.get("role")
    right_role = right.get("role")
    if left_role and right_role:
        return left_role == right_role
    return True


def evidence(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    left_concept = str(left.get("concept") or "")
    right_concept = str(right.get("concept") or "")
    same_concept = bool(left_concept) and left_concept == right_concept
    alias_overlap = bool(relation_aliases(left) & relation_aliases(right))
    synset_match = bool(left_concept and right_concept and same_synset(left_concept, right_concept))
    hypernyms = shared_hypernyms(left_concept, right_concept) if left_concept and right_concept else []
    return {
        "same_concept": same_concept,
        "alias_overlap": alias_overlap,
        "same_synset": synset_match,
        "shared_hypernyms": hypernyms[:10],
    }


def decision(left: dict[str, Any], right: dict[str, Any]) -> str:
    ev = evidence(left, right)
    strong = ev["same_concept"] or ev["alias_overlap"] or ev["same_synset"]
    compatible = (
        type_compatible(left, right)
        and unit_compatible(left, right)
        and role_compatible(left, right)
    )
    if strong and compatible:
        return "merge_alias"
    if strong and not role_compatible(left, right):
        return "review_scope"
    if strong and not compatible:
        return "review_type"
    if ev["shared_hypernyms"]:
        return "review_hypernym"
    return "new"


class SchemaStore:
    def __init__(self, path: Path = DEFAULT_PATH) -> None:
        self.path = path
        self.payload = self._load()

    def _load(self) -> dict[str, Any]:
        if self.path.exists():
            return json.loads(self.path.read_text(encoding="utf-8"))
        return {"version": 1, "relations": [], "merge_log": []}

    def save(self) -> None:
        self.path.write_text(
            json.dumps(self.payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    @property
    def relations(self) -> list[dict[str, Any]]:
        return self.payload.setdefault("relations", [])

    def find_candidates(self, relation: dict[str, Any]) -> list[dict[str, Any]]:
        candidates = []
        for existing in self.relations:
            ev = evidence(existing, relation)
            if any(
                [
                    ev["same_concept"],
                    ev["alias_overlap"],
                    ev["same_synset"],
                    ev["shared_hypernyms"],
                ]
            ):
                candidates.append((existing, ev))
        return candidates

    def reconcile(self, relation: dict[str, Any]) -> tuple[dict[str, Any], str]:
        relation = dict(relation)
        normalized = normalize_name(relation["name"], relation.get("value_type"))
        relation.setdefault("concept", normalized["concept"])
        relation.setdefault("role", normalized["role"])
        relation.setdefault("role_type", normalized["role_type"])

        candidates = self.find_candidates(relation)
        for existing, ev in candidates:
            action = decision(existing, relation)
            if action == "merge_alias":
                aliases = set(existing.get("aliases") or [])
                aliases.update(relation.get("aliases") or [])
                aliases.add(relation["name"])
                existing["aliases"] = sorted(aliases, key=lambda value: value.casefold())
                merged_from = existing.setdefault("merged_from", [])
                if relation["name"] not in merged_from:
                    merged_from.append(relation["name"])
                if not existing.get("concept") and relation.get("concept"):
                    existing["concept"] = relation["concept"]
                self.payload.setdefault("merge_log", []).append(
                    {
                        "from": relation["name"],
                        "into": existing["name"],
                        "action": action,
                        "evidence": ev,
                        "date": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                    }
                )
                return existing, action
            if action in {"review_scope", "review_type", "review_hypernym"}:
                self.payload.setdefault("review_candidates", []).append(
                    {
                        "from": relation["name"],
                        "into": existing["name"],
                        "action": action,
                        "evidence": ev,
                    }
                )

        for index, existing in enumerate(self.relations, start=1):
            existing.setdefault("id", f"r{index:03d}")
        relation.setdefault("id", f"r{len(self.relations) + 1:03d}")
        self.relations.append(relation)
        return relation, "new"

    def reconcile_all(self, relations: list[dict[str, Any]]) -> list[dict[str, Any]]:
        active = []
        for relation in relations:
            reconciled, _ = self.reconcile(relation)
            if reconciled not in active:
                active.append(reconciled)
        for index, relation in enumerate(self.relations, start=1):
            relation["id"] = f"r{index:03d}"
        return self.relations
