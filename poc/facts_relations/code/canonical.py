from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any

BASE = Path(__file__).resolve().parent
CANONICAL_PATH = BASE / "canonical_relations.json"
LANGUAGE = "en"


def strip_accents(value: str) -> str:
    value = unicodedata.normalize("NFKD", value)
    return "".join(char for char in value if not unicodedata.combining(char))


def slug(value: str) -> str:
    value = strip_accents(str(value)).lower()
    return re.sub(r"[^a-z0-9]+", "_", value).strip("_") or "relation"


def _load() -> dict[str, Any]:
    return json.loads(CANONICAL_PATH.read_text(encoding="utf-8"))


def build_indexes() -> tuple[dict[str, str], dict[str, dict], dict[str, dict]]:
    payload = _load()
    alias_to_canonical: dict[str, str] = {}
    by_name: dict[str, dict] = {}
    rewrites: dict[str, dict] = {}
    for item in payload["relations"]:
        name = item["name"]
        by_name[name] = item
        for alias in [name, *item.get("aliases", [])]:
            alias_to_canonical[slug(alias)] = name
    for raw_name, rewrite in (payload.get("relation_rewrites") or {}).items():
        rewrites[slug(raw_name)] = rewrite
    return alias_to_canonical, by_name, rewrites


ALIAS_TO_CANONICAL, BY_NAME, REWRITES = build_indexes()


def canonical_name(value: str) -> str:
    key = slug(value)
    return ALIAS_TO_CANONICAL.get(key, key)


def spec_for(canonical: str) -> dict:
    return BY_NAME.get(canonical, {})


def aliases_for(canonical: str) -> list[str]:
    return [str(alias) for alias in (spec_for(canonical).get("aliases") or [])]


def description_for(canonical: str) -> str:
    return str(spec_for(canonical).get("description") or "")


def unit_for(canonical: str) -> str | None:
    value = spec_for(canonical).get("unit")
    return str(value).strip() if value else None


def rewrite_for(raw_name: str) -> dict:
    return REWRITES.get(slug(raw_name), {})


def supported_languages() -> list[str]:
    return [LANGUAGE]
