#!/usr/bin/env python3
"""Recherche web en lecture seule via DDGS.

La recherche est une source dynamique : ses résultats ne sont jamais stockés
comme faits durables. Un cache TTL court évite seulement de répéter la même
requête dans une session.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable

from .config import Config
from .text import normalize_text


@dataclass(frozen=True)
class SearchResult:
    title: str
    url: str
    snippet: str = ""
    source: str = "web"

    def as_dict(self) -> dict[str, str]:
        return {
            "title": self.title,
            "url": self.url,
            "snippet": self.snippet,
            "source": self.source,
        }


@dataclass(frozen=True)
class SearchResponse:
    query: str
    results: tuple[SearchResult, ...] = ()
    backend: str = "ddgs"
    cached: bool = False
    error: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "results": [item.as_dict() for item in self.results],
            "backend": self.backend,
            "cached": self.cached,
            "error": self.error,
        }


class SearchService:
    """DDGS avec cache mémoire et déduplication par URL."""

    def __init__(
        self,
        cfg: Config,
        *,
        ddgs_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.cfg = cfg
        self.max_results = max(
            1, min(10, int(getattr(cfg, "search_max_results", 5)))
        )
        self.timeout = float(getattr(cfg, "search_timeout", 8.0))
        self.region = str(getattr(cfg, "search_region", "fr-fr") or "fr-fr")
        self.safesearch = str(
            getattr(cfg, "search_safesearch", "moderate") or "moderate"
        )
        self.ttl_seconds = max(
            0, int(getattr(cfg, "search_ttl_seconds", 3600))
        )
        self._ddgs_factory = ddgs_factory
        self._cache: dict[str, tuple[float, SearchResponse]] = {}

    @property
    def enabled(self) -> bool:
        return bool(getattr(self.cfg, "search_enabled", True))

    def search(
        self,
        query: str,
        *,
        max_results: int | None = None,
        timelimit: str = "",
    ) -> SearchResponse:
        text = str(query or "").strip()
        if not text:
            return SearchResponse(
                query="",
                error="requête de recherche vide",
            )
        if not self.enabled:
            return SearchResponse(
                query=text,
                error="recherche web désactivée",
            )
        limit = max(
            1,
            min(
                10,
                int(max_results if max_results is not None else self.max_results),
            ),
        )
        time_limit = str(timelimit or "").strip().lower()
        if time_limit not in {"", "d", "w", "m", "y"}:
            time_limit = ""
        key = "|".join(
            (
                normalize_text(text),
                str(limit),
                time_limit,
                self.region,
                self.safesearch,
            )
        )
        now = time.monotonic()
        cached = self._cache.get(key)
        if (
            self.ttl_seconds > 0
            and cached is not None
            and now - cached[0] < self.ttl_seconds
        ):
            payload = cached[1]
            return SearchResponse(
                query=payload.query,
                results=payload.results,
                backend=payload.backend,
                cached=True,
                error=payload.error,
            )

        rows = self._fetch_ddgs(text, limit=limit, timelimit=time_limit)
        if rows is None:
            response = SearchResponse(
                query=text,
                error="DDGS indisponible",
            )
        else:
            results = self._normalize_rows(rows, limit=limit)
            response = SearchResponse(query=text, results=tuple(results))
            if not results:
                response = SearchResponse(
                    query=text,
                    results=(),
                    error="aucun résultat",
                )
        if self.ttl_seconds > 0:
            self._cache[key] = (now, response)
        return response

    def _fetch_ddgs(
        self,
        query: str,
        *,
        limit: int,
        timelimit: str,
    ) -> list[Any] | None:
        factory = self._ddgs_factory
        if factory is None:
            try:
                from ddgs import DDGS  # type: ignore[import-not-found]

                factory = DDGS
            except Exception:
                return None
        for attempt in range(2):
            try:
                client = factory()
                kwargs: dict[str, Any] = {
                    "region": self.region,
                    "safesearch": self.safesearch,
                    "max_results": limit,
                }
                if timelimit:
                    kwargs["timelimit"] = timelimit
                rows = client.text(query, **kwargs)
                return list(rows or [])
            except Exception:
                if attempt == 0:
                    time.sleep(0.4)
        return None

    @staticmethod
    def _normalize_rows(rows: list[Any], *, limit: int) -> list[SearchResult]:
        results: list[SearchResult] = []
        seen: set[str] = set()
        seen_titles: set[str] = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            title = str(row.get("title") or "").strip()
            url = str(
                row.get("href") or row.get("url") or row.get("link") or ""
            ).strip()
            if not title or not url:
                continue
            key = url.split("#", 1)[0].strip().lower()
            if not key or key in seen:
                continue
            title_key = normalize_text(title)
            if title_key and title_key in seen_titles:
                continue
            seen.add(key)
            if title_key:
                seen_titles.add(title_key)
            snippet = str(
                row.get("body")
                or row.get("snippet")
                or row.get("description")
                or ""
            ).strip()
            source = str(row.get("source") or "web").strip() or "web"
            results.append(
                SearchResult(
                    title=title,
                    url=url,
                    snippet=snippet[:500],
                    source=source,
                )
            )
            if len(results) >= limit:
                break
        return results
