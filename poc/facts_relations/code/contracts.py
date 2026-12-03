from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Any

BASE = Path(__file__).resolve().parent
CACHE = BASE / "contract_cache"
CACHE.mkdir(exist_ok=True)
REPO = Path("/data/data/com.termux/files/home/jarvis")
sys.path.insert(0, str(REPO))

from jarvis.api_llm import OpenAICompatClient  # noqa: E402
from jarvis.config import Config  # noqa: E402

from extract_compact import MODEL, request_json  # noqa: E402
from schema import slug  # noqa: E402


def facts_summary(relations: list[dict[str, Any]], facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_relation: dict[str, list[dict[str, Any]]] = {}
    for fact in facts:
        by_relation.setdefault(fact["relation"], []).append(fact)
    result = []
    for relation in relations:
        items = by_relation.get(relation["name"], [])
        qualifiers = sorted({key for item in items for key in (item.get("qualifiers") or {})})
        result.append(
            {
                "r": relation["name"],
                "t": relation.get("value_type"),
                "u": relation.get("unit"),
                "s": relation.get("scopes") or [],
                "q": qualifiers,
                "n": len(items),
            }
        )
    return result


def prompt(relations: list[dict[str, Any]], facts: list[dict[str, Any]]) -> str:
    return f"""Infer an answer contract for each relation from the data.
Do not use outside knowledge.
Respond only with JSON.

Relations and fact properties:
{json.dumps(facts_summary(relations, facts), ensure_ascii=False, indent=2)}

Schema, compact keys:
{{"contracts":[
  {{"r":"population","q":["how_many"],"d":"city","t":"latest_per_scope","a":"list_with_qualifiers","c":"show_all_sources","m":4}}
]}}

Keys:
- r = relation
- q = question types: how_many, who, what, where, when, which, yes_no
- d = default scope or null
- t = temporal policy: latest_per_scope | latest | all | explicit_only
- a = ambiguity policy: list_with_qualifiers | scalar | clarify
- c = conflict policy: show_all_sources | prefer_source | clarify
- m = max items

Rules:
- one contract per relation;
- if several scopes exist, default to listing scopes with qualifiers unless the relation is scalar;
- do not invent facts;
- no explanations outside JSON.
"""


def cached_call(client: OpenAICompatClient, prompt_text: str) -> dict[str, Any]:
    path = CACHE / "contracts.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    last_error: Exception | None = None
    for attempt in range(1, 4):
        try:
            data = request_json(client, prompt_text, 1800)
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            return data
        except Exception as exc:
            last_error = exc
            print(f"contract attempt {attempt}: {type(exc).__name__}: {str(exc)[:200]}")
            time.sleep(3)
    raise RuntimeError(str(last_error))


def normalize(raw: Any, relations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items = raw.get("contracts") if isinstance(raw, dict) else []
    by_relation = {item["name"]: item for item in relations}
    result = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = slug(item.get("r") or item.get("relation") or "")
        relation = by_relation.get(name)
        if relation is None:
            continue
        result.append(
            {
                "relation": name,
                "question_types": [str(value) for value in (item.get("q") or item.get("question_types") or [])],
                "default_scope": item.get("d") or item.get("default_scope"),
                "temporal_policy": str(item.get("t") or item.get("temporal_policy") or "latest_per_scope"),
                "ambiguity_policy": str(item.get("a") or item.get("ambiguity_policy") or "list_with_qualifiers"),
                "conflict_policy": str(item.get("c") or item.get("conflict_policy") or "show_all_sources"),
                "max_items": int(item.get("m") or item.get("max_items") or 4),
            }
        )
    return result


def main() -> int:
    relations = json.loads((BASE / "relations_claim_full.json").read_text(encoding="utf-8"))["relations"]
    facts = json.loads((BASE / "facts_claim_context.json").read_text(encoding="utf-8"))["facts"]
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
        audit_log=str(BASE / "contract-audit.log"),
        history_file=str(BASE / "contract-history"),
        slot_dir=str(BASE / "contract-slots"),
    )
    client = OpenAICompatClient(cfg)
    raw = cached_call(client, prompt(relations, facts))
    contracts = normalize(raw, relations)
    payload = {"version": 1, "language": "en", "contracts": contracts}
    (BASE / "answer_contracts.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())