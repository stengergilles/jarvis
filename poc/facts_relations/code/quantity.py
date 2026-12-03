from __future__ import annotations

import re
from typing import Any

SCALES = {
    "thousand": 1_000.0,
    "million": 1_000_000.0,
    "billion": 1_000_000_000.0,
    "trillion": 1_000_000_000_000.0,
    "k": 1_000.0,
    "m": 1_000_000.0,
    "bn": 1_000_000_000.0,
}

NUMBER_WORDS = {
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
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
    "hundred": 100,
}

UNIT_ALIASES = {
    "km2": "km2",
    "km²": "km2",
    "square kilometres": "km2",
    "square kilometers": "km2",
    "people": "people",
    "inhabitants": "people",
    "residents": "people",
    "person": "people",
    "m": "m",
    "metres": "m",
    "meters": "m",
    "metre": "m",
    "meter": "m",
    "districts": "districts",
    "municipalities": "municipalities",
    "years": "years",
    "year": "years",
}


def _norm(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _precision(number: float, literal: str, scale: float = 1.0) -> float:
    match = re.search(r"\d+(?:[.,]\d+)?", literal)
    if match:
        raw = match.group(0).replace(",", ".")
        decimals = len(raw.split(".")[1]) if "." in raw else 0
        exponent = 0
        value = scale
        while value > 1 and abs(value / 10 - round(value / 10)) < 1e-9:
            value /= 10
            exponent += 1
        if scale > 1:
            return 10 ** max(0, exponent - decimals)
        return 10 ** (-decimals)
    if abs(number) < 1:
        return 0.01
    if abs(number) < 10:
        return 0.1
    return 1.0


def parse_number(literal: str) -> tuple[float, float] | None:
    text = _norm(literal).lower().replace(",", ".")
    match = re.search(
        r"(?P<num>\d+(?:\.\d+)?)\s*(?P<scale>thousand|million|billion|trillion|bn)?",
        text,
    )
    if match:
        number = float(match.group("num"))
        scale_name = match.group("scale") or ""
        scale = SCALES.get(scale_name, 1.0)
        number *= scale
        return number, _precision(number, match.group(0), scale)
    for word, number in NUMBER_WORDS.items():
        if re.search(rf"\b{re.escape(word)}\b", text):
            return float(number), 1.0
    return None


def _qualifiers(literal: str, value: Any, existing: dict[str, Any] | None) -> dict[str, Any]:
    result = dict(existing or {})
    text = _norm(literal).lower()
    if re.search(r"\b(over|more than|at least|plus de)\b", text):
        result["at_least"] = True
    if re.search(r"\b(under|less than|at most|up to|moins de)\b", text):
        result["at_most"] = True
    if re.search(r"\b(about|around|approximately|estimated|some|nearly|environ)\b", text):
        result["approximate"] = True
    return result


def normalize_value(
    value: Any,
    unit: str | None,
    object_span: str,
    relation: dict[str, Any] | None,
) -> tuple[Any, str | None, dict[str, Any], float | None, str | None]:
    """Return normalized value, unit, qualifiers, precision, error.

    The LLM may propose a normalized value. The validator still parses the
    exact surface span and only accepts a numeric conversion when it is
    consistent with that span.
    """
    relation = relation or {}
    value_type = str(relation.get("value_type") or "text")
    qualifiers = _qualifiers(object_span, value, None)
    canonical_unit = UNIT_ALIASES.get(_norm(unit).lower(), _norm(unit) or None)
    relation_unit = _norm(relation.get("unit")) or None

    if value_type not in {"integer", "number"}:
        if canonical_unit is None:
            canonical_unit = relation_unit
        return value, canonical_unit, qualifiers, None, None

    parsed = parse_number(_norm(value))
    if parsed is None:
        parsed = parse_number(object_span)
    if parsed is None:
        return value, canonical_unit, qualifiers, None, "numeric_value_unparseable"
    number, precision = parsed

    # If the model gave "1.2" with unit "million", normalize to 1.2M.
    if canonical_unit and canonical_unit.lower() in SCALES:
        number *= SCALES[canonical_unit.lower()]
        precision = _precision(number, object_span, SCALES[canonical_unit.lower()])
        canonical_unit = relation_unit

    # Do not silently accept a value that disagrees with the exact source span.
    source_parsed = parse_number(object_span)
    if source_parsed is not None:
        source_number, source_precision = source_parsed
        if source_number and abs(number - source_number) > max(0.5, abs(source_number) * 1e-6):
            # A unit conversion may legitimately change the numeric value;
            # only reject when the source did not express a scale/unit.
            if not re.search(r"\b(thousand|million|billion|trillion|km2|km²|people|inhabitants)\b", object_span, re.I):
                return value, canonical_unit, qualifiers, None, "numeric_value_mismatch"
        else:
            precision = source_precision

    if value_type == "integer" and float(number).is_integer():
        number = int(number)
    if canonical_unit is None:
        canonical_unit = relation_unit
    return number, canonical_unit, qualifiers, precision, None
