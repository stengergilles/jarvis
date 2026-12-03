#!/usr/bin/env python3
"""Banc v1 : match prompt → prompt par frame, sans détection d'outil.

La mémoire est un fixture statique. Le matcher ne lit jamais les trajectoires.
Il compare le frame du prompt courant au frame du prompt validé.

Prérequis :
    python3 -m venv /tmp/opencode/jarvis-v1
    /tmp/opencode/jarvis-v1/bin/pip install -r requirements.txt
    /tmp/opencode/jarvis-v1/bin/python -m spacy download fr_core_news_md

Lancement :
    /tmp/opencode/jarvis-v1/bin/python lab/replay-probe-v1/probe.py
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from frame import (
    Frame,
    Parser,
    exact_alias_match,
    extract_frame,
    match_frames,
)


def memory_frame(entry: dict) -> Frame:
    return Frame(text=entry["canonical_prompt"], **entry["frame"])


def run_case(
    case: dict,
    memory: list[dict],
    parser: Parser,
    use_exact: bool = True,
) -> dict:
    text = case["text"]
    doc = parser(text)
    query = extract_frame(doc, text)

    exact = exact_alias_match(text, query.slots, memory) if use_exact else None
    if exact is not None:
        decision = "replay"
        entry_id = exact["id"]
        reason = "exact/alias"
        candidates: list[tuple[str, str]] = []
    else:
        matches: list[dict] = []
        candidates = []
        for entry in memory:
            ok, candidate_reason = match_frames(memory_frame(entry), query)
            if ok:
                matches.append(entry)
            else:
                candidates.append((entry["id"], candidate_reason))

        if len(matches) == 1:
            decision = "replay"
            entry_id = matches[0]["id"]
            reason = "frame"
        elif len(matches) > 1:
            decision = "llm"
            entry_id = "—"
            reason = "ambigu: " + ", ".join(entry["id"] for entry in matches)
        else:
            decision = "llm"
            entry_id = "—"
            same_concept = [
                (candidate_id, candidate_reason)
                for candidate_id, candidate_reason in candidates
                if candidate_id
                and memory_by_id(memory)[candidate_id].get("frame", {}).get("concept")
                == query.concept
            ]
            if same_concept:
                reason = same_concept[0][1]
            elif query.concept == "unknown":
                reason = "concept inconnu"
            else:
                reason = "aucun frame"

    expected = case["expected"]
    if expected == "llm" and decision == "replay":
        status = "FAUX_REPLAY"
    elif expected == "replay" and decision == "llm":
        status = "MANQUÉ"
    else:
        status = "OK"

    return {
        **case,
        "decision": decision,
        "entry": entry_id,
        "reason": reason,
        "status": status,
        "frame": query.as_dict(),
        "candidates": candidates,
    }


def memory_by_id(memory: list[dict]) -> dict[str, dict]:
    return {entry["id"]: entry for entry in memory}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--fixture",
        default=str(Path(__file__).with_name("fixture.json")),
    )
    parser.add_argument(
        "--model",
        default="fr_core_news_md",
        help="modèle spaCy français",
    )
    parser.add_argument(
        "--no-exact",
        action="store_true",
        help="désactive le chemin exact/alias pour tester le frame seul",
    )
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    fixture = json.loads(Path(args.fixture).read_text())
    memory = fixture["memory"]
    cases = fixture["cases"]

    try:
        nlp = Parser(args.model)
    except Exception as exc:
        print(f"Impossible de charger le parser {args.model!r}: {exc}", file=sys.stderr)
        print(
            "Installe l'environnement avec requirements.txt puis "
            "`python -m spacy download fr_core_news_md`.",
            file=sys.stderr,
        )
        return 2

    rows = [
        run_case(case, memory, nlp, use_exact=not args.no_exact)
        for case in cases
    ]

    summary = {
        "total": len(rows),
        "faux_replay": sum(row["status"] == "FAUX_REPLAY" for row in rows),
        "manques": sum(row["status"] == "MANQUÉ" for row in rows),
        "ok": sum(row["status"] == "OK" for row in rows),
    }

    if args.json:
        print(
            json.dumps(
                {"summary": summary, "rows": rows},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    mode = "frame seul" if args.no_exact else "exact/alias + frame"
    print(f"modèle={args.model}  mode={mode}")
    print(
        f"{'statut':11s} {'attendu':7s} {'décision':8s} "
        f"{'entrée':26s} {'concept':22s} {'pol':8s} {'acte':9s} "
        f"{'action':9s}  raison"
    )
    for row in rows:
        frame = row["frame"]
        print(
            f"{row['status']:11s} {row['expected']:7s} {row['decision']:8s} "
            f"{row['entry']:26s} {frame['concept']:22s} {frame['polarity']:8s} "
            f"{frame['speech_act']:9s} {frame['actionability']:9s}  "
            f"{row['reason']:28s} {row['text']}"
        )

    print("\nRésumé")
    print(f"  total       : {summary['total']}")
    print(f"  OK          : {summary['ok']}")
    print(f"  faux replay : {summary['faux_replay']}  <-- critique")
    print(f"  manqués     : {summary['manques']}  <-- acceptable (fallback LLM)")

    if args.debug:
        print("\nFrames des cas en échec")
        for row in rows:
            if row["status"] == "OK":
                continue
            print(f"\n=== {row['text']} [{row['status']}]")
            print(json.dumps(row["frame"], ensure_ascii=False, indent=2))
            if row["candidates"]:
                print("candidats:")
                for candidate_id, reason in row["candidates"]:
                    print(f"  - {candidate_id}: {reason}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
