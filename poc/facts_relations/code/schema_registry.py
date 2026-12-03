from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from schema import slug

BASE = Path(__file__).resolve().parent
REGISTRY_PATH = BASE / "schema_registry.json"


def _relation_text(value: Any) -> str:
    return str(value or "").strip()


def _normalize_entry(item: dict[str, Any]) -> dict[str, Any]:
    name = slug(item.get("name") or item.get("id") or "")
    aliases = [
        str(value).strip()
        for value in (item.get("aliases") or [])
        if str(value).strip()
    ]
    predicates = [
        str(value).strip()
        for value in (item.get("predicate_aliases") or [])
        if str(value).strip()
    ]
    return {
        "name": name,
        "description": _relation_text(item.get("description")),
        "subject_type": _relation_text(item.get("subject_type")) or "entity",
        "object_type": _relation_text(item.get("object_type")) or "text",
        "predicate_aliases": predicates,
        "value_type": _relation_text(item.get("value_type")) or "text",
        "unit": _relation_text(item.get("unit")) or None,
        "aliases": aliases,
        "language": _relation_text(item.get("language")) or "en",
        "status": _relation_text(item.get("status")) or "canonical",
        "first_seen": _relation_text(item.get("first_seen")) or "core",
    }


def load_registry() -> list[dict[str, Any]]:
    if not REGISTRY_PATH.exists():
        return []
    try:
        payload = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    entries = payload.get("relations") if isinstance(payload, dict) else payload
    if not isinstance(entries, list):
        return []
    return [
        entry
        for entry in (_normalize_entry(item) for item in entries if isinstance(item, dict))
        if entry["name"]
    ]


def save_registry(relations: list[dict[str, Any]]) -> None:
    payload = {
        "version": 1,
        "relations": relations,
    }
    REGISTRY_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _alias_index(registry: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    for entry in registry:
        for value in [entry["name"], *(entry.get("aliases") or []), *(entry.get("predicate_aliases") or [])]:
            key = slug(value)
            if key:
                index.setdefault(key, entry)
    return index


def match_relation(name: str, registry: list[dict[str, Any]]) -> dict[str, Any] | None:
    return _alias_index(registry).get(slug(name))


def canonicalize_relations(
    candidates: list[dict[str, Any]],
    *,
    subject: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Map newly discovered relations onto the shared registry.

    Existing concepts keep their canonical name. A genuinely new concept is
    added as ``status=discovered`` and will be visible to the next subject.
    """
    registry = load_registry()
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    changed = False

    for candidate in candidates:
        entry = match_relation(candidate.get("name") or "", registry)
        if entry is None:
            entry = _normalize_entry(
                {
                    **candidate,
                    "status": "discovered",
                    "first_seen": subject,
                }
            )
            registry.append(entry)
            changed = True
        else:
            # Keep the canonical type/unit/description, but learn new aliases
            # and predicate surfaces from this subject.
            aliases = list(entry.get("aliases") or [])
            candidate_name = slug(candidate.get("name") or "")
            if candidate_name and candidate_name != entry["name"] and candidate_name not in aliases:
                aliases.append(candidate_name)
            for alias in candidate.get("aliases") or []:
                alias = str(alias).strip()
                if alias and alias not in aliases:
                    aliases.append(alias)
            entry["aliases"] = sorted(set(aliases), key=str.casefold)

            predicates = list(entry.get("predicate_aliases") or [])
            for alias in candidate.get("predicate_aliases") or []:
                alias = str(alias).strip()
                if alias and alias not in predicates:
                    predicates.append(alias)
            entry["predicate_aliases"] = sorted(set(predicates), key=str.casefold)
            changed = True

        # A canonical concept may have been proposed twice in the same pass.
        if entry["name"] in seen:
            continue
        seen.add(entry["name"])
        result.append(entry)

    if changed:
        save_registry(registry)
    return result, registry


def registry_prompt(relations: list[dict[str, Any]], limit: int = 30) -> str:
    """Compact catalog shown to the schema-discovery model."""
    lines = []
    for entry in relations[:limit]:
        aliases = ", ".join(entry.get("predicate_aliases") or [])
        lines.append(
            "- {name} | subject={subject} | object={object} | value={value} | "
            "unit={unit} | aliases={aliases}".format(
                name=entry["name"],
                subject=entry.get("subject_type"),
                object=entry.get("object_type"),
                value=entry.get("value_type"),
                unit=entry.get("unit") or "null",
                aliases=aliases or "none",
            )
        )
    return "\n".join(lines)
