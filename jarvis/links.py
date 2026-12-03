from __future__ import annotations

import re
from dataclasses import dataclass
from ipaddress import ip_address
from urllib.parse import urlsplit

_URL_RE = re.compile(r"https?://[^\s<>()\[\]\"']+", re.IGNORECASE)
_TRAILING = ".,;:!?)]}»\"'"


@dataclass(frozen=True)
class SourceLink:
    label: str
    title: str
    url: str


def _host(url: str) -> str:
    host = urlsplit(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def _is_local_url(url: str) -> bool:
    """Vrai pour les URLs de loopback/unspecified, pas pour une source web."""
    host = (urlsplit(url).hostname or "").strip().lower().rstrip(".")
    if not host:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        address = ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address.is_unspecified


def extract_source_links(
    text: str, *, limit: int = 6
) -> list[SourceLink]:
    """Extrait les URLs et, si possible, le titre et la source associés.

    Le format news est :
        1. Titre — Source · date
           extrait
           https://…
    Pour les autres réponses, seul le domaine est conservé comme libellé.
    """
    links: list[SourceLink] = []
    seen: set[str] = set()
    current_title = ""
    current_source = ""
    for raw_line in str(text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        numbered = re.match(r"^\d+\.\s+(.+)$", line)
        if numbered and " — " in numbered.group(1):
            title, source = numbered.group(1).split(" — ", 1)
            current_title = title.strip()
            current_source = source.split(" · ", 1)[0].strip()
            continue
        url_match = _URL_RE.search(line)
        if url_match is None:
            continue
        url = url_match.group(0).rstrip(_TRAILING)
        if not url:
            continue
        if _is_local_url(url):
            current_title = ""
            current_source = ""
            continue
        key = url.split("#", 1)[0].lower()
        if key in seen:
            continue
        seen.add(key)
        links.append(
            SourceLink(
                label=current_source or _host(url) or url,
                title=current_title,
                url=url,
            )
        )
        current_title = ""
        current_source = ""
        if len(links) >= limit:
            break
    return links


def extract_http_links(
    text: str, *, limit: int = 6
) -> list[tuple[str, str]]:
    """Retourne des couples (libellé, URL) uniques et http(s) uniquement."""
    seen: set[str] = set()
    links: list[tuple[str, str]] = []
    for match in _URL_RE.findall(str(text or "")):
        url = match.rstrip(_TRAILING)
        if not url:
            continue
        key = url.split("#", 1)[0].lower()
        if key in seen:
            continue
        seen.add(key)
        host = _host(url)
        links.append((host or url, url))
        if len(links) >= limit:
            break
    return links


def open_external_url(url: str) -> bool:
    """Ouvre une URL http(s) dans le navigateur Android ou desktop."""
    if not re.match(r"^https?://", str(url or ""), re.IGNORECASE):
        return False
    try:  # pragma: no cover - dépend de l'APK
        from android import mActivity  # type: ignore
        from jnius import autoclass  # type: ignore

        Intent = autoclass("android.content.Intent")
        Uri = autoclass("android.net.Uri")
        intent = Intent(Intent.ACTION_VIEW, Uri.parse(url))
        mActivity.startActivity(intent)
        return True
    except Exception:
        pass
    try:  # pragma: no cover - desktop
        import webbrowser

        return bool(webbrowser.open(url))
    except Exception:
        return False
