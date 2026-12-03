from __future__ import annotations

import json
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

BASE = Path(__file__).resolve().parent
WIKI = BASE / "wiki_en" / "full"
CACHE = BASE / "claim_cache"
REPO = Path("/data/data/com.termux/files/home/jarvis")
sys.path.insert(0, str(REPO))

from jarvis.api_llm import OpenAICompatClient  # noqa: E402
from jarvis.config import Config  # noqa: E402

from claim import facts_prompt, normalize_claim_relations, relation_prompt, validate_claim  # noqa: E402
from context import build_document, find_sentence, resolve_subject, sentence_context  # noqa: E402
from extract_compact import MODEL, request_json  # noqa: E402
from fact_merge import merge_facts  # noqa: E402
from schema import slug  # noqa: E402

TARGETS = {"Administration": 3, "Infrastructure": 3}
MAX_CHARS = 3600


def cached_call(client: OpenAICompatClient, name: str, prompt: str, max_tokens: int) -> dict[str, Any]:
    path = CACHE / f"{name}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    last_error: Exception | None = None
    for attempt in range(1, 4):
        try:
            data = request_json(client, prompt, max_tokens)
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            return data
        except Exception as exc:
            last_error = exc
            print(f"  {name}: attempt {attempt} failed: {type(exc).__name__}: {str(exc)[:200]}")
            time.sleep(3)
    raise RuntimeError(f"{name}: {last_error}")


def clean_paragraph(text: str) -> str:
    lines = [line for line in text.splitlines() if not line.strip().startswith("=")]
    return "\n".join(lines).strip()


def chunks(section, max_chars: int) -> list[str]:
    result = []
    current = []
    size = 0
    for paragraph in section.paragraphs:
        text = clean_paragraph(paragraph.text)
        if len(text) < 40:
            continue
        if current and size + len(text) > max_chars:
            result.append("\n\n".join(current))
            current = []
            size = 0
        current.append(text)
        size += len(text)
    if current:
        result.append("\n\n".join(current))
    return result


def main() -> int:
    text = (WIKI / "article.txt").read_text(encoding="utf-8")
    document = build_document(text, revid=1387264909)
    sections = {section.title: section for section in document.sections}
    relations = json.loads((BASE / "relations_claim_context_v3.json").read_text(encoding="utf-8"))["relations"]
    by_name = {item["name"]: item for item in relations}
    facts = [dict(item) for item in json.loads((BASE / "facts_claim_context_v3.json").read_text(encoding="utf-8"))["facts"]]

    key = Path("/data/data/com.termux/files/home/.openrouter_key").read_text(encoding="utf-8").strip()
    cfg = Config(
        llm_provider="openai_compatible",
        llm_base_url="https://openrouter.ai/api/v1",
        llm_model=MODEL,
        llm_api_key=key,
        llm_timeout=150,
        memory_enabled=False,
        remote_llm_enabled=False,
        file_roots=["/tmp"],
        audit_log=str(BASE / "fill-audit.log"),
        history_file=str(BASE / "fill-history"),
        slot_dir=str(BASE / "fill-slots"),
    )
    client = OpenAICompatClient(cfg)

    # Merge cached Infrastructure schema.
    infra_schema_path = CACHE / "section-schema-infrastructure.json"
    if infra_schema_path.exists():
        for relation in normalize_claim_relations(json.loads(infra_schema_path.read_text()).get("relations")):
            by_name.setdefault(relation["name"], relation)

    # Discover an Administration schema once.
    admin_section = sections.get("Administration")
    if admin_section:
        admin_text = "\n\n".join(clean_paragraph(p.text) for p in admin_section.paragraphs if clean_paragraph(p.text))
        try:
            admin_raw = cached_call(client, "section-schema-administration", relation_prompt(admin_text, max_relations=4), 900)
            for relation in normalize_claim_relations(admin_raw.get("relations")):
                by_name.setdefault(relation["name"], relation)
        except Exception as exc:
            print(f"administration schema failed: {exc}")

    all_relations = list(by_name.values())
    section_log = []
    rejected = []
    for title, max_chunks in TARGETS.items():
        section = sections.get(title)
        if not section:
            continue
        section_chunks = chunks(section, MAX_CHARS)[:max_chunks]
        print(f"{title}: {len(section_chunks)} chunks")
        accepted_section = 0
        for index, chunk in enumerate(section_chunks, start=1):
            try:
                raw = cached_call(client, f"chunk-{slug(title)}-{index}", facts_prompt(chunk, all_relations, title), 2200)
            except Exception as exc:
                section_log.append({"section": title, "chunk": index, "status": "failed", "error": str(exc)[:200]})
                continue
            accepted = 0
            for item in raw.get("facts", []):
                if not isinstance(item, dict):
                    continue
                claim, errors = validate_claim(item, chunk, all_relations, subject="Paris", section_id=title)
                if claim is None:
                    rejected.append({"section": title, "chunk": index, "item": item, "errors": errors})
                    continue
                sentence = find_sentence(document, claim["source"]["quote"])
                if sentence:
                    resolved = resolve_subject(sentence.text, sentence.previous_text)
                    claim["context"] = sentence_context(document, sentence)
                    claim["subject_source"] = resolved["subject_source"]
                    claim["antecedent_quote"] = resolved["antecedent"]
                else:
                    claim["context"] = {"document": "Paris", "section": title}
                    claim["subject_source"] = "explicit"
                claim["id"] = f"f{len(facts) + 1:03d}"
                facts.append(claim)
                accepted += 1
                accepted_section += 1
            section_log.append({"section": title, "chunk": index, "status": "ok", "claims": accepted, "raw": len(raw.get("facts", []))})

    merged, merge_report = merge_facts(facts)
    for index, fact in enumerate(merged, start=1):
        fact["id"] = f"f{index:03d}"
    used = {fact["relation"] for fact in merged}
    clean_relations = [item for item in all_relations if item["name"] in used]
    (BASE / "facts_claim_context_v4.json").write_text(
        json.dumps({"version": 1, "language": "en", "article": "Paris", "revid": 1387264909, "facts": merged}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (BASE / "relations_claim_context_v4.json").write_text(
        json.dumps({"version": 1, "language": "en", "article": "Paris", "revid": 1387264909, "relations": clean_relations}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    report = {
        "sections": section_log,
        "input_claims": len(facts),
        "new_claims": len(facts) - len(json.loads((BASE / "facts_claim_context_v3.json").read_text())["facts"]),
        "final_claims": len(merged),
        "rejected_count": len(rejected),
        "rejected_errors": dict(Counter(error for item in rejected for error in item["errors"])),
        "relation_count": len(clean_relations),
        "relations": [item["name"] for item in clean_relations],
        "fact_merge": merge_report,
    }
    (BASE / "report_fill_remaining.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (BASE / "claims_rejected_remaining.json").write_text(json.dumps({"rejected": rejected}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
