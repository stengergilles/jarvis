from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Any

BASE = Path(__file__).resolve().parent
AUDIT = BASE / "audit"
AUDIT.mkdir(parents=True, exist_ok=True)
REPO = Path("/data/data/com.termux/files/home/jarvis")
sys.path.insert(0, str(REPO))

from jarvis.api_llm import OpenAICompatClient  # noqa: E402
from jarvis.config import Config  # noqa: E402

from extract_compact import MODEL, request_json  # noqa: E402
from reconcile import SchemaStore  # noqa: E402
from schema import LANGUAGE, slug  # noqa: E402

GROUP_SPECS = {
    "region": {
        "relations": ["region"],
        "max_tokens": 1600,
    },
    "nickname": {
        "relations": ["nickname"],
        "max_tokens": 1400,
    },
    "area_mayor_density": {
        "relations": ["area", "mayor", "population_density"],
        "max_tokens": 2200,
    },
}
ALLOWED_ACTIONS = {"keep", "reassign", "reject", "review"}


def load(name: str) -> dict[str, Any]:
    return json.loads((BASE / name).read_text(encoding="utf-8"))


def fact_payload(fact: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": fact["id"],
        "relation": fact["relation"],
        "value": fact.get("value"),
        "unit": fact.get("unit"),
        "qualifiers": fact.get("qualifiers") or {},
        "quote": fact.get("source", {}).get("quote"),
        "section": fact.get("source", {}).get("section_id"),
    }


def prompt_for(group: str, facts: list[dict[str, Any]], relations: dict[str, dict[str, Any]]) -> str:
    selected = []
    for relation_name in GROUP_SPECS[group]["relations"]:
        relation = relations.get(relation_name, {})
        selected.append(
            {
                "name": relation_name,
                "description": relation.get("description"),
                "value_type": relation.get("value_type"),
                "unit": relation.get("unit"),
                "scopes": relation.get("scopes"),
            }
        )
    facts_payload = [
        fact_payload(fact)
        for fact in facts
        if fact["relation"] in GROUP_SPECS[group]["relations"]
    ]
    return f"""Audit extracted facts against their relation.
Use only the quote, section, qualifiers and relation description.
Do not use outside knowledge.
Respond only with JSON.

LANGUAGE = "{LANGUAGE}"

Relations:
{json.dumps(selected, ensure_ascii=False, indent=2)}

Facts:
{json.dumps(facts_payload, ensure_ascii=False, indent=2)}

For every fact choose exactly one action:
- keep: the quote supports the relation and value;
- reassign: the quote supports a different useful relation;
  provide new_relation in ASCII snake_case;
- reject: the quote does not support the fact;
- review: evidence is insufficient or the relation is ambiguous.

Schema:
{{"decisions":[
  {{
    "fact_id": "f001",
    "action": "keep|reassign|reject|review",
    "new_relation": null,
    "reason": "short evidence-based reason",
    "confidence": 0.0
  }}
]}}

Rules:
- one decision per fact;
- do not invent a quote or a fact;
- a venue, museum or theatre name is not a city nickname;
- a transport network, energy topic or walking statistic is not an administrative region;
- keep historical values if the quote supports them; use qualifiers;
- when unsure, use review.
"""


def cached_call(client: OpenAICompatClient, group: str, prompt: str, max_tokens: int) -> dict[str, Any]:
    path = AUDIT / f"llm_{group}.json"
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
            print(f"  {group}: attempt {attempt} failed: {type(exc).__name__}: {str(exc)[:200]}")
            time.sleep(3)
    raise RuntimeError(f"{group}: {last_error}")


def mechanical_flags(fact: dict[str, Any], relation: dict[str, Any]) -> list[str]:
    quote = str(fact.get("source", {}).get("quote") or "").lower()
    concept = str(relation.get("concept") or "").lower()
    flags = []
    cues = {concept, str(relation.get("name") or "").lower()}
    cues.update(str(alias).lower() for alias in relation.get("aliases") or [])
    cue_words = {word for cue in cues for word in re.findall(r"[a-z0-9]+", cue)}
    if cue_words and not any(word in quote for word in cue_words):
        flags.append("relation_cue_missing_from_quote")
    if fact["relation"] == "nickname":
        if not re.search(r"nickname|known as|called|dubbed|reputation as|city of", quote):
            flags.append("nickname_cue_missing")
    if fact["relation"] == "region":
        if not re.search(r"region|located in|northern central|surrounding|metropolis|network|area", quote):
            flags.append("region_cue_missing")
    return flags


