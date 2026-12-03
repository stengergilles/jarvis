from __future__ import annotations

import re
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
from html import unescape
from typing import Any, Callable

from .net import urlopen
from .text import clean_subject, normalize_text

_NEWS_GENERAL_RE = re.compile(
    r"^(?:lis|lit|donne|montre|affiche|resume)\s+(?:moi\s+)?"
    r"(?:les\s+|des\s+|la\s+)?(?:news|actualites?|actus|infos?|nouvelles)\b"
)
_NEWS_QUESTION_RE = re.compile(
    r"^(?:quels?|quelles?)\s+sont\s+(?:les\s+)?"
    r"(?:news|actualites?|actus|infos?|nouvelles)\b"
)
_NEWS_BARE_RE = re.compile(
    r"^(?:(?:tu as|t as|avez vous)\s+)?(?:les\s+|des\s+)?"
    r"(?:news|actualites?|actus|infos?|nouvelles)"
    r"(?:\s+(?:du jour|d aujourd hui))?$"
)
_CURRENT_EVENT_RE = re.compile(
    r"\b(?:actualites?|actus|news|infos?|greve|manifestation|conflit|election|scrutin|sommet|"
    r"match|tournoi|festival|ouragan|seisme|incendie|attentat|"
    r"guerre|negociation|accord|reforme|budget|censure|motion|"
    r"resultat|score|meteo|trafic)\b"
)
_BARE_DATE_RE = re.compile(
    r"\b\d{1,2}\s+(?:janvier|fevrier|mars|avril|mai|juin|juillet|"
    r"aout|septembre|octobre|novembre|decembre)\b"
)
_YEAR_RE = re.compile(r"\b\d{4}\b")
_NEWS_SUBJECT_PATTERNS = (
    re.compile(
        r"^(?:lis|lit|donne|montre|affiche|resume)\s+(?:moi\s+)?"
        r"(?:les\s+|des\s+|la\s+)?(?:news|actualites?|actus|infos?|nouvelles)\s+"
        r"(?:sur|de|du|des|pour)\s+(?P<subject>.+)$"
    ),
    re.compile(r"^(?:ou en est|ou en sont)\s+(?P<subject>.+)$"),
    re.compile(
        r"^(?:fais\s+)?(?:le\s+)?point\s+sur\s+(?P<subject>.+)$"
    ),
    re.compile(
        r"^(?:resume|fais\s+un\s+resume\s+de)\s+"
        r"(?:l\s+)?actualite\s+(?:de|du|des|sur|pour)\s+(?P<subject>.+)$"
    ),
    re.compile(
        r"^(?:les\s+)?(?:dernieres?|derniers?)\s+"
        r"(?:news|infos?|actualites?|actus|nouvelles)\s+"
        r"(?:sur|de|du|des|pour)\s+(?P<subject>.+)$"
    ),
    re.compile(
        r"^(?:des|tu\s+as\s+des)\s+nouvelles\s+de\s+(?P<subject>.+)$"
    ),
    re.compile(
        r"^(?:news|actualites?|actus)\s+(?:sur|de|du|des|pour)\s+"
        r"(?P<subject>.+)$"
    ),
)
_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")
_NEWS_DEVICE_RE = re.compile(
    r"\b(?:batterie|battery|wifi|wi fi|reseau|connexion|sms|appel|"
    r"torche|localisation|position|fichier|dossier|contact|contacts|"
    r"agenda|calendrier|volume|notification)\b"
)


@dataclass(frozen=True)
class NewsRequest:
    original: str
    subject: str
    key: str


def detect_news_request(text: str) -> NewsRequest | None:
    """Détecte une demande d'actualité explicite.

    Les formes verbales, les questions et les formes nominales nues
    (« actualités », « les infos », « les actus ») sont reconnues. Les
    demandes d'état de l'appareil restent hors de ce domaine.
    """
    original = str(text or "").strip()
    if not original:
        return None
    normalized = normalize_text(original)
    if not normalized:
        return None

    for pattern in _NEWS_SUBJECT_PATTERNS:
        match = pattern.match(normalized)
        if match is None:
            continue
        subject = clean_subject(match.group("subject"))
        subject = subject.strip(" .,!?:;")
        if not subject:
            continue
        if normalized.startswith(("ou en est", "ou en sont")) and _NEWS_DEVICE_RE.search(
            subject
        ):
            # « Où en est la batterie ? » reste une lecture d'état.
            continue
        return NewsRequest(
            original=original,
            subject=subject,
            key=f"news/{normalize_text(subject)}",
        )

    match = _NEWS_GENERAL_RE.match(normalized)
    if match is not None:
        return NewsRequest(
            original=original,
            subject="",
            key="news/general",
        )
    if _NEWS_BARE_RE.match(normalized):
        return NewsRequest(
            original=original,
            subject="",
            key="news/general",
        )
    if _NEWS_QUESTION_RE.match(normalized):
        return NewsRequest(
            original=original,
            subject="",
            key="news/general",
        )
    if (
        _CURRENT_EVENT_RE.search(normalized)
        and _BARE_DATE_RE.search(normalized)
        and not _YEAR_RE.search(normalized)
    ):
        # « grève du 5 novembre » : sujet d'actualité daté, sans année
        # historique. La recherche reste générique et en lecture seule.
        subject = normalized.strip(" .,!?:;")
        return NewsRequest(
            original=original,
            subject=subject,
            key=f"news/{subject}",
        )
    return None


