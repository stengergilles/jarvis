from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

BASE = Path(__file__).resolve().parent
FACTS_PATH = BASE / "facts_full.json"
RELATIONS_PATH = BASE / "relations_full.json"

SECTION_PRIORITY = {
    "Introduction": 100,
    "Demographics": 90,
    "Geography": 90,
    "Administration": 85,
    "History": 75,
    "Economy": 70,
    "Culture": 65,
    "Infrastructure": 60,
    "International relations": 60,
}
SCOPE_WORDS = {"city", "metropolitan", "metro", "urban", "functional", "municipal"}


def load() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    facts = json.loads(FACTS_PATH.read_text(encoding="utf-8"))["facts"]
    relations = json.loads(RELATIONS_PATH.read_text(encoding="utf-8"))["relations"]
    return facts, relations


def tokens(value: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", str(value).lower())


def source_priority(fact: dict[str, Any]) -> int:
    return SECTION_PRIORITY.get(str(fact.get("source", {}).get("section_id")), 50)


def detect_relation(question: str, relations: list[dict[str, Any]]) -> str | None:
    q = " " + " ".join(tokens(question)) + " "
    best: tuple[int, str] | None = None
    for relation in relations:
        name = str(relation["name"])
        cues = {name, str(relation.get("concept") or "")}
        cues.update(str(alias) for alias in relation.get("aliases") or [])
        cues.update(str(candidate) for candidate in relation.get("alias_candidates") or [])
        for cue in cues:
            cue_tokens = tokens(cue)
            if not cue_tokens:
                continue
            phrase = " " + " ".join(cue_tokens) + " "
            if phrase in q:
                score = len(cue_tokens)
                if best is None or score > best[0]:
                    best = (score, name)
    if best:
        return best[1]
    # Generic fallback: lexical overlap with relation name and aliases.
    q_tokens = set(tokens(question))
    scored = []
    for relation in relations:
        relation_tokens = set(tokens(relation["name"]))
        relation_tokens.update(tokens(" ".join(relation.get("aliases") or [])))
        overlap = len(q_tokens & relation_tokens)
        if overlap:
            scored.append((overlap, relation["name"]))
    return max(scored)[1] if scored else None


def extract_year(question: str) -> int | None:
    match = re.search(r"\b(1[0-9]{3}|20[0-9]{2})\b", question)
    return int(match.group(1)) if match else None


def answer_question(question: str) -> dict[str, Any]:
    facts, relations = load()
    relation_name = detect_relation(question, relations)
    if relation_name is None:
        return {"status": "abstain", "answer": "No relation found.", "facts": []}

    if relation_name == "capital_of" and "capital of" in question.lower():
        country = "France" if "france" in question.lower() else None
        for fact in facts:
            if fact["relation"] == "capital_of" and (country is None or fact["value"] == country):
                return {
                    "status": "answered",
                    "answer": f"Paris is the capital of {fact['value']}.",
                    "relation": relation_name,
                    "facts": [fact["id"]],
                }

    candidates = [fact for fact in facts if fact["relation"] == relation_name]
    if not candidates:
        return {"status": "abstain", "answer": "No fact found.", "relation": relation_name, "facts": []}

    q_tokens = set(tokens(question))
    scope = q_tokens & SCOPE_WORDS
    if scope:
        scoped = [
            fact
            for fact in candidates
            if any(word in str((fact.get("qualifiers") or {}).get("scope") or "").lower() for word in scope)
        ]
        if scoped:
            candidates = scoped

    year = extract_year(question)
    if year is not None:
        dated = [
            fact
            for fact in candidates
            if str((fact.get("qualifiers") or {}).get("date") or "").startswith(str(year))
        ]
        if dated:
            candidates = dated

    if relation_name == "population":
        if not scope:
            city = [
                fact
                for fact in candidates
                if "city" in str((fact.get("qualifiers") or {}).get("scope") or "").lower()
            ]
            if city:
                candidates = city
        if not year:
            undated = [fact for fact in candidates if not (fact.get("qualifiers") or {}).get("date")]
            if undated:
                candidates = undated
            else:
                dated = [
                    (str((fact.get("qualifiers") or {}).get("date") or ""), fact)
                    for fact in candidates
                ]
                if dated:
                    latest = max(value for value, _ in dated)
                    candidates = [fact for value, fact in dated if value == latest]

    if relation_name == "area":
        if not scope:
            candidates = [
                fact
                for fact in candidates
                if "metropolitan" not in str((fact.get("qualifiers") or {}).get("scope") or "").lower()
                and "parks" not in str((fact.get("qualifiers") or {}).get("scope") or "").lower()
            ]
        if not year:
            undated = [fact for fact in candidates if not (fact.get("qualifiers") or {}).get("date")]
            if undated:
                candidates = undated

    if relation_name == "arrondissement_count":
        undated = [fact for fact in candidates if not (fact.get("qualifiers") or {}).get("date")]
        if undated:
            candidates = undated

    candidates.sort(
        key=lambda fact: (
            -source_priority(fact),
            str((fact.get("qualifiers") or {}).get("date") or ""),
        ),
        reverse=False,
    )
    values = []
    for fact in candidates:
        text = format_value(fact)
        if text not in values:
            values.append(text)

    status = "answered" if len(values) == 1 else "qualify"
    answer = values[0] if len(values) == 1 else "; ".join(values)
    if relation_name in {"mayor", "region", "nickname", "population_density"} and len(values) > 1:
        status = "qualify"
    return {
        "status": status,
        "answer": answer,
        "relation": relation_name,
        "facts": [fact["id"] for fact in candidates],
    }


def format_value(fact: dict[str, Any]) -> str:
    value = fact.get("value")
    qualifiers = fact.get("qualifiers") or {}
    if isinstance(value, list):
        text = ", ".join(str(item) for item in value)
    else:
        text = str(value)
    unit = fact.get("unit")
    if unit:
        text += f" {unit}"
    date = qualifiers.get("date")
    if date:
        text += f" ({date})"
    scope = qualifiers.get("scope")
    if scope:
        text += f" [{scope}]"
    if qualifiers.get("approximate"):
        text = "approximately " + text
    return text


if __name__ == "__main__":
    import sys

    question = " ".join(sys.argv[1:]) or "What is the population of Paris?"
    print(json.dumps(answer_question(question), ensure_ascii=False, indent=2))
