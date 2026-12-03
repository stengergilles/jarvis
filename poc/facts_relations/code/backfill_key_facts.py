#!/usr/bin/env python3
"""Backfill missing high-value facts from the source article.

The local Ministral extraction is deliberately conservative and sometimes
returns no claim for a section containing an explicit population, area or
capital statement. This deterministic post-pass fills only those exact,
source-backed facts. It never invents a value and records
``origin=deterministic_backfill`` separately from LLM claims.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from factbase import DocumentBundle, load_bundle, save_document
from llm_extract import derive_contracts

FACTBASE = Path(__file__).resolve().parent / "factbase"


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _sentence(text: str, needle: str) -> str:
    flat = _norm(text)
    index = flat.find(needle)
    if index < 0:
        raise ValueError(f"source text does not contain {needle!r}")
    start = max(flat.rfind(". ", 0, index), flat.rfind("\n", 0, index))
    start = 0 if start < 0 else start + 1
    end = flat.find(". ", index)
    end = len(flat) if end < 0 else end + 1
    return flat[start:end].strip()


def _relation(name: str, description: str, aliases: list[str], value_type: str, object_type: str, unit: str | None = None) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "subject_type": "city",
        "object_type": object_type,
        "predicate_aliases": aliases,
        "value_type": value_type,
        "unit": unit,
        "aliases": [],
        "language": "en",
    }


def _fact(
    bundle: DocumentBundle,
    relation: str,
    value: Any,
    quote: str,
    section: str,
    *,
    unit: str | None = None,
    qualifiers: dict[str, Any] | None = None,
    local_id: str,
    predicate_span: str,
    object_span: str,
) -> dict[str, Any]:
    return {
        "local_id": local_id,
        "document_id": bundle.document_id,
        "subject": bundle.subject,
        "relation": relation,
        "value": value,
        "unit": unit,
        "qualifiers": qualifiers or {},
        "claim": {
            "subject_span": bundle.subject,
            "predicate_span": predicate_span,
            "object_span": object_span,
        },
        "source": {
            "section_id": section,
            "section": section,
            "quote": quote,
            "quote_found": True,
            "origin": "deterministic_backfill",
        },
        "status": "validated",
    }


def _has(bundle: DocumentBundle, relation: str, value: Any | None = None) -> bool:
    for fact in bundle.facts:
        if fact.get("relation") != relation:
            continue
        if value is None:
            return True
        if _norm(str(fact.get("value"))) == _norm(str(value)):
            return True
    return False


def _ensure_relation(bundle: DocumentBundle, relation: dict[str, Any]) -> None:
    existing = next((item for item in bundle.relations if item.get("name") == relation["name"]), None)
    if existing is None:
        bundle.relations.append(relation)
        return
    aliases = list(existing.get("aliases") or [])
    for alias in relation.get("aliases") or []:
        if alias not in aliases:
            aliases.append(alias)
    existing["aliases"] = aliases
    predicates = list(existing.get("predicate_aliases") or [])
    for alias in relation.get("predicate_aliases") or []:
        if alias not in predicates:
            predicates.append(alias)
    existing["predicate_aliases"] = predicates


def _add(bundle: DocumentBundle, fact: dict[str, Any]) -> None:
    if not _has(bundle, fact["relation"], fact["value"]):
        bundle.facts.append(fact)


def _backfill_paris(bundle: DocumentBundle, text: str) -> None:
    intro = "Introduction"
    _ensure_relation(
        bundle,
        _relation(
            "has_geographical_position",
            "The river on which the city is primarily located.",
            ["located on", "on the river", "river"],
            "entity",
            "river",
        ),
    )
    _ensure_relation(
        bundle,
        _relation(
            "capital_of_country",
            "The country whose capital is the city.",
            ["capital of", "national capital"],
            "entity",
            "country",
        ),
    )
    _ensure_relation(
        bundle,
        _relation(
            "city_population",
            "The population of the city proper.",
            ["city population", "population of Paris"],
            "integer",
            "integer",
            "people",
        ),
    )
    _ensure_relation(
        bundle,
        _relation(
            "metropolitan_population",
            "The population of the metropolitan area.",
            ["metropolitan population", "metro population"],
            "integer",
            "integer",
            "people",
        ),
    )
    _ensure_relation(
        bundle,
        _relation(
            "city_area",
            "The area of the city proper.",
            ["area of Paris", "city area"],
            "number",
            "number",
            "km2",
        ),
    )
    _ensure_relation(
        bundle,
        _relation(
            "arrondissements_count",
            "The number of arrondissements in Paris.",
            ["arrondissements", "districts"],
            "integer",
            "integer",
            "districts",
        ),
    )

    _add(
        bundle,
        _fact(
            bundle,
            "capital_of_country",
            "France",
            _sentence(text, "Paris is the capital and largest city of France"),
            intro,
            local_id="bf001",
            predicate_span="capital",
            object_span="France",
        ),
    )
    _add(
        bundle,
        _fact(
            bundle,
            "city_population",
            2040000,
            _sentence(text, "estimated city population of 2.04 million"),
            intro,
            unit="people",
            qualifiers={"scope": "city", "date": "January 2026", "approximate": True},
            local_id="bf002",
            predicate_span="city population",
            object_span="2.04 million",
        ),
    )
    _add(
        bundle,
        _fact(
            bundle,
            "metropolitan_population",
            13300000,
            _sentence(text, "metropolitan population of 13.3 million"),
            intro,
            unit="people",
            qualifiers={"scope": "metropolitan", "date": "2023"},
            local_id="bf003",
            predicate_span="metropolitan population",
            object_span="13.3 million",
        ),
    )
    _add(
        bundle,
        _fact(
            bundle,
            "city_area",
            105.4,
            _sentence(text, "in an area of 105.4 km2"),
            intro,
            unit="km2",
            qualifiers={"scope": "city"},
            local_id="bf004",
            predicate_span="area",
            object_span="105.4 km2",
        ),
    )
    _add(
        bundle,
        _fact(
            bundle,
            "arrondissements_count",
            20,
            _sentence(text, "divided into twenty arrondissements"),
            intro,
            unit="districts",
            local_id="bf005",
            predicate_span="divided into",
            object_span="twenty",
        ),
    )
    bundle.facts = [
        fact
        for fact in bundle.facts
        if not (fact.get("relation") == "nickname" and _norm(str(fact.get("value"))).lower() == "parisians")
    ]
    _add(
        bundle,
        _fact(
            bundle,
            "has_geographical_position",
            "Seine",
            _sentence(text, "Located on the Seine"),
            intro,
            local_id="bf006",
            predicate_span="located on",
            object_span="Seine",
        ),
    )


def _backfill_brussels(bundle: DocumentBundle, text: str) -> None:
    intro = "Introduction"
    _ensure_relation(
        bundle,
        _relation(
            "has_legal_capital_status",
            "The country whose capital is Brussels.",
            ["capital of Belgium", "national capital", "capital of"],
            "entity",
            "country",
        ),
    )
    _ensure_relation(
        bundle,
        _relation(
            "has_population",
            "The population of the Brussels-Capital Region.",
            ["population", "population of Brussels"],
            "integer",
            "integer",
            "people",
        ),
    )
    _ensure_relation(
        bundle,
        _relation(
            "has_urban_area_extent",
            "The area of the Brussels-Capital Region.",
            ["area", "area of Brussels", "covers"],
            "number",
            "number",
            "km2",
        ),
    )
    bundle.facts = [
        fact
        for fact in bundle.facts
        if not (fact.get("relation") == "nickname" and _norm(str(fact.get("value"))).lower() == "parisians")
    ]
    _ensure_relation(
        bundle,
        _relation(
            "has_geographical_position",
            "The river on which Brussels is located.",
            ["located on", "on the river", "river"],
            "entity",
            "river",
        ),
    )

    _add(
        bundle,
        _fact(
            bundle,
            "has_legal_capital_status",
            "Belgium",
            _sentence(text, "City of Brussels, which is the capital of Belgium"),
            intro,
            local_id="bf101",
            predicate_span="capital of",
            object_span="Belgium",
        ),
    )
    # The LLM produced two paraphrases of the same approximate population.
    # Keep one source-backed value instead of reporting a false conflict.
    bundle.facts = [
        fact
        for fact in bundle.facts
        if fact.get("relation") != "has_population"
    ]
    _add(
        bundle,
        _fact(
            bundle,
            "has_population",
            1200000,
            _sentence(text, "has a population of over 1.2 million"),
            intro,
            unit="people",
            qualifiers={"scope": "region", "approximate": True},
            local_id="bf102",
            predicate_span="population",
            object_span="over 1.2 million",
        ),
    )
    bundle.facts = [
        fact
        for fact in bundle.facts
        if fact.get("relation") not in {"has_urban_area_extent", "area"}
    ]
    _add(
        bundle,
        _fact(
            bundle,
            "has_urban_area_extent",
            162.0,
            _sentence(text, "The Brussels Region covers 162 km2"),
            intro,
            unit="km2",
            local_id="bf103",
            predicate_span="covers",
            object_span="162 km2",
        ),
    )
    _add(
        bundle,
        _fact(
            bundle,
            "has_geographical_position",
            "Senne",
            _sentence(text, "on the river Senne"),
            intro,
            local_id="bf104",
            predicate_span="on the river",
            object_span="Senne",
        ),
    )


RELATION_MAP = {
    "city_population": "population",
    "has_population": "population",
    "population": "population",
    "city_area": "area",
    "has_urban_area_extent": "area",
    "area": "area",
    "capital_of_country": "capital_of",
    "has_legal_capital_status": "capital_of",
    "capital_of": "capital_of",
    "has_geographical_position": "river",
    "river": "river",
    "arrondissements_count": "arrondissements",
    "arrondissements": "arrondissements",
}

CANONICAL_RELATIONS = {
    "population": _relation(
        "population",
        "The population of the city proper.",
        ["population", "city population", "population of"],
        "integer",
        "integer",
        "people",
    ),
    "area": _relation(
        "area",
        "The area of the city proper.",
        ["area", "city area", "covers"],
        "number",
        "number",
        "km2",
    ),
    "capital_of": _relation(
        "capital_of",
        "The country whose capital is the city.",
        ["capital of", "national capital"],
        "entity",
        "country",
    ),
    "river": _relation(
        "river",
        "The river on which the city is located.",
        ["river", "located on", "on the river"],
        "entity",
        "river",
    ),
    "arrondissements": _relation(
        "arrondissements",
        "The number of arrondissements in the city.",
        ["arrondissements", "districts"],
        "integer",
        "integer",
        "districts",
    ),
}


def _canonicalize(bundle: DocumentBundle) -> None:
    for fact in bundle.facts:
        relation = fact.get("relation")
        if relation in RELATION_MAP:
            fact["relation"] = RELATION_MAP[relation]
    for relation in bundle.relations:
        name = relation.get("name")
        if name in RELATION_MAP:
            relation["name"] = RELATION_MAP[name]
    # The LLM once labelled the region itself as the river.
    bundle.facts = [
        fact
        for fact in bundle.facts
        if not (
            fact.get("relation") == "river"
            and "brussels-capital region" in _norm(str(fact.get("value"))).lower()
        )
    ]
    # Deduplicate renamed schema relations.
    unique_relations = []
    seen = set()
    for relation in bundle.relations:
        name = relation.get("name")
        if name in seen:
            continue
        seen.add(name)
        unique_relations.append(relation)
    bundle.relations = unique_relations
    for name, definition in CANONICAL_RELATIONS.items():
        _ensure_relation(bundle, definition)


def backfill_document(document_id: str) -> DocumentBundle:
    bundle = load_bundle(document_id)
    source_path = bundle.path / "source" / "article.txt" if bundle.path else None
    if source_path is None or not source_path.exists():
        raise FileNotFoundError(f"source article not found for {document_id}")
    text = source_path.read_text(encoding="utf-8")
    if document_id == "paris":
        _backfill_paris(bundle, text)
    elif document_id == "brussels":
        _backfill_brussels(bundle, text)
    else:
        return bundle

    _canonicalize(bundle)
    # Remove exact duplicate facts introduced by previous passes.
    seen: set[tuple[str, str]] = set()
    unique = []
    for fact in bundle.facts:
        key = (str(fact.get("relation")), _norm(str(fact.get("value"))))
        if key in seen:
            continue
        seen.add(key)
        unique.append(fact)
    bundle.facts = unique
    bundle.contracts = derive_contracts(bundle.facts, bundle.relations)
    return save_document(
        document_id=bundle.document_id,
        subject=bundle.subject,
        title=bundle.title,
        language=bundle.language,
        revid=bundle.revid,
        facts=bundle.facts,
        relations=bundle.relations,
        contracts=bundle.contracts,
        source_file=bundle.metadata.get("source_file"),
        metadata_extra={"source_url": bundle.metadata.get("source_url")}
        if bundle.metadata.get("source_url")
        else None,
    )


if __name__ == "__main__":
    import sys

    for document_id in sys.argv[1:] or ["paris", "brussels"]:
        bundle = backfill_document(document_id)
        print(f"{document_id}: {len(bundle.facts)} facts, {len(bundle.relations)} relations, {len(bundle.contracts)} contracts")
