from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

BASE = Path(__file__).resolve().parent
WIKI = BASE / "wiki_en" / "full"
OUT = BASE / "mcp_output"
OUT.mkdir(exist_ok=True)
sys.path.insert(0, str(BASE))

from claim import validate_claim  # noqa: E402
from context import build_document, find_sentence, resolve_subject, sentence_context  # noqa: E402
from schema import slug  # noqa: E402

SECTION_RE = re.compile(r"(?m)^==(?!=)\s*(.+?)\s*==(?!=)\s*$")
SECTION_CHARS = 3600
TARGETS = ["Administration", "Infrastructure", "In popular culture"]
MAX_VALIDATION_ATTEMPTS = 2


def load_document():
    text = (WIKI / "article.txt").read_text(encoding="utf-8")
    return build_document(text, revid=1387264909)


def clean_paragraph(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not line.strip().startswith("=")).strip()


def section_chunks(section) -> list[str]:
    result, current, size = [], [], 0
    for paragraph in section.paragraphs:
        text = clean_paragraph(paragraph.text)
        if len(text) < 40:
            continue
        if current and size + len(text) > SECTION_CHARS:
            result.append("\n\n".join(current))
            current, size = [], 0
        current.append(text)
        size += len(text)
    if current:
        result.append("\n\n".join(current))
    return result


def load_relations() -> list[dict]:
    return json.loads((BASE / "relations_claim_context_v4.json").read_text(encoding="utf-8"))["relations"]


def relation_catalog(relations: list[dict]) -> list[dict]:
    return [
        {
            "name": item["name"],
            "subject_type": item.get("subject_type"),
            "predicate_aliases": item.get("predicate_aliases"),
            "object_type": item.get("object_type"),
            "value_type": item.get("value_type"),
            "unit": item.get("unit"),
        }
        for item in relations
    ]


