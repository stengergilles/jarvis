from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

BASE = Path(__file__).resolve().parent
FACTBASE = BASE / "factbase"
DOCUMENTS = FACTBASE / "documents"
CATALOG = FACTBASE / "catalog.json"


def norm(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def slugify(value: str) -> str:
    value = norm(value).lower()
    value = re.sub(r"[^a-z0-9]+", "-", value).strip("-")
    return value or "document"


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def document_dir(document_id: str) -> Path:
    return DOCUMENTS / slugify(document_id)


def load_catalog() -> dict[str, Any]:
    return read_json(CATALOG, {"version": 1, "documents": {}})


def save_catalog(catalog: dict[str, Any]) -> None:
    write_json(CATALOG, catalog)


@dataclass
class DocumentBundle:
    document_id: str
    subject: str
    title: str
    language: str
    revid: int | None
    facts: list[dict[str, Any]] = field(default_factory=list)
    relations: list[dict[str, Any]] = field(default_factory=list)
    contracts: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    path: Path | None = None

    def aliases(self) -> list[str]:
        values = [
            self.subject,
            self.title,
            self.metadata.get("subject_id"),
        ]
        values.extend(self.metadata.get("aliases") or [])
        return [str(value) for value in values if value]


def load_bundle(document_id: str) -> DocumentBundle:
    directory = document_dir(document_id)
    meta = read_json(directory / "document.json", {})
    if not meta:
        raise KeyError(f"unknown document: {document_id}")
    return DocumentBundle(
        document_id=meta.get("document_id") or slugify(document_id),
        subject=meta.get("subject") or document_id,
        title=meta.get("title") or meta.get("subject") or document_id,
        language=meta.get("language") or "en",
        revid=meta.get("revid"),
        facts=read_json(directory / "facts.json", {"facts": []}).get("facts") or [],
        relations=read_json(directory / "relations.json", {"relations": []}).get("relations") or [],
        contracts=read_json(directory / "contracts.json", {"contracts": []}).get("contracts") or [],
        metadata=meta,
        path=directory,
    )


def list_bundles() -> list[DocumentBundle]:
    catalog = load_catalog()
    bundles = []
    for document_id in catalog.get("documents", {}):
        try:
            bundles.append(load_bundle(document_id))
        except KeyError:
            continue
    return bundles


def save_document(
    document_id: str,
    subject: str,
    title: str,
    language: str,
    revid: int | None,
    facts: list[dict[str, Any]],
    relations: list[dict[str, Any]],
    contracts: list[dict[str, Any]],
    *,
    source_file: str | None = None,
    metadata_extra: dict[str, Any] | None = None,
) -> DocumentBundle:
    document_id = slugify(document_id)
    directory = document_dir(document_id)
    namespaced_facts: list[dict[str, Any]] = []
    for index, fact in enumerate(facts, start=1):
        item = dict(fact)
        local_id = str(item.get("local_id") or item.get("id") or f"f{index:03d}")
        if local_id.startswith(f"{document_id}:"):
            local_id = local_id.split(":", 1)[1]
        item["local_id"] = local_id
        item["id"] = f"{document_id}:{local_id}"
        item["document_id"] = document_id
        namespaced_facts.append(item)

    meta = {
        "document_id": document_id,
        "subject": subject,
        "subject_id": (metadata_extra or {}).get("subject_id") or f"subject:{slugify(subject)}",
        "title": title,
        "language": language,
        "revid": revid,
        "source_file": source_file,
        "fact_count": len(namespaced_facts),
        "used_relation_count": len({fact["relation"] for fact in namespaced_facts}),
        "schema_relation_count": len(relations),
        "contract_count": len(contracts),
        **(metadata_extra or {}),
    }
    write_json(directory / "document.json", meta)
    write_json(
        directory / "facts.json",
        {
            "version": 1,
            "document_id": document_id,
            "subject": subject,
            "facts": namespaced_facts,
        },
    )
    write_json(
        directory / "relations.json",
        {
            "version": 1,
            "document_id": document_id,
            "language": language,
            "relations": relations,
        },
    )
    write_json(
        directory / "contracts.json",
        {
            "version": 1,
            "document_id": document_id,
            "language": language,
            "contracts": contracts,
        },
    )

    catalog = load_catalog()
    catalog.setdefault("documents", {})[document_id] = meta
    save_catalog(catalog)
    return DocumentBundle(
        document_id=document_id,
        subject=subject,
        title=title,
        language=language,
        revid=revid,
        facts=namespaced_facts,
        relations=relations,
        contracts=contracts,
        metadata=meta,
        path=directory,
    )


def migrate_paris_v10() -> DocumentBundle:
    facts = read_json(BASE / "facts_claim_context_v10.json", {"facts": []}).get("facts") or []
    relations = read_json(BASE / "relations_claim_context_v10.json", {"relations": []}).get("relations") or []
    contracts = read_json(BASE / "answer_contracts_v10.json", {"contracts": []}).get("contracts") or []
    source = BASE / "wiki_en" / "full" / "article.txt"
    source_dir = document_dir("paris") / "source"
    source_dir.mkdir(parents=True, exist_ok=True)
    (source_dir / "article.txt").write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    write_json(
        source_dir / "article.json",
        {
            "title": "Paris",
            "pageid": None,
            "revid": 1387264909,
            "timestamp": "2026-11-23T05:47:48Z",
            "language": "en",
            "source_url": "https://en.wikipedia.org/wiki/Paris",
        },
    )
    write_json(
        source_dir / "revision.json",
        {"revisions": [{"revid": 1387264909, "timestamp": "2026-11-23T05:47:48Z"}]},
    )
    return save_document(
        document_id="paris",
        subject="Paris",
        title="Paris",
        language="en",
        revid=1387264909,
        facts=facts,
        relations=relations,
        contracts=contracts,
        source_file="factbase/documents/paris/source/article.txt",
        metadata_extra={"aliases": ["Paris"]},
    )
