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
CACHE.mkdir(parents=True, exist_ok=True)
REPO = Path("/data/data/com.termux/files/home/jarvis")
sys.path.insert(0, str(REPO))

from jarvis.api_llm import OpenAICompatClient  # noqa: E402
from jarvis.config import Config  # noqa: E402

from claim import facts_prompt, normalize_claim_relations, relation_prompt, validate_claim  # noqa: E402
from extract_compact import MODEL, request_json  # noqa: E402
from fact_merge import merge_facts  # noqa: E402
from schema import slug  # noqa: E402

SECTION_RE = re.compile(r"(?m)^==(?!=)\s*(.+?)\s*==(?!=)\s*$")
SELECTED = [
    "Introduction",
    "History",
    "Geography",
    "Administration",
    "Demographics",
    "Culture",
    "Infrastructure",
]


def split_sections(text: str) -> tuple[str, dict[str, str]]:
    matches = list(SECTION_RE.finditer(text))
    lead = text[: matches[0].start()].strip() if matches else text.strip()
    sections = {}
    for index, match in enumerate(matches):
        title = match.group(1).strip()
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        sections[title] = text[start:end].strip()
    return lead, sections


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


def verify_claims(claims: list[dict[str, Any]], relations: list[dict[str, Any]], sections: list[str]) -> dict[str, Any]:
    by_name = {relation["name"]: relation for relation in relations}
    warnings = []
    for claim in claims:
        relation = by_name.get(claim["relation"])
        if relation is None:
            warnings.append({"fact": claim["id"], "type": "unknown_relation"})
            continue
        if not claim.get("source", {}).get("quote_found"):
            warnings.append({"fact": claim["id"], "type": "quote_not_found"})
        if claim.get("source", {}).get("section_id") not in sections:
            warnings.append({"fact": claim["id"], "type": "invalid_section"})
        value_type = relation.get("value_type")
        if value_type == "integer" and not isinstance(claim.get("value"), int):
            warnings.append({"fact": claim["id"], "type": "value_type"})
        elif value_type == "number" and not isinstance(claim.get("value"), (int, float)):
            warnings.append({"fact": claim["id"], "type": "value_type"})
        elif value_type == "list" and not isinstance(claim.get("value"), list):
            warnings.append({"fact": claim["id"], "type": "value_type"})
    return {"claim_count": len(claims), "relation_count": len(relations), "warning_count": len(warnings), "warnings": warnings}


def main() -> int:
    text = (WIKI / "article.txt").read_text(encoding="utf-8")
    lead, sections = split_sections(text)
    selected = [("Introduction", lead)] + [
        (title, sections[title]) for title in SELECTED if title != "Introduction" and title in sections
    ]
    digest = lead[:4000]
    for title, body in selected:
        digest += f"\n\n## {title}\n{body[:900]}"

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
        audit_log=str(BASE / "claim-audit.log"),
        history_file=str(BASE / "claim-history"),
        slot_dir=str(BASE / "claim-slots"),
    )
    client = OpenAICompatClient(cfg)

    relations_raw = cached_call(client, "relations", relation_prompt(digest, max_relations=15), 1800)
    relations = normalize_claim_relations(relations_raw.get("relations"))
    print(f"claim relations: {len(relations)}")

    claims: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    section_log = []
    for title, body in selected:
        section_text = body[:9000]
        print(f"section: {title} ({len(section_text)} chars)")
        try:
            raw = cached_call(client, f"facts-{slug(title)}", facts_prompt(section_text, relations, title), 2400)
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
            claim["id"] = f"f{len(claims) + 1:03d}"
            claims.append(claim)
            accepted += 1
        section_log.append({"section": title, "status": "ok", "claims": accepted, "raw": len(raw.get("facts", []))})

    merged_claims, merge_report = merge_facts(claims)
    for index, claim in enumerate(merged_claims, start=1):
        claim["id"] = f"f{index:03d}"
    verification = verify_claims(merged_claims, relations, [title for title, _ in selected])
    rejected_counts = Counter(error for item in rejected for error in item["errors"])

    (BASE / "relations_claim.json").write_text(
        json.dumps({"version": 1, "language": "en", "article": "Paris", "revid": 1387264909, "relations": relations}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (BASE / "facts_claim.json").write_text(
        json.dumps({"version": 1, "language": "en", "article": "Paris", "revid": 1387264909, "facts": merged_claims}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (BASE / "claims_rejected.json").write_text(
        json.dumps({"version": 1, "rejected": rejected}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    report = {
        "language": "en",
        "relation_count": len(relations),
        "raw_claim_count": len(claims),
        "clean_claim_count": len(merged_claims),
        "rejected_count": len(rejected),
        "rejected_errors": dict(rejected_counts),
        "sections": section_log,
        "fact_merge": merge_report,
        "verification": verification,
        "relations": [item["name"] for item in relations],
    }
    (BASE / "report_claim.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (BASE / "verification_claim.json").write_text(json.dumps(verification, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
