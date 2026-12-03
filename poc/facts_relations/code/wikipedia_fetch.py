from __future__ import annotations

import json
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from context import Document, build_document
from factbase import DocumentBundle, document_dir, load_bundle, save_document, slugify, write_json

API = "https://en.wikipedia.org/w/api.php"
USER_AGENT = "facts-relations-poc/0.1 (local research)"


def _get_json(url: str, timeout: int = 60, opener: Callable[..., Any] = urllib.request.urlopen) -> dict[str, Any]:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with opener(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_wikipedia(
    subject: str,
    *,
    language: str = "en",
    refresh: bool = False,
    opener: Callable[..., Any] = urllib.request.urlopen,
) -> dict[str, Any]:
    """Fetch an English Wikipedia article and cache plain text + metadata.

    This function only fetches and parses the source. It does not call an LLM
    and does not create facts.
    """
    document_id = slugify(subject)
    directory = document_dir(document_id)
    source_dir = directory / "source"
    article_path = source_dir / "article.txt"
    meta_path = source_dir / "article.json"
    revision_path = source_dir / "revision.json"
    if article_path.exists() and meta_path.exists() and not refresh:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        text = article_path.read_text(encoding="utf-8")
        return {
            "document_id": document_id,
            "subject": meta.get("title") or subject,
            "title": meta.get("title") or subject,
            "language": language,
            "revid": meta.get("revid"),
            "pageid": meta.get("pageid"),
            "timestamp": meta.get("timestamp"),
            "text": text,
            "source_file": str(article_path.relative_to(Path(__file__).resolve().parent)),
            "source_url": meta.get("source_url"),
            "cached": True,
        }

    params = {
        "action": "query",
        "format": "json",
        "formatversion": "2",
        "redirects": "1",
        "titles": subject,
        "prop": "extracts|revisions",
        "explaintext": "1",
        "exsectionformat": "wiki",
        "rvprop": "ids|timestamp",
        "rvslots": "main",
    }
    url = f"{API}?{urllib.parse.urlencode(params)}"
    payload = _get_json(url, opener=opener)
    pages = payload.get("query", {}).get("pages") or []
    if not pages:
        raise RuntimeError(f"Wikipedia returned no page for {subject!r}")
    page = pages[0]
    if page.get("missing"):
        raise KeyError(f"Wikipedia page not found: {subject}")
    text = page.get("extract") or ""
    if not text.strip():
        raise RuntimeError(f"Wikipedia returned an empty extract for {subject!r}")
    revision = page.get("revisions", [{}])[0]
    meta = {
        "title": page.get("title") or subject,
        "pageid": page.get("pageid"),
        "revid": revision.get("revid"),
        "parentid": revision.get("parentid"),
        "timestamp": revision.get("timestamp"),
        "language": language,
        "source_url": f"https://{language}.wikipedia.org/wiki/{urllib.parse.quote((page.get('title') or subject).replace(' ', '_'))}",
    }
    write_json(meta_path, meta)
    write_json(revision_path, {"revisions": page.get("revisions") or []})
    article_path.parent.mkdir(parents=True, exist_ok=True)
    article_path.write_text(text.rstrip() + "\n", encoding="utf-8")
    return {
        "document_id": document_id,
        "subject": meta["title"],
        "title": meta["title"],
        "language": language,
        "revid": meta["revid"],
        "pageid": meta["pageid"],
        "timestamp": meta["timestamp"],
        "text": text,
        "source_file": str(article_path.relative_to(Path(__file__).resolve().parent)),
        "source_url": meta.get("source_url"),
        "cached": False,
    }


def read_wikipedia(
    subject: str,
    *,
    language: str = "en",
    refresh: bool = False,
    extractor: Callable[[Document, dict[str, Any]], tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]] | None = None,
    opener: Callable[..., Any] = urllib.request.urlopen,
) -> DocumentBundle:
    """Fetch a Wikipedia subject and return its document-scoped fact bundle.

    No LLM is called here. If an extractor is provided it must return
    ``(facts, relations, contracts)``. Without an extractor, an existing fact
    bundle is reused, or an empty bundle is created for later extraction.
    """
    source = fetch_wikipedia(subject, language=language, refresh=refresh, opener=opener)
    document_id = source["document_id"]
    try:
        existing = load_bundle(document_id)
    except KeyError:
        existing = None
    if existing is not None and existing.facts and extractor is None:
        # Never replace an existing fact base merely by refreshing the source.
        return existing

    document = build_document(source["text"], title=source["title"], revid=source["revid"])
    facts: list[dict[str, Any]] = []
    relations: list[dict[str, Any]] = []
    contracts: list[dict[str, Any]] = []
    if extractor is not None:
        facts, relations, contracts = extractor(document, source)
    elif existing is not None:
        facts = existing.facts
        relations = existing.relations
        contracts = existing.contracts
    return save_document(
        document_id=document_id,
        subject=source["subject"],
        title=source["title"],
        language=source["language"],
        revid=source["revid"],
        facts=facts,
        relations=relations,
        contracts=contracts,
        source_file=source["source_file"],
        metadata_extra={
            "pageid": source.get("pageid"),
            "timestamp": source.get("timestamp"),
            "aliases": [source["subject"], source["title"]],
        },
    )


def main() -> int:
    import sys

    subject = " ".join(sys.argv[1:]).strip() or "Lyon"
    bundle = read_wikipedia(subject)
    print(
        json.dumps(
            {
                "document_id": bundle.document_id,
                "subject": bundle.subject,
                "revid": bundle.revid,
                "facts": len(bundle.facts),
                "relations": len(bundle.relations),
                "contracts": len(bundle.contracts),
                "path": str(bundle.path),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
