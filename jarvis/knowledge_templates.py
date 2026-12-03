#!/usr/bin/env python3
"""Gabarits de questions factuelles, indépendants de spaCy.

Un gabarit transforme une question nominale (« capitale de la France ») en
un fait paramétré (``capital(country=France)``). Il ne contient aucune
réponse et n'appelle aucun LLM.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Iterable

from .text import clean_subject, normalize_text

_DEFAULT_PATH = Path(__file__).resolve().parent / "data" / "knowledge_templates.json"

_TRAILING_FILLER_RE = re.compile(
    r"\s+(?:actuelle?|aujourd hui|maintenant|svp|stp|merci)$"
)
_YEAR_RE = re.compile(r"\b(?:1[0-9]{3}|20[0-9]{2})\b")
_MULTI_SUBJECT_RE = re.compile(r"\b(?:ou|et de|et la|et le|et les|et l)\b")
_ALTERNATIVE_RE = re.compile(r"\bou\b")
_MULTI_SPLIT_RE = re.compile(
    r"\s*(?:,|;)\s*"
    r"|\s+et\s+(?=(?:de|du|des|la|le|les|l)\s+)"
    r"|\s+de\s+(?=(?:la|le|les|l)\s+)"
)
_HISTORICAL_RE = re.compile(r"\b(?:historique|ancienne?|avant|apres)\b")
_WEATHER_DAY_TOKENS = {
    "aujourd", "hui", "demain", "apres", "hier", "today", "tomorrow",
    "prochain", "prochaine", "prochains", "prochaines", "jour", "jours",
}
_ALIAS_TOKEN_RE = re.compile(r"\{([a-z][a-z0-9_]*)\}")
_NATIONALITY_ADJECTIVES = {
    "francaise", "francais", "belge", "allemande", "allemand",
    "italienne", "italien", "espagnole", "espagnol", "portugaise",
    "portugais", "britannique", "anglaise", "anglais", "americaine",
    "americain", "chinoise", "chinois", "japonaise", "japonais",
    "russe", "neerlandaise", "neerlandais", "suisse", "grecque", "grec",
    "canadienne", "canadien", "mexicaine", "mexicain", "bresilienne",
    "bresilien", "indienne", "indien", "australienne", "australien",
    "irlandaise", "irlandais", "ecossaise", "ecossais", "galloise",
    "gallois", "danoise", "danois", "suedoise", "suedois",
    "norvegienne", "norvegien", "finlandaise", "finlandais",
    "polonaise", "polonais", "turque", "turc", "egyptienne", "egyptien",
    "marocaine", "marocain", "algerienne", "algerien", "tunisienne",
    "tunisien", "senegalaise", "senegalais", "ivoirienne", "ivoirien",
    "camerounaise", "camerounais", "congolaise", "congolais",
    "coreenne", "coreen", "vietnamienne", "vietnamien", "thailandaise",
    "thailandais", "indonesienne", "indonesien", "malaisienne",
    "malaisien", "philippine", "philippin", "pakistanaise", "pakistanais",
    "iranienne", "iranien", "irakienne", "irakien", "israelienne",
    "israelien", "saoudienne", "saoudien", "emiratie", "emirati",
    "qatarie", "qatari",
}


def _valid_subject(subject: str) -> bool:
    text = str(subject or "").strip()
    if not text or len(text.split()) > 8:
        return False
    if _YEAR_RE.search(text) or _HISTORICAL_RE.search(text):
        return False
    if text in _NATIONALITY_ADJECTIVES or "capitale" in text:
        return False
    return True


def _split_subjects(subject: str) -> tuple[str, ...]:
    parts: list[str] = []
    for raw in _MULTI_SPLIT_RE.split(str(subject or "")):
        part = _TRAILING_FILLER_RE.sub("", raw.strip()).strip()
        cleaned = clean_subject(part)
        if cleaned:
            parts.append(cleaned)
    return tuple(dict.fromkeys(parts))


def _normalize_aliases(payload: Any) -> dict[str, tuple[str, ...]]:
    """Normalise les synonymes déclarés dans le fichier de gabarits."""
    if not isinstance(payload, dict):
        return {}
    aliases: dict[str, tuple[str, ...]] = {}
    for raw_name, raw_values in payload.items():
        name = str(raw_name or "").strip()
        if not name or not isinstance(raw_values, list):
            continue
        values: list[str] = []
        for raw_value in raw_values:
            value = normalize_text(str(raw_value or ""))
            if value and value not in values:
                values.append(value)
        if values:
            aliases[name] = tuple(sorted(values, key=len, reverse=True))
    return aliases


def _expand_pattern(
    pattern: str, aliases: dict[str, tuple[str, ...]]
) -> str | None:
    """Remplace ``{nom}`` par une alternation de synonymes échappés."""
    missing = False

    def replace(match: re.Match[str]) -> str:
        nonlocal missing
        values = aliases.get(match.group(1))
        if not values:
            missing = True
            return match.group(0)
        alternatives = "|".join(re.escape(value) for value in values)
        return f"(?:{alternatives})"

    expanded = _ALIAS_TOKEN_RE.sub(replace, pattern)
    return None if missing else expanded


@dataclass(frozen=True)
class KnowledgeTemplate:
    id: str
    predicate: str
    patterns: tuple[str, ...]
    slot: str = "subject"
    description: str = ""
    tool: str = "knowledge"
    step_args: dict[str, str] = field(default_factory=dict)
    subject_required: bool = True
    multi_subject: bool = False
    negatives: tuple[str, ...] = ()
    merged_from: tuple[str, ...] = ()
    _compiled: tuple[re.Pattern[str], ...] = field(
        default=(), init=False, repr=False, compare=False
    )
    _compiled_negatives: tuple[re.Pattern[str], ...] = field(
        default=(), init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        compiled = tuple(
            re.compile(pattern) for pattern in self.patterns if pattern
        )
        compiled_negatives = tuple(
            re.compile(pattern) for pattern in self.negatives if pattern
        )
        object.__setattr__(self, "_compiled", compiled)
        object.__setattr__(self, "_compiled_negatives", compiled_negatives)

    def match(self, text: str) -> "KnowledgeTemplateMatch | None":
        normalized = normalize_text(text)
        if not normalized:
            return None
        if any(
            pattern.search(normalized)
            for pattern in self._compiled_negatives
        ):
            return None
        for pattern in self._compiled:
            match = pattern.match(normalized)
            if match is None:
                continue
            if not self.subject_required:
                return KnowledgeTemplateMatch(
                    template=self,
                    subject="",
                    slot="",
                    original=text,
                )
            raw_subject = str(match.groupdict().get("subject") or "").strip()
            if _ALTERNATIVE_RE.search(raw_subject):
                continue
            if self.multi_subject:
                parts = _split_subjects(raw_subject)
                if len(parts) > 1 and all(
                    _valid_subject(part) for part in parts
                ):
                    return KnowledgeTemplateMatch(
                        template=self,
                        subject="",
                        slot=self.slot,
                        original=text,
                        subjects=parts,
                    )
            subject = clean_subject(raw_subject)
            if not subject:
                continue
            subject = _TRAILING_FILLER_RE.sub("", subject).strip()
            if not _valid_subject(subject):
                continue
            if _MULTI_SUBJECT_RE.search(subject):
                continue
            if self.tool == "weather":
                if any(
                    token in subject.split()
                    for token in _WEATHER_DAY_TOKENS
                ):
                    # « météo demain à Paris » exige une date relative : le
                    # LLM appellera weather avec date=demain. Le gabarit
                    # nominal ne doit pas transformer « demain » en ville.
                    continue
                if " et " in f" {subject} " or " ou " in f" {subject} ":
                    # Plusieurs lieux : laisse le LLM poser la question ou
                    # appeler l'outil pour chaque lieu.
                    continue
            extra: list[tuple[str, str]] = []
            for name, raw_value in match.groupdict().items():
                if name == "subject" or raw_value is None:
                    continue
                value = normalize_text(str(raw_value)).strip(" .,;:!?")
                if value:
                    extra.append((name, value))
            return KnowledgeTemplateMatch(
                template=self,
                subject=subject,
                slot=self.slot,
                original=text,
                extra=tuple(extra),
            )
        return None


@dataclass(frozen=True)
class KnowledgeTemplateMatch:
    template: KnowledgeTemplate
    subject: str
    slot: str
    original: str
    subjects: tuple[str, ...] = ()
    extra: tuple[tuple[str, str], ...] = ()


def _template_from_dict(
    payload: Any, aliases: dict[str, tuple[str, ...]] | None = None
) -> KnowledgeTemplate | None:
    if not isinstance(payload, dict):
        return None
    template_id = str(payload.get("id") or "").strip()
    predicate = str(payload.get("predicate") or "").strip().lower()
    patterns = payload.get("patterns")
    if not template_id or not predicate or not isinstance(patterns, list):
        return None
    expanded_patterns: list[str] = []
    for raw_pattern in patterns:
        pattern = str(raw_pattern or "").strip()
        if not pattern:
            continue
        expanded = _expand_pattern(pattern, aliases or {})
        if expanded is None:
            # Un alias inconnu rend le gabarit ambigu : on le désactive
            # plutôt que de le laisser matcher une forme littérale.
            return None
        expanded_patterns.append(expanded)
    clean_patterns = tuple(expanded_patterns)
    if not clean_patterns:
        return None
    slot = str(payload.get("slot") or "subject").strip() or "subject"
    tool = str(payload.get("tool") or "knowledge").strip().lower() or "knowledge"
    subject_required = bool(payload.get("subject_required", True))
    multi_subject = bool(payload.get("multi_subject", False))
    raw_negatives = payload.get("negatives")
    negatives: tuple[str, ...] = ()
    if isinstance(raw_negatives, list):
        negatives = tuple(
            str(pattern).strip()
            for pattern in raw_negatives
            if str(pattern).strip()
        )
    raw_args = payload.get("args")
    step_args: dict[str, str] = {}
    if isinstance(raw_args, dict):
        step_args = {
            str(key): str(value)
            for key, value in raw_args.items()
            if str(key).strip()
        }
    return KnowledgeTemplate(
        id=template_id,
        predicate=predicate,
        patterns=clean_patterns,
        slot=slot,
        description=str(payload.get("description") or ""),
        tool=tool,
        step_args=step_args,
        subject_required=subject_required,
        multi_subject=multi_subject,
        negatives=negatives,
    )


@dataclass(frozen=True)
class _MergeKey:
    """Identité fonctionnelle de deux exemples de gabarit fusionnables."""

    predicate: str
    tool: str
    slot: str
    step_args: tuple[tuple[str, str], ...]
    subject_required: bool
    multi_subject: bool


def _merge_key(template: KnowledgeTemplate) -> _MergeKey:
    return _MergeKey(
        predicate=template.predicate,
        tool=template.tool,
        slot=template.slot,
        step_args=tuple(sorted(template.step_args.items())),
        subject_required=template.subject_required,
        multi_subject=template.multi_subject,
    )


def _merge_templates(
    templates: Iterable[KnowledgeTemplate],
) -> tuple[KnowledgeTemplate, ...]:
    """Fusionne les exemples compatibles d'un même prédicat.

    Deux exemples sont fusionnés lorsqu'ils appellent le même outil avec les
    mêmes arguments et le même type de slot. Les positives et négatives sont
    mises en commun ; un négatif porté par un exemple protège donc tout le
    gabarit fusionné. L'identifiant du premier exemple est conservé pour
    l'audit, et ``merged_from`` garde la trace des sources.
    """
    merged: list[KnowledgeTemplate] = []
    positions: dict[_MergeKey, int] = {}
    for template in templates:
        key = _merge_key(template)
        position = positions.get(key)
        if position is None:
            positions[key] = len(merged)
            merged.append(template)
            continue
        current = merged[position]
        patterns = tuple(
            dict.fromkeys(current.patterns + template.patterns)
        )
        negatives = tuple(
            dict.fromkeys(current.negatives + template.negatives)
        )
        sources = current.merged_from or (current.id,)
        merged[position] = replace(
            current,
            patterns=patterns,
            negatives=negatives,
            description=current.description or template.description,
            merged_from=tuple(dict.fromkeys(sources + (template.id,))),
        )
    return tuple(merged)


def load_knowledge_templates(
    path: str | Path | None = None,
) -> tuple[KnowledgeTemplate, ...]:
    target = Path(path) if path is not None else _DEFAULT_PATH
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except Exception:
        return ()
    rows = payload.get("templates") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        return ()
    aliases = _normalize_aliases(
        payload.get("aliases") if isinstance(payload, dict) else None
    )
    templates = [
        template
        for row in rows
        if (template := _template_from_dict(row, aliases)) is not None
    ]
    return _merge_templates(templates)


def match_knowledge_templates(
    text: str,
    templates: Iterable[KnowledgeTemplate],
) -> list[KnowledgeTemplateMatch]:
    matches: list[KnowledgeTemplateMatch] = []
    for template in templates:
        match = template.match(text)
        if match is not None:
            matches.append(match)
    return matches
