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

SECTION_RE = re.compile(r"(?m)^==(?!=)\s*(.+?)\s*==(?!=)\s*$")
MISSING = ["Administration", "Cityscape", "Economy", "Infrastructure", "In popular culture"]


def split_sections(text: str) -> dict[str, str]:
    matches = list(SECTION_RE.finditer(text))
    result = {}
    for index, match in enumerate(matches):
        title = match.group(1).strip()
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        result[title] = text[start:end].strip()
    return result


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


def main() -> int:
    text = (WIKI / "article.txt").read_text(encoding="utf-8")
    sections = split_sections(text)
    document = build_document(text, revid=1387264909)
    existing_relations = json.loads((BASE / "relations_claim_full.json").read_text(encoding="utf-8"))["relations"]
    existing_facts = json.loads((BASE / "facts_claim_context.json").read_text(encoding="utf-8"))["facts"]
    relations_by_name = {item["name"]: item for item in existing_relations}
    digest = "\n\n".join(
        f"## {title}\n{sections.get(title, '')[:1400]}"
        for title in MISSING
        if sections.get(title)
    )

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
        audit_log=str(BASE / "claim-missing-audit.log"),
        history_file=str(BASE / "claim-missing-history"),
        slot_dir=str(BASE / "claim-missing-slots"),
    )
    client = OpenAICompatClient(cfg)

    try:
        extra_raw = cached_call(client, "relations-missing-extra", relation_prompt(digest, max_relations=6), 1200)
    except Exception as exc:
        print(f"schema expansion failed: {exc}")
        extra_raw = {"relations": []}
    extra_relations = normalize_claim_relations(extra_raw.get("relations"))
    for relation in extra_relations:
        relations_by_name.setdefault(relation["name"], relation)
    relations = list(relations_by_name.values())
    print(f"relations: {len(relations)} (extra {len(extra_relations)})")

    facts = [dict(item) for item in existing_facts]
    rejected = []
    section_log = []
    for title in MISSING:
        body = sections.get(title)
        if not body:
            continue
        section_text = body[:9000]
        print(f"section: {title} ({len(section_text)} chars)")
        try:
            raw = cached_call(client, f"missing-facts-{slug(title)}", facts_prompt(section_text, relations, title), 2400)
        except Exception as exc:
            section_log.append({"section": title, "status": "failed", "error": str(exc)[:200]})
            continue
        accepted = 0
        for item in raw.get("facts", []):
            if not isinstance(item, dict):
                continue
            claim, errors = validate_claim(item, section_text, relations, subject="Paris", section_id=title)
            if claim is None:
                rejected.append({"section": title, "item": item, "errors": errors})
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
        section_log.append({"section": title, "status": "ok", "claims": accepted, "raw": len(raw.get("facts", []))})

    merged, merge_report = merge_facts(facts)
    for index, fact in enumerate(merged, start=1):
        fact["id"] = f"f{index:03d}"
    used = {fact["relation"] for fact in merged}
    clean_relations = [item for item in relations if item["name"] in used]
    (BASE / "facts_claim_context_v2.json").write_text(
        json.dumps({"version": 1, "language": "en", "article": "Paris", "revid": 1387264909, "facts": merged}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (BASE / "relations_claim_context_v2.json").write_text(
        json.dumps({"version": 1, "language": "en", "article": "Paris", "revid": 1387264909, "relations": clean_relations}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (BASE / "claims_rejected_missing.json").write_text(
        json.dumps({"rejected": rejected}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    report = {
        "sections": section_log,
        "existing_claims": len(existing_facts),
        "new_claims": len(facts) - len(existing_facts),
        "final_claims": len(merged),
        "rejected_count": len(rejected),
        "rejected_errors": dict(Counter(error for item in rejected for error in item["errors"])),
        "relation_count": len(clean_relations),
        "relations": [item["name"] for item in clean_relations],
        "fact_merge": merge_report,
    }
    (BASE / "report_claim_missing.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
