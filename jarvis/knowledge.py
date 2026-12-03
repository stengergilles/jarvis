#!/usr/bin/env python3
"""Faits atomiques et résolution de connaissances.

Ordre volontairement strict :
1. fait local vérifié ou sourcé ;
2. source structurée (Wikidata) ;
3. recherche web, avec extraction conservatrice ;
4. délégation au LLM, sans fabriquer de valeur.

Le LLM ne crée jamais un fait durable. Une valeur issue d'une recherche reste
``sourced`` et expire ; seule une validation humaine peut la passer
``verified``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from .config import Config
from .facts import FactStore
from .knowledge_sources import FactCandidate, WikidataCapitalSource
from .search import SearchResponse, SearchService
from .text import clean_subject, normalize_text

_SUPPORTED_PREDICATES = {"capital"}
_SEARCH_TTL_SECONDS = 7 * 24 * 3600

_CAPITAL_VALUE_RE = re.compile(
    r"(?i:\bcapitale(?:s)?\s+(?:de|du|des|d['’])\s*)"
    r"(?P<subject>[^.:;!?]{0,90}?)\s+(?:est|:)\s*"
    r"(?P<value>[A-ZÀ-ÖØ-Þ][\wÀ-ÖØ-öø-ÿ'’.-]+"
    r"(?:\s+[A-ZÀ-ÖØ-Þ][\wÀ-ÖØ-öø-ÿ'’.-]+)*)"
)
_CAPITAL_SUBJECT_RE = re.compile(
    r"(?P<value>[A-ZÀ-ÖØ-Þ][\wÀ-ÖØ-öø-ÿ'’.-]+"
    r"(?:\s+[A-ZÀ-ÖØ-Þ][\wÀ-ÖØ-öø-ÿ'’.-]+)*)"
    r"(?i:\s+est\s+la\s+capitale\s+(?:de|du|des|d['’])\s*)"
    r"(?P<subject>[^.:;!?]{0,90})"
)
_LEADING_ARTICLE_RE = re.compile(
    r"^(?:la|le|les|l['’])\s+", re.IGNORECASE
)


@dataclass(frozen=True)
class KnowledgeResult:
    outcome: str
    predicate: str
    subject: str
    value: str = ""
    answer: str = ""
    source: str = ""
    source_url: str = ""
    confidence: float = 0.0
    status: str = ""
    cached: bool = False
    defer_to_llm: bool = False
    error: str = ""
    source_error: str = ""
    search_results: tuple[dict[str, str], ...] = ()
    answers: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "outcome": self.outcome,
            "predicate": self.predicate,
            "subject": self.subject,
            "value": self.value,
            "answer": self.answer,
            "source": self.source,
            "source_url": self.source_url,
            "confidence": self.confidence,
            "status": self.status,
            "cached": self.cached,
            "defer_to_llm": self.defer_to_llm,
        }
        if self.error:
            payload["error"] = self.error
        if self.source_error:
            payload["source_error"] = self.source_error
        if self.search_results:
            payload["search_results"] = list(self.search_results)
        if self.answers:
            payload["answers"] = list(self.answers)
        return payload


class KnowledgeResolver:
    """Résout un prédicat atomique, sans LLM."""

    def __init__(
        self,
        cfg: Config,
        *,
        fact_store: FactStore | None = None,
        capital_source: WikidataCapitalSource | None = None,
        search_service: SearchService | None = None,
    ) -> None:
        self.cfg = cfg
        self.fact_store = fact_store or FactStore(
            getattr(cfg, "facts_file", "~/.jarvis/facts.sqlite3"),
            enabled=bool(getattr(cfg, "knowledge_enabled", True)),
        )
        self.capital_source = capital_source or WikidataCapitalSource(
            timeout=float(getattr(cfg, "knowledge_timeout", 8.0))
        )
        self.search_service = search_service or SearchService(cfg)

    def lookup(self, predicate: str, subject: str) -> KnowledgeResult:
        pred = str(predicate or "").strip().lower() or "capital"
        subject_text = str(subject or "").strip()
        if pred not in _SUPPORTED_PREDICATES:
            return KnowledgeResult(
                outcome="error",
                predicate=pred,
                subject=subject_text,
                error=f"prédicat non pris en charge: {pred}",
            )
        if not subject_text:
            return KnowledgeResult(
                outcome="error",
                predicate=pred,
                subject="",
                error="sujet manquant",
            )

        cached = self.fact_store.lookup(pred, subject_text)
        if cached is not None:
            return self._result_from_fact(cached, cached=True)

        candidate = self._structured_candidate(pred, subject_text)
        if candidate is not None:
            self._store_candidate(candidate, status=candidate.status)
            return KnowledgeResult(
                outcome="ok",
                predicate=pred,
                subject=candidate.subject,
                value=candidate.value,
                answer=candidate.answer,
                source=candidate.source,
                source_url=candidate.source_url,
                confidence=candidate.confidence,
                status=candidate.status,
            )
        structured_error = str(
            getattr(self.capital_source, "last_error", "") or ""
        )

        response = self.search_service.search(
            f"capitale de {subject_text}", max_results=5
        )
        search_results = tuple(item.as_dict() for item in response.results)
        candidate = self._search_candidate(subject_text, response)
        if candidate is not None:
            self._store_candidate(candidate, status="sourced")
            return KnowledgeResult(
                outcome="ok",
                predicate=pred,
                subject=candidate.subject,
                value=candidate.value,
                answer=candidate.answer,
                source=candidate.source,
                source_url=candidate.source_url,
                confidence=candidate.confidence,
                status="sourced",
                source_error=structured_error,
                search_results=search_results,
            )

        search_error = str(getattr(response, "error", "") or "")
        source_errors = [
            item
            for item in (structured_error, search_error)
            if item
        ]
        return KnowledgeResult(
            outcome="missing",
            predicate=pred,
            subject=subject_text,
            defer_to_llm=True,
            source_error=" | ".join(source_errors),
            search_results=search_results,
        )

    def lookup_many(
        self, predicate: str, subjects: Iterable[str]
    ) -> KnowledgeResult:
        pred = str(predicate or "").strip().lower() or "capital"
        ordered: list[str] = []
        seen: set[str] = set()
        for subject in subjects:
            text = str(subject or "").strip()
            key = normalize_text(text)
            if text and key and key not in seen:
                ordered.append(text)
                seen.add(key)
        if not ordered:
            return KnowledgeResult(
                outcome="error",
                predicate=pred,
                subject="",
                error="aucun sujet fourni",
            )
        results = [self.lookup(pred, subject) for subject in ordered]
        answers = tuple(
            result.answer for result in results if result.answer
        )
        found = [result for result in results if result.outcome == "ok"]
        missing = [result for result in results if result.outcome != "ok"]
        if found and not missing:
            outcome = "ok"
        elif found:
            outcome = "partial"
        else:
            outcome = "missing"
        source_errors = list(
            dict.fromkeys(
                result.source_error
                for result in results
                if result.source_error
            )
        )
        return KnowledgeResult(
            outcome=outcome,
            predicate=pred,
            subject=", ".join(ordered),
            answer="\n".join(answers),
            defer_to_llm=bool(missing),
            source_error=" | ".join(source_errors),
            answers=answers,
            search_results=tuple(
                item
                for result in results
                for item in result.search_results
            ),
        )

    def _structured_candidate(
        self, predicate: str, subject: str
    ) -> FactCandidate | None:
        if predicate != "capital":
            return None
        return self.capital_source.lookup(subject)

    def _search_candidate(
        self, subject: str, response: SearchResponse
    ) -> FactCandidate | None:
        wanted = normalize_text(subject)
        for result in response.results:
            for text in (result.snippet, result.title):
                value = self._extract_capital_value(text, wanted=wanted)
                if not value:
                    continue
                normalized = normalize_text(value)
                if not normalized or normalized == wanted:
                    continue
                if normalized in wanted or wanted in normalized:
                    continue
                display = subject.title()
                return FactCandidate(
                    predicate="capital",
                    subject=display,
                    value=value,
                    answer=f"{display} — capitale : {value}.",
                    source=result.source or "recherche web",
                    source_url=result.url,
                    confidence=0.6,
                    status="sourced",
                )
        return None

    @staticmethod
    def _extract_capital_value(text: str, *, wanted: str = "") -> str:
        raw = str(text or "").strip()
        if not raw:
            return ""
        for pattern in (_CAPITAL_VALUE_RE, _CAPITAL_SUBJECT_RE):
            for match in pattern.finditer(raw):
                phrase_subject = match.groupdict().get("subject") or ""
                if wanted and wanted not in normalize_text(phrase_subject):
                    continue
                value = _LEADING_ARTICLE_RE.sub(
                    "", match.group("value")
                ).strip()
                value = value.strip(" .,;:!?()[]\"'«»")
                if not value or len(value) > 60:
                    continue
                low = normalize_text(value)
                if not low or low in {"capitale", "pays", "ville", "etat"}:
                    continue
                return value
        return ""

    def _store_candidate(
        self, candidate: FactCandidate, *, status: str
    ) -> None:
        ttl = None if status == "verified" else _SEARCH_TTL_SECONDS
        self.fact_store.put(
            candidate.predicate,
            candidate.subject,
            candidate.value,
            answer=candidate.answer,
            source=candidate.source,
            source_url=candidate.source_url,
            confidence=candidate.confidence,
            status=status,
            ttl_seconds=ttl,
        )

    @staticmethod
    def _result_from_fact(
        row: dict[str, Any], *, cached: bool
    ) -> KnowledgeResult:
        return KnowledgeResult(
            outcome="ok",
            predicate=str(row.get("predicate") or ""),
            subject=str(row.get("subject") or ""),
            value=str(row.get("value") or ""),
            answer=str(row.get("answer") or row.get("value") or ""),
            source=str(row.get("source") or ""),
            source_url=str(row.get("source_url") or ""),
            confidence=float(row.get("confidence") or 0.0),
            status=str(row.get("status") or ""),
            cached=cached,
        )


class KnowledgeTool:
    """Outil LLM/mémoire pour les faits atomiques."""

    name = "knowledge"
    description = (
        "Consulte les faits vérifiés ou sourcés (Wikidata, recherche web). "
        "Utilise-le pour les connaissances factuelles comme les capitales. "
        "Ne jamais inventer une valeur absente du résultat."
    )
    parameters = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["lookup", "lookup_many"],
                "description": "lookup pour un sujet, lookup_many pour plusieurs.",
            },
            "predicate": {
                "type": "string",
                "enum": ["capital"],
                "description": "Prédicat factuel demandé.",
            },
            "subject": {
                "type": "string",
                "description": "Sujet du fait, par exemple France.",
            },
            "subjects": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Sujets pour action=lookup_many.",
            },
        },
        "additionalProperties": False,
    }
    read_parameters = parameters

    def __init__(
        self,
        cfg: Config,
        *,
        resolver: KnowledgeResolver | None = None,
    ) -> None:
        self.cfg = cfg
        self.resolver = resolver or KnowledgeResolver(cfg)

    def risk(self, args: dict[str, Any]) -> tuple[str, str]:
        from .safety import SAFE

        return SAFE, "lecture de faits sourcés"

    def execute(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action") or "lookup").strip().lower()
        predicate = str(args.get("predicate") or "capital").strip().lower()
        if action == "lookup_many":
            subjects = args.get("subjects")
            if isinstance(subjects, str):
                subjects = [subjects]
            if not isinstance(subjects, list):
                return {
                    "outcome": "error",
                    "error": "subjects doit être une liste",
                }
            result = self.resolver.lookup_many(predicate, subjects)
            return result.as_dict()
        if action != "lookup":
            return {
                "outcome": "error",
                "error": f"action inconnue: {action}",
            }
        subject = str(args.get("subject") or "").strip()
        result = self.resolver.lookup(predicate, subject)
        return result.as_dict()
