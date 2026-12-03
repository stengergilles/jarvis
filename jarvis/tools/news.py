from __future__ import annotations

import time
from typing import Any

from ..config import Config
from ..news import NewsService
from ..safety import SAFE
from ..text import normalize_text

_PARAMETERS = {
    "type": "object",
    "properties": {
        "subject": {
            "type": "string",
            "description": (
                "Sujet des actualités. Omettre pour les titres généraux."
            ),
        },
    },
    "additionalProperties": False,
}


class NewsTool:
    """Outil d'actualités en lecture seule, avec cache TTL interne."""

    name = "news"
    description = (
        "Recherche les actualités récentes (DDGS news puis flux RSS). "
        "Lecture seule, sans navigation ni action externe."
    )
    parameters = _PARAMETERS
    read_parameters = _PARAMETERS

    def __init__(
        self,
        cfg: Config,
        *,
        service: NewsService | None = None,
    ) -> None:
        self.cfg = cfg
        self.service = service or NewsService(cfg)
        self.ttl_seconds = max(
            0, int(getattr(cfg, "news_ttl_hours", 24)) * 3600
        )
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}

    def risk(self, args: dict[str, Any]) -> tuple[str, str]:
        return SAFE, "lecture d'actualités en ligne"

    def execute(self, args: dict[str, Any]) -> dict[str, Any]:
        subject = str(args.get("subject") or "").strip()
        key = normalize_text(subject) or "general"
        now = time.monotonic()
        cached = self._cache.get(key)
        if (
            self.ttl_seconds > 0
            and cached is not None
            and now - cached[0] < self.ttl_seconds
        ):
            payload = dict(cached[1])
            payload["cached"] = True
            return payload

        try:
            answer = self.service.search(subject)
        except Exception as exc:
            return {
                "error": f"service d'actualités indisponible: {exc}",
                "outcome": "error",
                "is_live": True,
            }
        if answer is None:
            return {
                "error": "Aucune actualité récente trouvée.",
                "outcome": "error",
                "is_live": True,
            }

        payload = answer.as_dict()
        payload["cached"] = False
        payload["outcome"] = "ok"
        if self.ttl_seconds > 0:
            self._cache[key] = (now, dict(payload))
        return payload