@dataclass(frozen=True)
class NewsItem:
    title: str
    source: str
    url: str
    published_at: str
    snippet: str = ""
    published_ts: float = 0.0


@dataclass(frozen=True)
class NewsAnswer:
    answer: str
    items: tuple[NewsItem, ...]
    source: str = "Actualités"
    source_url: str = ""
    confidence: float = 0.65
    backend: str = ""
    fetched_at: str = ""
    is_live: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "answer": self.answer,
            "source": self.source,
            "source_url": self.source_url,
            "confidence": self.confidence,
            "backend": self.backend,
            "fetched_at": self.fetched_at,
            "is_live": self.is_live,
            "items": [
                {
                    "title": item.title,
                    "source": item.source,
                    "url": item.url,
                    "published_at": item.published_at,
                    "snippet": item.snippet,
                }
                for item in self.items
            ],
        }


def _clean_text(value: Any) -> str:
    text = unescape(str(value or ""))
    text = _TAG_RE.sub(" ", text)
    return _SPACE_RE.sub(" ", text).strip()


def _date_parts(value: Any) -> tuple[str, float]:
    text = str(value or "").strip()
    if not text:
        return "", 0.0
    parsed: datetime | None = None
    try:
        parsed = parsedate_to_datetime(text)
    except (TypeError, ValueError, OverflowError):
        pass
    if parsed is None:
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except (TypeError, ValueError):
            pass
    if parsed is None:
        return text[:10], 0.0
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed.strftime("%d/%m/%Y"), parsed.timestamp()


