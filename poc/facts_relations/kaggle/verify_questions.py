#!/usr/bin/env python3
"""Deterministic question checks against the combined POC fact base.

This script does not call an LLM. It verifies that the combined Paris/Brussels
fact base is queryable, that subjects do not contaminate each other, and that
capital comparisons resolve correctly.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[3]
CODE = Path(__file__).resolve().parents[1] / "code"
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(CODE))

from factbase import list_bundles  # noqa: E402
from query_factbase import answer_question  # noqa: E402


def has_digits(result: dict[str, Any]) -> bool:
    return bool(re.search(r"\d", str(result.get("answer") or "")))


def is_not_abstain(result: dict[str, Any]) -> bool:
    return result.get("status") != "abstain" and bool(result.get("answer"))


CASES: list[dict[str, Any]] = [
    {
        "question": "What is the population of Paris?",
        "check": lambda r: r.get("status") in {"answered", "qualify"} and has_digits(r),
        "expect": "Paris population with a number",
    },
    {
        "question": "What is the population of Brussels?",
        "check": lambda r: r.get("status") in {"answered", "qualify"} and has_digits(r),
        "expect": "Brussels population with a number",
    },
    {
        "question": "Compare the population of Paris and Brussels",
        "check": lambda r: r.get("status") == "comparison"
        and set(r.get("subjects") or []) == {"Paris", "Brussels"}
        and "Paris" in r.get("answer", "")
        and "Brussels" in r.get("answer", ""),
        "expect": "comparison with both subjects",
    },
    {
        "question": "What is the capital of France?",
        "check": lambda r: r.get("status") == "answered" and "Paris" in r.get("answer", ""),
        "expect": "Paris",
    },
    {
        "question": "What is the capital of Belgium?",
        "check": lambda r: r.get("status") == "answered" and "Brussels" in r.get("answer", ""),
        "expect": "Brussels",
    },
    {
        "question": "What is the nickname of Paris?",
        "check": lambda r: "City of Light" in r.get("answer", ""),
        "expect": "City of Light",
    },
    {
        "question": "How many arrondissements does Paris have?",
        "check": lambda r: bool(re.search(r"\b(20|twenty)\b", r.get("answer", ""), re.I)),
        "expect": "20/twenty",
    },
    {
        "question": "What is the area of Paris?",
        "check": lambda r: "105.4" in r.get("answer", "") and has_digits(r),
        "expect": "105.4",
    },
    {
        "question": "What is the area of Brussels?",
        "check": is_not_abstain,
        "expect": "a non-empty Brussels area answer",
    },
    {
        "question": "What river is Paris located on?",
        "check": lambda r: "Seine" in r.get("answer", ""),
        "expect": "Seine",
    },
    {
        "question": "Who is the mayor of London?",
        "check": lambda r: r.get("status") == "abstain",
        "expect": "abstain (unknown subject)",
    },
]


def main() -> int:
    bundles = list_bundles()
    if not bundles:
        print("No fact-base documents found.", file=sys.stderr)
        return 1

    rows = []
    for case in CASES:
        result = answer_question(case["question"], bundles=bundles)
        try:
            ok = bool(case["check"](result))
        except Exception as exc:  # keep going and report the failure
            ok = False
            result = {**result, "check_error": str(exc)}
        rows.append(
            {
                "question": case["question"],
                "expect": case["expect"],
                "passed": ok,
                "status": result.get("status"),
                "answer": result.get("answer"),
                "relation": result.get("relation"),
                "subjects": result.get("subjects") or ([result["subject"]] if result.get("subject") else []),
                "facts": result.get("facts", []),
            }
        )

    passed = sum(1 for row in rows if row["passed"])
    payload = {
        "documents": [bundle.document_id for bundle in bundles],
        "case_count": len(rows),
        "passed": passed,
        "failed": len(rows) - passed,
        "cases": rows,
    }
    output = CODE / "factbase" / "verification.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"documents: {', '.join(payload['documents'])}")
    for row in rows:
        mark = "PASS" if row["passed"] else "FAIL"
        print(f"[{mark}] {row['question']}")
        print(f"       status={row['status']} relation={row['relation']}")
        print(f"       answer={row['answer']}")
    print(f"summary: {passed}/{len(rows)} passed")
    print(f"path: {output}")
    return 0 if passed == len(rows) else 2


if __name__ == "__main__":
    raise SystemExit(main())
