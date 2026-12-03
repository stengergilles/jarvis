from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Any

BASE = Path(__file__).resolve().parent
WIKI = BASE / "wiki_en" / "full"
CACHE = BASE / "full_cache"
CACHE.mkdir(parents=True, exist_ok=True)
REPO = Path("/data/data/com.termux/files/home/jarvis")
sys.path.insert(0, str(REPO))

from jarvis.api_llm import OpenAICompatClient  # noqa: E402
from jarvis.config import Config  # noqa: E402

from extract_compact import (  # noqa: E402
    MODEL,
    facts_prompt,
    normalize_facts,
    normalize_relations,
    relation_prompt,
    request_json,
)
from fact_merge import merge_facts  # noqa: E402
from reconcile import SchemaStore  # noqa: E402
from schema import LANGUAGE, alias_collisions, slug  # noqa: E402

SECTION_RE = re.compile(r"(?m)^==\s*(.+?)\s*==\s*$")
SELECTED = [
    "History",
    "Geography",
    "Administration",
    "Cityscape",
    "Demographics",
    "Economy",
    "Culture",
    "Infrastructure",
    "International relations",
]


def split_sections(text: str) -> tuple[str, dict[str, str]]:
    matches = list(SECTION_RE.finditer(text))
    if not matches:
        return text, {}
    lead = text[: matches[0].start()].strip()
    sections: dict[str, str] = {}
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


def verify_full(
    facts: list[dict[str, Any]],
    relations: list[dict[str, Any]],
    sections: list[str],
) -> dict[str, Any]:
    relation_by_name = {item["name"]: item for item in relations}
    warnings: list[dict[str, Any]] = []
    for fact in facts:
        fid = fact.get("id")
        relation = relation_by_name.get(fact.get("relation"))
        if relation is None:
            warnings.append({"type": "unknown_relation", "fact": fid, "relation": fact.get("relation")})
            continue
        if not fact.get("source", {}).get("quote_found"):
            warnings.append({"type": "quote_not_found", "fact": fid})
        if fact.get("source", {}).get("section_id") not in sections:
            warnings.append(
                {
                    "type": "invalid_section_id",
                    "fact": fid,
                    "section_id": fact.get("source", {}).get("section_id"),
                }
            )
        value_type = relation.get("value_type")
        value = fact.get("value")
        if value_type == "integer" and (not isinstance(value, int) or isinstance(value, bool)):
            warnings.append({"type": "value_type_mismatch", "fact": fid, "expected": value_type})
        elif value_type == "number" and not isinstance(value, (int, float)):
            warnings.append({"type": "value_type_mismatch", "fact": fid, "expected": value_type})
        elif value_type == "list" and not isinstance(value, list):
            warnings.append({"type": "value_type_mismatch", "fact": fid, "expected": value_type})
    for collision in alias_collisions(relations):
        warnings.append({"type": "alias_collision", **collision})
    return {
        "relation_count": len(relations),
        "fact_count": len(facts),
        "warning_count": len(warnings),
        "warnings": warnings,
    }


def main() -> int:
    text = (WIKI / "article.txt").read_text(encoding="utf-8")
    lead, sections = split_sections(text)
    selected = [(title, sections[title]) for title in SELECTED if title in sections]
    digest_parts = [lead[:4000]]
    for title, body in selected:
        digest_parts.append(f"## {title}\n{body[:900]}")
    digest = "\n\n".join(digest_parts)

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
        audit_log=str(BASE / "full-audit.log"),
        history_file=str(BASE / "full-history"),
        slot_dir=str(BASE / "full-slots"),
    )
    client = OpenAICompatClient(cfg)

    print(f"Full article: {len(text)} chars, selected sections: {[t for t, _ in selected]}")
    relations_raw = cached_call(
        client,
        "relations",
        relation_prompt(digest, max_relations=15),
        1800,
    )
    relations = normalize_relations(relations_raw.get("relations"))
    store = SchemaStore(BASE / "schema_store.json")
    relations = store.reconcile_all(relations)
    store.save()
    print(f"schema relations: {len(relations)}")

    facts: list[dict[str, Any]] = []
    section_log = []
    for title, body in selected:
        section_text = body[:9000]
        print(f"section: {title} ({len(section_text)} chars)")
        try:
            raw = cached_call(
                client,
                f"facts-{slug(title)}",
                facts_prompt(section_text, relations, section_id=title),
                2200,
            )
        except Exception as exc:
            section_log.append({"section": title, "status": "failed", "error": str(exc)[:300]})
            continue
        section_facts, auto, corrections = normalize_facts(
            raw,
            section_text,
            relations,
            section_id=title,
        )
        for item in section_facts:
            item["id"] = f"f{len(facts) + 1:03d}"
            facts.append(item)
        for relation in auto:
            relations.append(relation)
            store.reconcile(relation)
        section_log.append(
            {
                "section": title,
                "status": "ok",
                "facts": len(section_facts),
                "auto_relations": [item["name"] for item in auto],
                "section_corrections": len(corrections["section_corrections"]),
                "approximation_corrections": len(corrections["approximation_corrections"]),
            }
        )

    store.save()
    relations = store.relations
    merged_facts, fact_report = merge_facts(facts)
    verification = verify_full(merged_facts, relations, [title for title, _ in selected])
    relations_payload = {
        "version": 1,
        "language": LANGUAGE,
        "article": "Paris",
        "revid": 1387264909,
        "relations": relations,
    }
    facts_payload = {
        "version": 1,
        "language": LANGUAGE,
        "article": "Paris",
        "revid": 1387264909,
        "facts": merged_facts,
    }
    (BASE / "relations_full.json").write_text(
        json.dumps(relations_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (BASE / "facts_full.json").write_text(
        json.dumps(facts_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    report = {
        "language": LANGUAGE,
        "article": "Paris",
        "revid": 1387264909,
        "selected_sections": [title for title, _ in selected],
        "relation_count": len(relations),
        "fact_count": len(merged_facts),
        "section_log": section_log,
        "fact_merge": fact_report,
        "alias_candidates": sum(len(item.get("alias_candidates") or []) for item in relations),
        "alias_collisions": alias_collisions(relations),
        "verification": verification,
    }
    (BASE / "report_full.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (BASE / "verification_full.json").write_text(
        json.dumps(verification, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