class NewsService:
    """Recherche d'actualités en lecture seule (DDGS news, puis RSS)."""

    def __init__(
        self,
        cfg: Any,
        *,
        ddgs_factory: Callable[[], Any] | None = None,
        fetcher: Callable[[str, float], tuple[bytes, str, str]] | None = None,
    ) -> None:
        self.cfg = cfg
        self.limit = max(1, min(20, int(getattr(cfg, "news_limit", 5))))
        self.timeout = float(getattr(cfg, "news_timeout", 8.0))
        self.max_age_hours = max(
            0, int(getattr(cfg, "news_max_age_hours", 72))
        )
        self.max_per_source = max(
            1, int(getattr(cfg, "news_max_per_source", 2))
        )
        self.user_agent = str(
            getattr(cfg, "news_user_agent", "Jarvis/0.2.75")
        )
        self._ddgs_factory = ddgs_factory
        self._fetcher = fetcher

    @property
    def enabled(self) -> bool:
        return bool(getattr(self.cfg, "news_enabled", True))

    def search(self, subject: str = "") -> NewsAnswer | None:
        if not self.enabled:
            return None
        clean_subject = str(subject or "").strip()
        backend = ""
        if clean_subject:
            # Trier/filtrer DDGS avant de décider du repli : des résultats
            # trop anciens ne doivent pas empêcher les flux RSS frais d'être
            # utilisés.
            items = self._select(self._ddgs_news(clean_subject))
            if items:
                backend = "ddgs"
            else:
                items = self._select(self._rss_news(clean_subject))
                backend = "rss" if items else ""
        else:
            # Pour « lis les news », les flux RSS donnent un classement plus
            # frais que la requête générique « actualités France » de DDGS.
            items = self._select(self._rss_news(""))
            if items:
                backend = "rss"
            else:
                items = self._select(self._ddgs_news("actualités France"))
                backend = "ddgs" if items else ""
        if not items:
            return None
        answer = self.format_items(items, subject=subject)
        if not answer:
            return None
        return NewsAnswer(
            answer=answer,
            items=tuple(items),
            source_url=items[0].url,
            backend=backend,
            fetched_at=datetime.now().astimezone().isoformat(
                timespec="seconds"
            ),
            is_live=True,
        )

    def _ddgs_news(self, query: str) -> list[NewsItem]:
        factory = self._ddgs_factory
        if factory is None:
            try:
                from ddgs import DDGS  # type: ignore[import-not-found]

                factory = DDGS
            except Exception:
                return []
        try:
            client = factory()
            rows = client.news(
                query,
                region="fr-fr",
                safesearch="moderate",
                timelimit=str(getattr(self.cfg, "news_timelimit", "w")),
                max_results=self.limit,
            )
        except Exception:
            return []
        items: list[NewsItem] = []
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            title = _clean_text(row.get("title"))
            url = str(row.get("url") or row.get("href") or "").strip()
            if not title or not url:
                continue
            published_at, published_ts = _date_parts(row.get("date"))
            items.append(
                NewsItem(
                    title=title,
                    source=_clean_text(row.get("source")) or "web",
                    url=url,
                    published_at=published_at,
                    snippet=_clean_text(row.get("body"))[:240],
                    published_ts=published_ts,
                )
            )
        return items

    def _rss_news(self, subject: str) -> list[NewsItem]:
        feeds = tuple(getattr(self.cfg, "news_rss_feeds", ()) or ())
        if not feeds:
            return []
        subject_tokens = {
            token
            for token in normalize_text(subject).split()
            if len(token) >= 3
        }
        items: list[NewsItem] = []
        for feed in feeds:
            try:
                payload = self._fetch(feed)
                root = ET.fromstring(payload)
            except Exception:
                continue
            source = re.sub(r"^www\.", "", feed.split("/")[2])
            for node in root.findall(".//item"):
                title = _clean_text(_child_text(node, "title"))
                link = _clean_text(_child_text(node, "link"))
                description = _clean_text(_child_text(node, "description"))
                published, published_ts = _date_parts(
                    _child_text(node, "pubDate")
                )
                if not title or not link:
                    continue
                if subject_tokens:
                    haystack = normalize_text(f"{title} {description}")
                    if not subject_tokens.issubset(set(haystack.split())):
                        continue
                items.append(
                    NewsItem(
                        title=title,
                        source=source,
                        url=link,
                        published_at=published,
                        snippet=description[:240],
                        published_ts=published_ts,
                    )
                )
        return items

    def _fetch(self, url: str) -> bytes:
        if self._fetcher is not None:
            payload, _content_type, _final_url = self._fetcher(url, self.timeout)
            return payload
        request = urllib.request.Request(
            url,
            headers={"User-Agent": self.user_agent},
        )
        with urlopen(request, timeout=self.timeout) as response:
            return response.read()

    @staticmethod
    def _deduplicate(items: list[NewsItem]) -> list[NewsItem]:
        seen: set[str] = set()
        unique: list[NewsItem] = []
        for item in items:
            key = item.url.split("#", 1)[0].strip().lower()
            if not key or key in seen:
                continue
            seen.add(key)
            unique.append(item)
        return unique

    @staticmethod
    def _source_key(source: str) -> str:
        text = normalize_text(source)
        return text.split(" via ", 1)[0].strip() or "web"

    @staticmethod
    def _title_key(title: str) -> str:
        return normalize_text(title)

    def _select(self, items: list[NewsItem]) -> list[NewsItem]:
        unique = self._deduplicate(items)
        now = datetime.now().astimezone().timestamp()
        if self.max_age_hours > 0:
            cutoff = now - self.max_age_hours * 3600
            unique = [
                item
                for item in unique
                if item.published_ts <= 0 or item.published_ts >= cutoff
            ]
        unique.sort(
            key=lambda item: (item.published_ts, item.published_at),
            reverse=True,
        )

        distinct: list[NewsItem] = []
        for item in unique:
            title = self._title_key(item.title)
            if any(
                SequenceMatcher(None, title, self._title_key(other.title)).ratio()
                >= 0.92
                for other in distinct
            ):
                continue
            distinct.append(item)

        selected: list[NewsItem] = []
        per_source: dict[str, int] = {}
        for item in distinct:
            source = self._source_key(item.source)
            if per_source.get(source, 0) >= self.max_per_source:
                continue
            selected.append(item)
            per_source[source] = per_source.get(source, 0) + 1
            if len(selected) >= self.limit:
                break
        return selected

    @staticmethod
    def format_items(items: list[NewsItem], *, subject: str = "") -> str:
        if not items:
            return ""
        today = datetime.now().astimezone().strftime("%d/%m/%Y")
        title = f"Actualités · {today}"
        if subject:
            title += f" · {subject}"
        lines = [title, ""]
        for index, item in enumerate(items, start=1):
            meta = item.source
            if item.published_at:
                meta += f" · {item.published_at}"
            lines.append(f"{index}. {item.title} — {meta}")
            if item.snippet:
                lines.append(f"   {item.snippet}")
            lines.append(f"   {item.url}")
        return "\n".join(lines).strip()


def _child_text(node: ET.Element, tag: str) -> str:
    child = node.find(tag)
    return child.text if child is not None and child.text else ""