def main() -> int:
    facts_payload = load("facts_full.json")
    relations_payload = load("relations_full.json")
    facts = facts_payload["facts"]
    relations_list = relations_payload["relations"]
    relations = {item["name"]: item for item in relations_list}

    mechanical = []
    for fact in facts:
        relation = relations.get(fact["relation"], {})
        mechanical.append(
            {
                "fact_id": fact["id"],
                "relation": fact["relation"],
                "flags": mechanical_flags(fact, relation),
            }
        )
    (AUDIT / "mechanical_audit.json").write_text(
        json.dumps(mechanical, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print("mechanical audit written")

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
        audit_log=str(BASE / "clean-audit.log"),
        history_file=str(BASE / "clean-history"),
        slot_dir=str(BASE / "clean-slots"),
    )
    client = OpenAICompatClient(cfg)

    decisions_by_fact: dict[str, dict[str, Any]] = {}
    for group, spec in GROUP_SPECS.items():
        print(f"audit group: {group}")
        prompt = prompt_for(group, facts, relations)
        try:
            raw = cached_call(client, group, prompt, spec["max_tokens"])
        except Exception as exc:
            print(f"  audit failed: {exc}")
            continue
        for item in raw.get("decisions", []):
            if not isinstance(item, dict):
                continue
            fid = str(item.get("fact_id") or "")
            action = str(item.get("action") or "").lower()
            if fid not in {fact["id"] for fact in facts}:
                continue
            if action not in ALLOWED_ACTIONS:
                continue
            decisions_by_fact[fid] = item

    store = SchemaStore(BASE / "schema_store.json")
    clean_facts = []
    review_facts = []
    cleaned_relations = {item["name"] for item in store.relations}
    decision_log = []

    for fact in facts:
        decision = decisions_by_fact.get(fact["id"], {"action": "review", "reason": "no audit decision"})
        action = str(decision.get("action") or "review").lower()
        enriched = dict(fact)
        enriched["audit"] = {
            "action": action,
            "reason": decision.get("reason"),
            "confidence": decision.get("confidence"),
        }
        if action == "keep":
            enriched["status"] = "kept"
            clean_facts.append(enriched)
        elif action == "reassign":
            new_relation = slug(decision.get("new_relation") or "")
            if not new_relation:
                enriched["status"] = "review"
                review_facts.append(enriched)
                decision_log.append({"fact_id": fact["id"], "action": "review", "reason": "missing new_relation"})
                continue
            if new_relation not in cleaned_relations:
                new_rel = {
                    "name": new_relation,
                    "description": "Relation proposed by audit reassignment.",
                    "value_type": "text",
                    "unit": None,
                    "aliases": [],
                    "origin": "llm_audit",
                    "language": LANGUAGE,
                }
                store.reconcile(new_rel)
                cleaned_relations.add(new_relation)
            enriched["original_relation"] = fact["relation"]
            enriched["relation"] = new_relation
            enriched["status"] = "reassigned"
            clean_facts.append(enriched)
        elif action == "reject":
            enriched["status"] = "rejected"
            decision_log.append({"fact_id": fact["id"], "action": "rejected", "reason": decision.get("reason")})
        else:
            enriched["status"] = "review"
            review_facts.append(enriched)
        decision_log.append(
            {
                "fact_id": fact["id"],
                "action": action,
                "relation": fact["relation"],
                "new_relation": decision.get("new_relation"),
                "reason": decision.get("reason"),
                "confidence": decision.get("confidence"),
            }
        )

    store.save()
    clean_relations = []
    used_relations = {fact["relation"] for fact in clean_facts}
    for relation in store.relations:
        if relation["name"] in used_relations:
            clean_relations.append(relation)
    (BASE / "facts_full_clean.json").write_text(
        json.dumps({"version": 1, "language": LANGUAGE, "article": "Paris", "revid": 1387264909, "facts": clean_facts}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (BASE / "facts_full_review.json").write_text(
        json.dumps({"version": 1, "language": LANGUAGE, "article": "Paris", "revid": 1387264909, "facts": review_facts}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (BASE / "relations_full_clean.json").write_text(
        json.dumps({"version": 1, "language": LANGUAGE, "article": "Paris", "revid": 1387264909, "relations": clean_relations}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    report = {
        "language": LANGUAGE,
        "input_facts": len(facts),
        "clean_facts": len(clean_facts),
        "review_facts": len(review_facts),
        "rejected_facts": len(facts) - len(clean_facts) - len(review_facts),
        "decisions": decision_log,
        "mechanical_audit": mechanical,
        "clean_relations": [item["name"] for item in clean_relations],
        "schema_store_relations": len(store.relations),
        "schema_store_reviews": len(store.payload.get("review_candidates") or []),
    }
    (BASE / "cleaning_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({k: report[k] for k in ["input_facts", "clean_facts", "review_facts", "rejected_facts", "clean_relations"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
