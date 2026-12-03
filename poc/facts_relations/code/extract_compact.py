from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

BASE = Path(__file__).resolve().parent
REPO = Path(os.environ.get("JARVIS_REPO", Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(REPO))

from jarvis.api_llm import OpenAICompatClient  # noqa: E402
from jarvis.config import Config  # noqa: E402
from schema import (  # noqa: E402
    LANGUAGE,
    alias_collisions,
    normalize_relations,
    relation_for,
    slug,
)

MODEL = os.environ.get("POC_MODEL", "local-model")
SECTION_ID = "Introduction"
APPROX_RE = re.compile(
    r"\b(about|around|approximately|estimated|some|nearly|more than|less than)\b",
    re.IGNORECASE,
)


def norm_space(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def relation_prompt(text: str) -> str:
    return f"""You are designing the canonical relation schema for this text.
You choose the relation names yourself; there is no pre-existing vocabulary.
Respond only with compact JSON.

LANGUAGE = "en"

Schema:
{{"relations":[
  {{
    "name": "snake_case_relation_name",
    "description": "one sentence",
    "value_type": "text|integer|number|date|list|entity|boolean",
    "unit": null,
    "aliases": ["alternate wording", "synonym"]
  }}
]}}

Rules:
- derive the relations from the text, not from a pre-existing list;
- use stable ASCII snake_case names;
- one relation per concept;
- synonyms and alternate wordings belong in aliases, not in separate relations;
- do not create separate relations for scopes or variants of the same measure;
  use qualifiers such as scope, date, unit instead;
- 6 to 8 relations maximum;
- no duplicate relation names;
- no explanations outside the JSON.

TEXT:
{text}
"""


def facts_prompt(
    text: str,
    relations: list[dict[str, Any]],
    section_id: str = SECTION_ID,
) -> str:
    catalog = "\n".join(
        f"- {item['name']} ({item.get('value_type') or 'text'})"
        for item in relations
    )
    return f"""Extract 8 to 10 facts from this text.
Respond only with compact JSON.

SECTION_ID = "{section_id}"
LANGUAGE = "{LANGUAGE}"

The canonical relation schema was defined by the previous step:
{catalog}

Schema:
{{"facts":[{{
  "subject":"Paris",
  "relation":"relation_name",
  "value":"value",
  "unit":null,
  "qualifiers":{{"date":null,"scope":null}},
  "quote":"exact citation",
  "section":"{section_id}"
}}]}}

Rules:
- use only the relations above;
- exact quote, substring of the text;
- numbers as numbers, lists as lists;
- no inference;
- the section must be exactly SECTION_ID; never invent another section title;
- all textual values, citations and qualifiers are in English;
- relation names are ASCII machine identifiers, not sentences;
- put city, metropolitan and other measurement scopes in qualifiers.scope;
- if a quote contains "about", "around", "approximately", "estimated", "some", "nearly", "more than" or "less than", set qualifiers.approximate=true.

TEXT:
{text}
"""


def request_json(client: OpenAICompatClient, prompt: str, max_tokens: int) -> dict[str, Any]:
    payload = {
        "model": getattr(client, "model", MODEL),
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0.0,
        "stream": False,
        "response_format": {"type": "json_object"},
        "reasoning_effort": os.environ.get("POC_REASONING_EFFORT", "none"),
    }
    try:
        data = client._request("POST", client.chat_url, payload, timeout=client.timeout, retries=0)
    except Exception as exc:
        if getattr(exc, "status", None) != 400 or "response_format" not in payload:
            raise
        payload.pop("response_format", None)
        data = client._request("POST", client.chat_url, payload, timeout=client.timeout, retries=0)
    choice = data.get("choices", [{}])[0]
    message = choice.get("message", {}) if isinstance(choice, dict) else {}
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):
        content = "".join(
            str(part.get("text") or "") if isinstance(part, dict) else str(part)
            for part in content
        )
    text = str(content or "").strip()
    if not text:
        raise ValueError(f"empty content (finish={choice.get('finish_reason')!r})")
    return parse_json_content(text)


def parse_json_content(text: str) -> dict[str, Any]:
    """Parse strict JSON, fenced JSON, or the first JSON object in a response."""
    value = text.strip()
    if value.startswith("```"):
        lines = value.splitlines()
        if lines:
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        value = "\n".join(lines).strip()
    try:
        parsed = json.loads(value)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    for index, char in enumerate(value):
        if char != "{":
            continue
        try:
            parsed, _ = decoder.raw_decode(value[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    raise ValueError(f"no JSON object in model response: {value[:300]!r}")


def normalize_facts(
    raw: Any,
    text: str,
    relations: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    source_norm = norm_space(text)
    relation_names = {item["name"] for item in relations}
    facts: list[dict[str, Any]] = []
    auto: list[dict[str, Any]] = []
    corrections: dict[str, Any] = {
        "section_corrections": [],
        "approximation_corrections": [],
    }
    seen: set[tuple[str, str, str, str]] = set()

    items = raw.get("facts") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        return facts, auto, corrections

    for item in items:
        if not isinstance(item, dict):
            continue
        subject = str(item.get("subject") or "Paris").strip()
        raw_relation = str(item.get("relation") or "").strip()
        relation = relation_for(raw_relation, relations)
        value = item.get("value")
        if not relation or value in (None, "", []):
            continue

        qualifiers = item.get("qualifiers") if isinstance(item.get("qualifiers"), dict) else {}
        qualifiers = {key: value_ for key, value_ in qualifiers.items() if value_ not in (None, "")}

        if relation not in relation_names:
            relation_names.add(relation)
            auto.append(
                {
                    "name": relation,
                    "description": "Relation created automatically because a fact referenced it.",
                    "value_type": "text",
                    "unit": None,
                    "aliases": [],
                    "origin": "fact_only",
                    "language": LANGUAGE,
                }
            )

        quote = norm_space(str(item.get("quote") or ""))
        if quote and APPROX_RE.search(quote):
            if not any(key in qualifiers for key in ("approximate", "approx", "estimation")):
                qualifiers["approximate"] = True
                corrections["approximation_corrections"].append(
                    {"subject": subject, "relation": relation, "quote": quote}
                )

        llm_section = str(item.get("section") or "").strip()
        section = llm_section or SECTION_ID
        section_corrected = False
        if section != SECTION_ID:
            section = SECTION_ID
            section_corrected = True
            corrections["section_corrections"].append(
                {
                    "subject": subject,
                    "relation": relation,
                    "llm_section": llm_section or None,
                    "applied_section": SECTION_ID,
                }
            )

        key = (
            subject,
            relation,
            json.dumps(value, ensure_ascii=False, sort_keys=True),
            json.dumps(qualifiers, ensure_ascii=False, sort_keys=True),
        )
        if key in seen:
            continue
        seen.add(key)

        source: dict[str, Any] = {
            "section_id": SECTION_ID,
            "section": section,
            "quote": quote,
            "quote_found": bool(quote) and quote in source_norm,
            "origin": "llm",
        }
        if section_corrected:
            source["llm_section"] = llm_section
            source["section_corrected"] = True

        facts.append(
            {
                "subject": subject,
                "relation": relation,
                "value": value,
                "unit": str(item.get("unit") or "").strip() or None,
                "qualifiers": qualifiers,
                "source": source,
                "confidence": 1.0,
            }
        )

    return facts, auto, corrections


def main() -> int:
    text = (BASE / "input.txt").read_text(encoding="utf-8")
    cfg = Config(
        llm_provider="openai_compatible",
        llm_base_url=os.environ.get("POC_BASE_URL", "http://127.0.0.1:8080/v1"),
        llm_model=MODEL,
        llm_api_key=os.environ.get("POC_API_KEY", ""),
        llm_timeout=120,
        memory_enabled=False,
        file_roots=["/tmp"],
        audit_log=str(BASE / "audit.log"),
        history_file=str(BASE / "history"),
        slot_dir=str(BASE / "slots"),
    )
    client = OpenAICompatClient(cfg)

    relations_raw_path = BASE / "relations_raw_en.json"
    if relations_raw_path.exists():
        relations_raw = json.loads(relations_raw_path.read_text(encoding="utf-8"))
    else:
        relations_raw = {}
        for attempt in range(1, 3):
            try:
                relations_raw = request_json(client, relation_prompt(text), 1200)
                break
            except Exception as exc:
                print(f"relations attempt {attempt}: {type(exc).__name__}: {str(exc)[:250]}")
                time.sleep(3)
        if not relations_raw:
            print("relation extraction failed")
            return 2
        relations_raw_path.write_text(
            json.dumps(relations_raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    relations = normalize_relations(relations_raw.get("relations"))
    print(f"relations: {len(relations)}")

    facts_raw_path = BASE / "facts_raw_en.json"
    if facts_raw_path.exists():
        facts_raw = json.loads(facts_raw_path.read_text(encoding="utf-8"))
    else:
        facts_raw = {}
        for attempt in range(1, 3):
            try:
                facts_raw = request_json(client, facts_prompt(text, relations), 2200)
                break
            except Exception as exc:
                print(f"facts attempt {attempt}: {type(exc).__name__}: {str(exc)[:250]}")
                time.sleep(3)
        if not facts_raw:
            print("fact extraction failed")
            return 3
        facts_raw_path.write_text(
            json.dumps(facts_raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    facts, auto, corrections = normalize_facts(facts_raw, text, relations)
    relations.extend(auto)
    for index, relation in enumerate(relations, start=1):
        relation["id"] = f"r{index:03d}"
    for index, fact in enumerate(facts, start=1):
        fact["id"] = f"f{index:03d}"

    relations_payload = {"version": 4, "language": LANGUAGE, "model": MODEL, "relations": relations}
    facts_payload = {"version": 4, "language": LANGUAGE, "model": MODEL, "facts": facts}
    (BASE / "relations.json").write_text(
        json.dumps(relations_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (BASE / "facts.json").write_text(
        json.dumps(facts_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    report = {
        "language": LANGUAGE,
        "section_id": SECTION_ID,
        "relation_count": len(relations),
        "fact_count": len(facts),
        "auto_relations": [item["name"] for item in auto],
        "alias_collisions": alias_collisions(relations),
        "quote_not_found": [fact["id"] for fact in facts if not fact["source"]["quote_found"]],
        "section_corrections": len(corrections["section_corrections"]),
        "approximation_corrections": len(corrections["approximation_corrections"]),
        "corrections": corrections,
    }
    (BASE / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
