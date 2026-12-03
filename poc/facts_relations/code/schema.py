from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from typing import Any

LANGUAGE = "en"


def strip_accents(value: str) -> str:
    value = unicodedata.normalize("NFKD", value)
    return "".join(char for char in value if not unicodedata.combining(char))


def slug(value: str) -> str:
    value = strip_accents(str(value)).lower()
    return re.sub(r"[^a-z0-9]+", "_", value).strip("_") or "relation"


def normalize_relations(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    result: list[dict[str, Any]] = []
    by_name: dict[str, dict[str, Any]] = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = slug(item.get("name") or "")
        if not name:
            continue
        aliases = {
            str(alias).strip()
            for alias in (item.get("aliases") or [])
            if str(alias).strip()
        }
        if name in by_name:
            by_name[name]["aliases"] = sorted(
                set(by_name[name]["aliases"]) | aliases,
                key=lambda value: value.casefold(),
            )
            continue
        entry = {
            "name": name,
            "description": str(item.get("description") or "").strip(),
            "value_type": str(item.get("value_type") or "text").strip(),
            "unit": str(item.get("unit") or "").strip() or None,
            "aliases": sorted(aliases, key=lambda value: value.casefold()),
            "origin": "llm",
            "language": LANGUAGE,
        }
        by_name[name] = entry
        result.append(entry)
    return result


def build_alias_index(relations: list[dict[str, Any]]) -> dict[str, str]:
    index: dict[str, str] = {}
    for relation in relations:
        name = relation["name"]
        for value in [name, *(relation.get("aliases") or [])]:
            key = slug(value)
            index.setdefault(key, name)
    return index


def relation_for(raw_name: str, relations: list[dict[str, Any]]) -> str:
    key = slug(raw_name)
    return build_alias_index(relations).get(key, key)


def alias_collisions(relations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    owners: dict[str, set[str]] = defaultdict(set)
    for relation in relations:
        name = relation["name"]
        for value in [name, *(relation.get("aliases") or [])]:
            owners[slug(value)].add(name)
    collisions = []
    for key, names in sorted(owners.items()):
        if len(names) > 1:
            collisions.append({"alias": key, "relations": sorted(names)})
    return collisions
