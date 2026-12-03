#!/usr/bin/env python3
"""Run the recovered POC against a Kaggle-local OpenAI-compatible server.

All LLM inference happens on Kaggle. This script only consumes an endpoint.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
CODE = Path(__file__).resolve().parents[1] / "code"
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(CODE))

from context import build_document  # noqa: E402
from factbase import save_document  # noqa: E402
from llm_extract import extract_document  # noqa: E402
from wikipedia_fetch import fetch_wikipedia  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("subject", nargs="?", default="Paris")
    parser.add_argument("--max-sections", type=int, default=12)
    parser.add_argument("--refresh-source", action="store_true")
    args = parser.parse_args()

    base_url = os.environ.get("POC_BASE_URL", "http://127.0.0.1:8080/v1")
    model = os.environ.get("POC_MODEL", "local-model")
    print(f"endpoint: {base_url}")
    print(f"model: {model}")

    source = fetch_wikipedia(args.subject, refresh=args.refresh_source)
    document = build_document(source["text"], title=source["title"], revid=source["revid"])
    facts, relations, contracts = extract_document(
        document,
        source,
        max_sections=args.max_sections,
    )
    bundle = save_document(
        document_id=source["document_id"],
        subject=source["subject"],
        title=source["title"],
        language=source["language"],
        revid=source["revid"],
        facts=facts,
        relations=relations,
        contracts=contracts,
        source_file=source["source_file"],
        metadata_extra={"source_url": source.get("source_url")},
    )
    registry = CODE / "schema_registry.json"
    if registry.exists():
        shutil.copy2(registry, CODE / "factbase" / "schema_registry.json")
    print(
        f"document={bundle.document_id} facts={len(bundle.facts)} "
        f"relations={len(bundle.relations)} contracts={len(bundle.contracts)}"
    )
    print(f"path={bundle.path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
