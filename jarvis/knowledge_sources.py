#!/usr/bin/env python3
"""Sources structurées pour les faits.

La première source est Wikidata. Elle reste facultative : le résolveur peut
ensuite interroger la recherche web, puis déléguer au LLM. Aucune valeur n'est
inventée ici.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

from .net import urlopen
from .text import normalize_text


_RETRYABLE_HTTP = {429, 500, 502, 503, 504}
_MIN_REQUEST_INTERVAL = 0.5
_REQUEST_LOCK = threading.Lock()
_LAST_REQUEST_AT = 0.0


def _throttle_requests() -> None:
    """Espace les appels Wikidata pour éviter les 429 en rafale."""
    global _LAST_REQUEST_AT
    with _REQUEST_LOCK:
        now = time.monotonic()
        wait = _MIN_REQUEST_INTERVAL - (now - _LAST_REQUEST_AT)
        if wait > 0:
            time.sleep(wait)
        _LAST_REQUEST_AT = time.monotonic()


@dataclass(frozen=True)
class FactCandidate:
    predicate: str
    subject: str
    value: str
    answer: str
    source: str
    source_url: str = ""
    confidence: float = 0.0
    status: str = "sourced"


def _default_fetch_json(url: str, timeout: float) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Jarvis/0.2.75 (faits; usage personnel; "
                "contact: gstenger@server.gillesstenger.fr)"
            ),
            "Accept": "application/json",
        },
    )
    last_error: Exception | None = None
    for attempt in range(2):
        _throttle_requests()
        try:
            with urlopen(request, timeout=timeout) as response:
                payload = response.read()
            data = json.loads(payload.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("réponse JSON invalide")
            return data
        except urllib.error.HTTPError as exc:
            last_error = exc
            if exc.code not in _RETRYABLE_HTTP or attempt > 0:
                raise
            retry_after = 1.0
            if exc.code == 429:
                try:
                    retry_after = float(exc.headers.get("Retry-After", "1"))
                except (TypeError, ValueError):
                    pass
            time.sleep(min(max(retry_after, 0.5), 5.0))
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = exc
            if attempt > 0:
                raise
            time.sleep(0.5)
    if last_error is not None:
        raise last_error
    raise RuntimeError("requête Wikidata impossible")


def _claim_item_id(claim: dict[str, Any]) -> str:
    mainsnak = claim.get("mainsnak")
    if not isinstance(mainsnak, dict):
        return ""
    if str(mainsnak.get("snaktype") or "") != "value":
        return ""
    datavalue = mainsnak.get("datavalue")
    if not isinstance(datavalue, dict):
        return ""
    value = datavalue.get("value")
    if not isinstance(value, dict):
        return ""
    item_id = str(value.get("id") or "").strip()
    if item_id:
        return item_id
    numeric_id = value.get("numeric-id")
    if numeric_id is not None:
        return f"Q{int(numeric_id)}"
    return ""


def _qualifier_values(claim: dict[str, Any], prop: str) -> list[dict[str, Any]]:
    qualifiers = claim.get("qualifiers")
    if not isinstance(qualifiers, dict):
        return []
    values = qualifiers.get(prop)
    if not isinstance(values, list):
        return []
    return [value for value in values if isinstance(value, dict)]


def _claim_has_end(claim: dict[str, Any]) -> bool:
    return bool(_qualifier_values(claim, "P582"))


def _claim_start(claim: dict[str, Any]) -> str:
    for qualifier in _qualifier_values(claim, "P580"):
        datavalue = qualifier.get("datavalue")
        if not isinstance(datavalue, dict):
            continue
        value = datavalue.get("value")
        if not isinstance(value, dict):
            continue
        time_value = str(value.get("time") or "").strip()
        if time_value:
            return time_value
    return ""


class WikidataCapitalSource:
    """Résout ``capital(country)`` via Wikidata (propriété P36)."""

    def __init__(
        self,
        *,
        timeout: float = 8.0,
        fetcher: Callable[[str, float], dict[str, Any]] | None = None,
    ) -> None:
        self.timeout = float(timeout)
        self._fetcher = fetcher or _default_fetch_json
        self._cache: dict[str, FactCandidate] = {}
        self.last_error = ""

    def lookup(self, subject: str) -> FactCandidate | None:
        text = str(subject or "").strip()
        self.last_error = ""
        if not text:
            self.last_error = "sujet vide"
            return None
        cache_key = normalize_text(text)
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached
        try:
            entity = self._search_entity(text)
            if entity is None:
                self.last_error = "entité Wikidata introuvable"
                return None
            entity_id = str(entity.get("id") or "").strip()
            if not entity_id:
                self.last_error = "identifiant Wikidata absent"
                return None
            payload = self._fetch_json(
                self._api_url(
                    {
                        "action": "wbgetentities",
                        "ids": entity_id,
                        "props": "claims|labels",
                        "languages": "fr|en",
                        "format": "json",
                        "origin": "*",
                    }
                )
            )
            row = self._entity_row(payload, entity_id)
            if row is None:
                self.last_error = "entité Wikidata absente"
                return None
            claims = row.get("claims")
            if not isinstance(claims, dict):
                self.last_error = "claims Wikidata absents"
                return None
            capital_claims = claims.get("P36")
            if not isinstance(capital_claims, list):
                self.last_error = "propriété P36 absente"
                return None
            chosen = self._choose_claim(
                [claim for claim in capital_claims if isinstance(claim, dict)]
            )
            if chosen is None:
                self.last_error = "aucune capitale P36 valide"
                return None
            capital_id = _claim_item_id(chosen)
            if not capital_id:
                self.last_error = "capitale sans identifiant"
                return None
            capital_label = self._label_for(capital_id)
            if not capital_label:
                self.last_error = "capitale sans libellé"
                return None
            subject_label = self._label_from_entity(row) or str(
                entity.get("label") or text
            )
            candidate = FactCandidate(
                predicate="capital",
                subject=subject_label,
                value=capital_label,
                answer=f"{subject_label} — capitale : {capital_label}.",
                source="Wikidata",
                source_url=f"https://www.wikidata.org/wiki/{entity_id}",
                confidence=0.99,
                status="verified",
            )
            self._cache[cache_key] = candidate
            return candidate
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            return None

    def _search_entity(self, subject: str) -> dict[str, Any] | None:
        payload = self._fetch_json(
            self._api_url(
                {
                    "action": "wbsearchentities",
                    "search": subject,
                    "language": "fr",
                    "uselang": "fr",
                    "type": "item",
                    "limit": 8,
                    "format": "json",
                    "origin": "*",
                }
            )
        )
        rows = payload.get("search")
        if not isinstance(rows, list):
            return None
        candidates = [row for row in rows if isinstance(row, dict)]
        if not candidates:
            return None
        wanted = normalize_text(subject)
        exact: list[dict[str, Any]] = []
        for row in candidates:
            labels = {
                normalize_text(str(row.get("label") or "")),
                normalize_text(str(row.get("match", {}).get("text") or ""))
                if isinstance(row.get("match"), dict)
                else "",
            }
            if wanted and wanted in labels:
                exact.append(row)
        pool = exact or candidates
        # Un pays est décrit par « pays », « État » ou « nation » dans
        # Wikidata. Ce bonus évite de choisir un homonyme pour les sujets
        # ambigus, sans dépendre d'un classifieur.
        def score(row: dict[str, Any]) -> int:
            description = normalize_text(str(row.get("description") or ""))
            value = 0
            if row in exact:
                value += 10
            for token in ("pays", "etat", "nation", "republique"):
                if token in description.split():
                    value += 3
                    break
            return value

        pool.sort(key=score, reverse=True)
        return pool[0]

    def _fetch_json(self, url: str) -> dict[str, Any]:
        return self._fetcher(url, self.timeout)

    @staticmethod
    def _api_url(params: dict[str, Any]) -> str:
        return (
            "https://www.wikidata.org/w/api.php?"
            + urllib.parse.urlencode(params)
        )

    @staticmethod
    def _entity_row(
        payload: dict[str, Any], entity_id: str
    ) -> dict[str, Any] | None:
        entities = payload.get("entities")
        if not isinstance(entities, dict):
            return None
        row = entities.get(entity_id)
        return row if isinstance(row, dict) else None

    @staticmethod
    def _label_from_entity(row: dict[str, Any]) -> str:
        labels = row.get("labels")
        if not isinstance(labels, dict):
            return ""
        for language in ("fr", "en"):
            entry = labels.get(language)
            if isinstance(entry, dict):
                value = str(entry.get("value") or "").strip()
                if value:
                    return value
        return ""

    def _label_for(self, entity_id: str) -> str:
        payload = self._fetch_json(
            self._api_url(
                {
                    "action": "wbgetentities",
                    "ids": entity_id,
                    "props": "labels",
                    "languages": "fr|en",
                    "format": "json",
                    "origin": "*",
                }
            )
        )
        row = self._entity_row(payload, entity_id)
        if row is None:
            return ""
        return self._label_from_entity(row)

    @staticmethod
    def _choose_claim(claims: list[dict[str, Any]]) -> dict[str, Any] | None:
        if not claims:
            return None
        preferred = [
            claim for claim in claims if str(claim.get("rank") or "") == "preferred"
        ]
        current = [claim for claim in claims if not _claim_has_end(claim)]
        preferred_current = [
            claim for claim in preferred if not _claim_has_end(claim)
        ]
        if preferred_current:
            return preferred_current[0]
        if preferred:
            return preferred[0]
        if current:
            return max(current, key=_claim_start)
        return max(claims, key=_claim_start)