def build_task(section_title: str, chunk_index: int, document, relations: list[dict]) -> dict:
    section = next((item for item in document.sections if item.title == section_title), None)
    if section is None:
        raise SystemExit(f"unknown section: {section_title}")
    chunks = section_chunks(section)
    if not chunks:
        raise SystemExit(f"no chunks for {section_title}")
    index = max(1, min(chunk_index, len(chunks))) - 1
    task_id = f"{slug(section_title)}-{index + 1}"
    output_file = OUT / f"{task_id}.claims.json"
    task = {
        "task_id": task_id,
        "section": section_title,
        "chunk_index": index + 1,
        "chunk_count": len(chunks),
        "chunk": chunks[index],
        "relations": relation_catalog(relations),
        "output_file": str(output_file),
        "instructions": {
            "subject": "Paris",
            "section_id": section_title,
            "response": {"claims": [
                {
                    "subject": "Paris",
                    "subject_span": "Paris",
                    "predicate": "relation_name",
                    "predicate_span": "exact words in quote",
                    "object": "value",
                    "object_span": "exact words in quote",
                    "unit": None,
                    "qualifiers": {},
                    "quote": "exact quote",
                    "section": section_title,
                }
            ]},
            "rules": [
                "only claims explicitly asserted by the chunk",
                "subject must be Paris",
                "spans must be exact substrings of quote",
                "predicate must match the relation predicate_aliases",
                "do not extract a venue or organisation as a Paris fact",
                "numbers as numbers, lists as lists",
            ],
        },
    }
    (OUT / f"{task_id}.task.json").write_text(json.dumps(task, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return task


def next_task() -> dict:
    document = load_document()
    relations = load_relations()
    facts = json.loads((BASE / "facts_claim_context_v4.json").read_text(encoding="utf-8"))["facts"]
    counts = Counter(
        item.get("context", {}).get("section") or item.get("source", {}).get("section_id")
        for item in facts
    )
    for title in TARGETS:
        if counts.get(title, 0) == 0:
            section = next((item for item in document.sections if item.title == title), None)
            if section and section_chunks(section):
                return build_task(title, 1, document, relations)
    return {"status": "done", "message": "No pending target section."}


def validate_task(task_id: str, claims_file: str) -> dict:
    task_path = OUT / f"{task_id}.task.json"
    if not task_path.exists():
        raise SystemExit(f"unknown task: {task_id}")
    task = json.loads(task_path.read_text(encoding="utf-8"))
    attempts_path = OUT / f"{task_id}.attempts.json"
    try:
        previous_attempts = int(json.loads(attempts_path.read_text(encoding="utf-8")).get("count", 0))
    except Exception:
        previous_attempts = 0
    attempts = previous_attempts + 1
    if attempts > MAX_VALIDATION_ATTEMPTS:
        blocked_path = OUT / f"{task_id}.blocked.json"
        blocked_path.write_text(
            json.dumps(
                {
                    "task_id": task_id,
                    "reason": "max validation attempts reached",
                    "max_validation_attempts": MAX_VALIDATION_ATTEMPTS,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        return {
            "task_id": task_id,
            "accepted": 0,
            "rejected": 0,
            "blocked": True,
            "attempts": attempts,
            "max_attempts": MAX_VALIDATION_ATTEMPTS,
            "accepted_file": str(OUT / f"{task_id}.accepted.json"),
            "rejected_file": str(OUT / f"{task_id}.rejected.json"),
            "blocked_file": str(blocked_path),
            "errors": {"max_validation_attempts_reached": 1},
        }
    attempts_path.write_text(
        json.dumps(
            {"task_id": task_id, "count": attempts, "max": MAX_VALIDATION_ATTEMPTS},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    document = load_document()
    relations = [
        {
            "name": item["name"],
            "subject_type": item.get("subject_type"),
            "predicate_aliases": item.get("predicate_aliases") or [],
            "object_type": item.get("object_type"),
            "value_type": item.get("value_type"),
            "unit": item.get("unit"),
        }
        for item in task["relations"]
    ]
    payload = json.loads(Path(claims_file).read_text(encoding="utf-8"))
    raw_claims = payload.get("claims") if isinstance(payload, dict) else payload
    if not isinstance(raw_claims, list):
        raise SystemExit("claims file must contain a list or {'claims': [...]}")

    accepted = []
    rejected = []
    for item in raw_claims:
        if not isinstance(item, dict):
            continue
        claim, errors = validate_claim(
            item,
            task["chunk"],
            relations,
            subject="Paris",
            section_id=task["section"],
        )
        if claim is None:
            rejected.append({"item": item, "errors": errors})
            continue
        sentence = find_sentence(document, claim["source"]["quote"])
        if sentence:
            resolved = resolve_subject(sentence.text, sentence.previous_text)
            claim["context"] = sentence_context(document, sentence)
            claim["subject_source"] = resolved["subject_source"]
            claim["antecedent_quote"] = resolved["antecedent"]
        else:
            claim["context"] = {"document": "Paris", "section": task["section"]}
            claim["subject_source"] = "explicit"
        claim["task_id"] = task_id
        accepted.append(claim)

    accepted_path = OUT / f"{task_id}.accepted.json"
    accepted_path.write_text(json.dumps({"task_id": task_id, "claims": accepted}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    rejected_path = OUT / f"{task_id}.rejected.json"
    rejected_path.write_text(json.dumps({"task_id": task_id, "rejected": rejected}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {
        "task_id": task_id,
        "accepted": len(accepted),
        "rejected": len(rejected),
        "accepted_file": str(accepted_path),
        "rejected_file": str(rejected_path),
        "errors": Counter(error for entry in rejected for error in entry["errors"]),
    }


def status() -> dict:
    facts = json.loads((BASE / "facts_claim_context_v4.json").read_text(encoding="utf-8"))["facts"]
    counts = Counter(
        item.get("context", {}).get("section") or item.get("source", {}).get("section_id")
        for item in facts
    )
    tasks = sorted(path.stem.replace(".task", "") for path in OUT.glob("*.task.json"))
    accepted = sorted(path.stem.replace(".accepted", "") for path in OUT.glob("*.accepted.json"))
    return {
        "claim_count": len(facts),
        "section_counts": dict(counts),
        "pending_targets": [title for title in TARGETS if counts.get(title, 0) == 0],
        "tasks": tasks,
        "accepted_tasks": accepted,
        "output_dir": str(OUT),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status")
    sub.add_parser("next")
    task_parser = sub.add_parser("task")
    task_parser.add_argument("section")
    task_parser.add_argument("--chunk", type=int, default=1)
    validate_parser = sub.add_parser("validate")
    validate_parser.add_argument("--task-id", required=True)
    validate_parser.add_argument("--claims-file", required=True)

    args = parser.parse_args()
    if args.command == "status":
        result = status()
    elif args.command == "next":
        result = next_task()
    elif args.command == "task":
        result = build_task(args.section, args.chunk, load_document(), load_relations())
    elif args.command == "validate":
        result = validate_task(args.task_id, args.claims_file)
    else:
        raise SystemExit("unknown command")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
