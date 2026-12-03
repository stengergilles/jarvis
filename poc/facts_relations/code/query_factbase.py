from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any

from factbase import DocumentBundle, list_bundles

BASE = Path(__file__).resolve().parent
STOP = {
    "who", "what", "when", "where", "which", "how", "is", "are", "the", "a", "an",
    "of", "in", "on", "for", "to", "does", "do", "did", "many", "much", "was", "were",
}


def tokens(value: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", str(value).lower())


def content_tokens(value: str, extra_stop: set[str] | None = None) -> set[str]:
    stop = STOP | (extra_stop or set())
    result = set()
    for token in tokens(value):
        if token in stop:
            continue
        if len(token) > 3 and token.endswith("s"):
            token = token[:-1]
        result.add(token)
    return result


def normalize_text(value: str) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = text.encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def value_matches_phrase(value: Any, phrase: str) -> bool:
    if isinstance(value, list):
        return any(value_matches_phrase(item, phrase) for item in value)
    if not isinstance(value, str) or isinstance(value, bool):
        return False
    value_norm = normalize_text(value)
    phrase_norm = normalize_text(phrase)
    if not value_norm or not phrase_norm:
        return False
    if value_norm == phrase_norm:
        return True
    ignored = {"the", "a", "an", "of", "region", "city", "metropolitan", "area", "people"}
    value_tokens = {token for token in value_norm.split() if token not in ignored}
    phrase_tokens = set(phrase_norm.split())
    return bool(value_tokens) and value_tokens <= phrase_tokens


def relation_cues(relation: dict[str, Any]) -> set[str]:
    cues = {relation.get("name") or "", relation.get("concept") or ""}
    cues.update(relation.get("aliases") or [])
    cues.update(relation.get("alias_candidates") or [])
    cues.update(relation.get("predicate_aliases") or [])
    return {str(cue) for cue in cues if cue}


def detect_relation(
    question: str,
    relations: list[dict[str, Any]],
    *,
    extra_stop: set[str] | None = None,
) -> str | None:
    q_tokens = content_tokens(question, extra_stop)
    q_lower = re.sub(r"\s+", " ", question.lower()).strip()
    best = None
    for relation in relations:
        for cue in relation_cues(relation):
            cue_tokens = content_tokens(cue, extra_stop)
            if not cue_tokens:
                continue
            overlap = len(q_tokens & cue_tokens)
            cue_phrase = re.sub(r"\s+", " ", cue.lower()).strip()
            exact = bool(cue_phrase and len(cue_phrase) > 3 and cue_phrase in q_lower)
            if not exact and not overlap:
                continue
            score = (1 if exact else 0, overlap, len(cue_tokens))
            if best is None or score > best[0]:
                best = (score, relation["name"])
    return best[1] if best else None


def detect_relation_by_value(question: str, bundles: list[DocumentBundle]) -> str | None:
    """Resolve a relation from an object value explicitly named in the question.

    Subject names are values too (for example ``Paris``), but they identify the
    document, not the relation. Ignore them so "area of Paris" cannot fall back
    to a relation whose value happens to be Paris.
    """
    subject_aliases = {
        normalize_text(alias)
        for bundle in bundles
        for alias in bundle.aliases()
        if not alias.startswith("subject:") and normalize_text(alias)
    }
    best: tuple[int, str] | None = None
    for bundle in bundles:
        for fact in bundle.facts:
            value = fact.get("value")
            if not isinstance(value, str) or not value_matches_phrase(value, question):
                continue
            if normalize_text(value) in subject_aliases:
                continue
            score = len(normalize_text(value).split())
            candidate = (score, fact["relation"])
            if best is None or candidate > best:
                best = candidate
    return best[1] if best else None


def detect_object(
    question: str,
    relation_name: str,
    bundles: list[DocumentBundle],
    subjects: list[DocumentBundle],
) -> str | None:
    """Find an explicit object argument mentioned in the question.

    First match against values already present in the fact base. If the object is
    unknown, use the relation's predicate cue to take the trailing phrase.
    """
    relation = next(
        (
            item
            for bundle in bundles
            for item in bundle.relations
            if item.get("name") == relation_name
        ),
        None,
    )
    if relation is None:
        return None
    if relation.get("value_type") in {"integer", "number"} or relation_name in {
        "river",
        "population",
        "area",
        "nickname",
        "arrondissements",
    }:
        # For measurements and direct properties the value is the answer,
        # not a filter argument.
        return None

    known_values: list[str] = []
    for bundle in bundles:
        for fact in bundle.facts:
            if fact["relation"] != relation_name:
                continue
            value = fact.get("value")
            if isinstance(value, str) and value_matches_phrase(value, question):
                known_values.append(value)
    if known_values:
        return max(known_values, key=lambda value: len(normalize_text(value)))

    subject_names = {
        normalize_text(alias)
        for bundle in subjects
        for alias in bundle.aliases()
        if not alias.startswith("subject:") and normalize_text(alias)
    }
    question_norm = normalize_text(question)
    object_cues = set(relation.get("aliases") or []) | set(relation.get("predicate_aliases") or [])
    cues = sorted(object_cues, key=lambda cue: len(normalize_text(cue)), reverse=True)
    for cue in cues:
        cue_norm = normalize_text(cue)
        if len(cue_norm) < 4 or "..." in cue:
            continue
        index = question_norm.find(cue_norm)
        if index < 0:
            continue
        tail = question_norm[index + len(cue_norm):].strip()
        if not tail:
            continue
        phrase = " ".join(tail.split()[:5])
        if phrase in subject_names:
            continue
        if any(phrase.startswith(name + " ") for name in subject_names):
            continue
        return phrase
    return None


def subject_tokens(bundles: list[DocumentBundle]) -> set[str]:
    names: set[str] = set()
    for bundle in bundles:
        for alias in bundle.aliases():
            if alias.startswith("subject:"):
                continue
            for token in tokens(alias):
                if token not in STOP and len(token) > 2:
                    names.add(token)
    return names
    names: set[str] = set()
    for bundle in bundles:
        for alias in bundle.aliases():
            if alias.startswith("subject:"):
                continue
            for token in tokens(alias):
                if token not in STOP and len(token) > 2:
                    names.add(token)
    return names


def detect_subjects(question: str, bundles: list[DocumentBundle]) -> list[DocumentBundle]:
    lowered = question.lower()
    selected = []
    for bundle in bundles:
        for alias in bundle.aliases():
            if alias.startswith("subject:"):
                continue
            if re.search(rf"\b{re.escape(alias.lower())}\b", lowered):
                selected.append(bundle)
                break
    return selected


def parse_year(question: str) -> int | None:
    match = re.search(r"\b(1[0-9]{3}|20[0-9]{2})\b", question)
    return int(match.group(1)) if match else None


def date_value(fact: dict[str, Any]) -> str:
    return str((fact.get("qualifiers") or {}).get("date") or "")


def normalize_scope(value: str) -> str:
    words = [
        token
        for token in tokens(value)
        if token not in {"paris", "of", "the", "de", "d", "la", "le", "les", "city"}
    ]
    if not words:
        return "city" if "city" in tokens(value) else "default"
    return "_".join(words)


def scope_value(fact: dict[str, Any]) -> str:
    return normalize_scope(str((fact.get("qualifiers") or {}).get("scope") or ""))


def is_capital_relation(relation_name: str) -> bool:
    return "capital" in relation_name


def format_value(fact: dict[str, Any]) -> str:
    value = fact.get("value")
    text = ", ".join(str(item) for item in value) if isinstance(value, list) else str(value)
    unit = fact.get("unit")
    if unit and unit.lower() not in text.lower():
        text += f" {unit}"
    qualifiers = fact.get("qualifiers") or {}
    if qualifiers.get("at_least"):
        text = "at least " + text
    elif qualifiers.get("at_most"):
        text = "at most " + text
    elif qualifiers.get("approximate"):
        text = "approximately " + text
    details = []
    if qualifiers.get("date"):
        details.append(str(qualifiers["date"]))
    if details:
        text += " (" + ", ".join(details) + ")"
    return text


def answer_one(
    question: str,
    bundle: DocumentBundle,
    relation_name: str,
    contract: dict[str, Any],
    object_phrase: str | None = None,
) -> dict[str, Any]:
    candidates = [fact for fact in bundle.facts if fact["relation"] == relation_name]
    if object_phrase:
        candidates = [
            fact
            for fact in candidates
            if value_matches_phrase(fact.get("value"), object_phrase)
        ]
        if not candidates:
            return {
                "status": "abstain",
                "answer": f"No fact matching object {object_phrase!r}.",
                "relation": relation_name,
                "subject": bundle.subject,
                "object": object_phrase,
                "facts": [],
            }
    if not candidates:
        return {
            "status": "abstain",
            "answer": "No fact found.",
            "relation": relation_name,
            "subject": bundle.subject,
            "facts": [],
        }

    if is_capital_relation(relation_name) and "capital of" in question.lower():
        for fact in candidates:
            return {
                "status": "answered",
                "answer": f"{bundle.subject} is the capital of {fact['value']}.",
                "relation": relation_name,
                "subject": bundle.subject,
                "facts": [fact["id"]],
            }
        return {
            "status": "abstain",
            "answer": "No matching capital fact.",
            "relation": relation_name,
            "subject": bundle.subject,
            "facts": [],
        }

    q_tokens = content_tokens(question)
    scopes = {scope_value(fact).lower() for fact in candidates if scope_value(fact)}
    explicit_scopes = {
        scope
        for scope in scopes
        if scope and all(token in q_tokens for token in content_tokens(scope))
    }
    if explicit_scopes:
        candidates = [fact for fact in candidates if scope_value(fact).lower() in explicit_scopes]

    year = parse_year(question)
    if year:
        dated = [fact for fact in candidates if str(year) in date_value(fact)]
        if dated:
            candidates = dated

    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for fact in candidates:
        grouped[scope_value(fact) or "__default__"].append(fact)

    lines: list[str] = []
    conflicts: list[dict[str, Any]] = []
    multi_valued = bool(contract.get("multi_valued"))
    for scope, items in grouped.items():
        if contract.get("temporal_policy") in {"latest_per_scope", "latest"}:
            dated = [fact for fact in items if date_value(fact)]
            if dated:
                latest = max(date_value(fact) for fact in dated)
                items = [fact for fact in dated if date_value(fact) == latest]
        values_by_date: dict[str, set[str]] = defaultdict(set)
        for fact in items:
            values_by_date[date_value(fact)].add(str(fact.get("value")))
        if not multi_valued:
            for date, values in values_by_date.items():
                if len(values) > 1:
                    conflicts.append({"scope": scope, "date": date, "values": sorted(values)})
        label = "default" if scope == "__default__" else scope
        for fact in items:
            line = f"{label}: {format_value(fact)}"
            if line not in lines:
                lines.append(line)

    max_items = int(contract.get("max_items") or 4)
    if len(lines) > max_items:
        lines = lines[:max_items] + [f"... {len(lines) - max_items} more variants"]
    status = "qualify" if len(lines) > 1 else "answered"
    if conflicts:
        status = "conflict"
    return {
        "status": status,
        "answer": "; ".join(lines),
        "relation": relation_name,
        "subject": bundle.subject,
        "contract": contract,
        "conflicts": conflicts,
        "facts": [fact["id"] for fact in candidates],
    }


def answer_question(
    question: str,
    *,
    bundles: list[DocumentBundle] | None = None,
) -> dict[str, Any]:
    bundles = bundles if bundles is not None else list_bundles()
    if not bundles:
        return {"status": "abstain", "answer": "No documents loaded.", "facts": []}

    subjects = detect_subjects(question, bundles)
    all_relations: list[dict[str, Any]] = []
    for bundle in bundles:
        all_relations.extend(bundle.relations)
    extra_stop = subject_tokens(bundles)
    relation_name = detect_relation(question, all_relations, extra_stop=extra_stop)
    if relation_name is None:
        relation_name = detect_relation_by_value(question, bundles)
    if relation_name is None:
        return {"status": "abstain", "answer": "No relation found.", "facts": []}
    object_phrase = detect_object(question, relation_name, bundles, subjects)

    if not subjects:
        if is_capital_relation(relation_name) and "capital of" in question.lower():
            results = [
                answer_one(
                    question,
                    bundle,
                    relation_name,
                    {item["relation"]: item for item in bundle.contracts}.get(relation_name, {}),
                    object_phrase,
                )
                for bundle in bundles
            ]
            results = [result for result in results if result["status"] != "abstain"]
            if len(results) == 1:
                return results[0]
            if not results:
                return {
                    "status": "abstain",
                    "answer": f"No capital fact matching object {object_phrase!r}.",
                    "relation": relation_name,
                    "object": object_phrase,
                    "facts": [],
                }
            return {
                "status": "comparison",
                "answer": "; ".join(result["answer"] for result in results),
                "relation": relation_name,
                "subjects": [result["subject"] for result in results],
                "answers": results,
                "facts": [fact_id for result in results for fact_id in result["facts"]],
            }
        return {
            "status": "abstain",
            "answer": "No document subject found.",
            "relation": relation_name,
            "object": object_phrase,
            "facts": [],
        }

    results = []
    for bundle in subjects:
        contract = {item["relation"]: item for item in bundle.contracts}.get(relation_name, {})
        results.append(answer_one(question, bundle, relation_name, contract, object_phrase))
    if len(results) == 1:
        return results[0]
    answered = [result for result in results if result["status"] != "abstain"]
    if not answered:
        return {
            "status": "abstain",
            "answer": "No fact found for the selected subjects.",
            "relation": relation_name,
            "subjects": [bundle.subject for bundle in subjects],
            "answers": results,
            "facts": [],
        }
    return {
        "status": "comparison",
        "answer": "; ".join(f"{result['subject']}: {result['answer']}" for result in answered),
        "relation": relation_name,
        "subjects": [bundle.subject for bundle in subjects],
        "answers": results,
        "facts": [fact_id for result in results for fact_id in result["facts"]],
    }


if __name__ == "__main__":
    import sys

    question = " ".join(sys.argv[1:]) or "What is the population of Paris?"
    print(json.dumps(answer_question(question), ensure_ascii=False, indent=2))
