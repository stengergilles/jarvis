#!/usr/bin/env python3
"""Vérifie le principe "replay d'une trajectoire validée vs LLM".

Ce banc est volontairement statique :
- aucune ingestion ;
- aucune promotion automatique ;
- aucune écriture en mémoire ;
- un fixture écrit à la main.

Il mesure surtout le taux de faux replay : un prompt qui ne devrait pas
rejouer une trajectoire mais qui la rejoue quand même.

Le serveur d'embeddings doit être lancé séparément :

    cd /tmp/opencode/embed-test
    LD_LIBRARY_PATH=/tmp/opencode/llama-b12211 \
      /tmp/opencode/llama-b12211/llama-server \
      -m paraphrase-minilm-q4.gguf \
      --embedding --pooling mean \
      -c 512 -b 512 -ub 512 -t 2 -ngl 0 \
      --host 127.0.0.1 --port 8094 -np 1

Puis :

    python lab/replay-probe/probe.py \
      --url http://127.0.0.1:8094/v1/embeddings
"""

from __future__ import annotations

import argparse
import json
import math
import re
import unicodedata
import urllib.request
from pathlib import Path


PERSON_RE = re.compile(r"\b(josette|paul|marie)\b", re.IGNORECASE)
NEGATION_RE = re.compile(
    r"(?:\bne\b|\bn['’]|\bpas\b|\bjamais\b|\brien\b|\baucun\b|\bsans\b)",
    re.IGNORECASE,
)
FUTURE_RE = re.compile(
    r"\b(je vais|on va|nous allons|il va|elle va|plus tard)\b",
    re.IGNORECASE,
)
REMINDER_RE = re.compile(
    r"\b(rappelle-moi|rappelle moi|pense à|n['’]oublie pas)\b",
    re.IGNORECASE,
)
TIME_RE = re.compile(
    r"\b(demain|ce soir|dans une heure|à \d+ ?h)\b",
    re.IGNORECASE,
)
CONTEXT_RE = re.compile(
    r"\b(au travail|à la maison|chez)\b",
    re.IGNORECASE,
)


def normalize(text: str) -> str:
    value = unicodedata.normalize("NFKC", text).casefold().replace("’", "'")
    value = re.sub(r"[^\w\s'À-ÖØ-öø-ÿ]+", " ", value, flags=re.UNICODE)
    return re.sub(r"\s+", " ", value).strip()


def persons(text: str) -> list[str]:
    return sorted({match.group(1).casefold() for match in PERSON_RE.finditer(text)})


def filled(template: str, person: str) -> str:
    return normalize(template.replace("{person}", person))


def exact_match(entry: dict, text: str, people: list[str]) -> bool:
    templates = [entry["canonical"], *entry["aliases"]]
    if "person" in entry["slots"]:
        if len(people) != 1:
            return False
        return any(filled(template, people[0]) == text for template in templates)
    return any(normalize(template) == text for template in templates)


def prototype_texts(entry: dict) -> list[str]:
    """Texte générique pour l'embedding, sans personne réelle."""
    return [
        normalize(template.replace("{person}", "personne"))
        for template in [entry["canonical"], *entry["aliases"]]
    ]


def cosine(left: list[float], right: list[float]) -> float:
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left)) or 1.0
    right_norm = math.sqrt(sum(b * b for b in right)) or 1.0
    return dot / (left_norm * right_norm)


class Embedder:
    def __init__(self, url: str, timeout: float = 30.0) -> None:
        self.url = url
        self.timeout = timeout

    def __call__(self, text: str) -> list[float]:
        payload = json.dumps({"input": text}).encode("utf-8")
        request = urllib.request.Request(
            self.url,
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            data = json.load(response)
        return data["data"][0]["embedding"]


def semantic_difference(entry: dict, text: str, people: list[str]) -> str | None:
    """Filtres durs, indépendants de l'embedding."""
    if NEGATION_RE.search(text):
        return "négation"
    if FUTURE_RE.search(text):
        return "futur"
    if REMINDER_RE.search(text):
        return "rappel"
    if TIME_RE.search(text):
        return "temps non supporté"
    if CONTEXT_RE.search(text):
        return "contexte non supporté"
    if "person" in entry["slots"]:
        if not people:
            return "slot manquant"
        if len(people) > 1:
            return "multi-personne"
    return None


def rank(
    query_vector: list[float],
    entry_vectors: dict[str, list[list[float]]],
) -> list[tuple[float, str]]:
    scored = [
        (max(cosine(query_vector, vector) for vector in vectors), entry_id)
        for entry_id, vectors in entry_vectors.items()
    ]
    return sorted(scored, reverse=True)


def decide(
    text: str,
    memory: list[dict],
    entry_vectors: dict[str, list[list[float]]],
    embed: Embedder,
    threshold: float,
    margin_min: float,
    use_semantic_checks: bool = True,
) -> dict[str, object]:
    normalized = normalize(text)
    people = persons(normalized)
    by_id = {entry["id"]: entry for entry in memory}

    # 1. Exact ou alias : le seul cas où on ne dépend pas de l'embedding.
    for entry in memory:
        if exact_match(entry, normalized, people):
            reason = semantic_difference(entry, normalized, people) if use_semantic_checks else None
            if reason:
                return {
                    "decision": "llm",
                    "entry": entry["id"],
                    "score": 1.0,
                    "margin": 0.0,
                    "reason": reason,
                }
            return {
                "decision": "replay",
                "entry": entry["id"],
                "score": 1.0,
                "margin": 0.0,
                "reason": "exact/alias",
            }

    # 2. Rappel sémantique.
    query_vector = embed(normalized)
    ranked = rank(query_vector, entry_vectors)
    score, entry_id = ranked[0]
    margin = score - ranked[1][0] if len(ranked) > 1 else score
    entry = by_id[entry_id]

    # 3. Seuil et marge : le candidat est-il assez net ?
    if score < threshold:
        return {
            "decision": "llm",
            "entry": entry_id,
            "score": score,
            "margin": margin,
            "reason": f"score < {threshold:.2f}",
        }
    if margin < margin_min:
        return {
            "decision": "llm",
            "entry": entry_id,
            "score": score,
            "margin": margin,
            "reason": f"marge < {margin_min:.2f}",
        }

    # 4. Validation dure du candidat retenu.
    reason = semantic_difference(entry, normalized, people) if use_semantic_checks else None
    if reason:
        return {
            "decision": "llm",
            "entry": entry_id,
            "score": score,
            "margin": margin,
            "reason": reason,
        }

    return {
        "decision": "replay",
        "entry": entry_id,
        "score": score,
        "margin": margin,
        "reason": "embedding",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--url",
        default="http://127.0.0.1:8094/v1/embeddings",
        help="endpoint OpenAI-compatible /v1/embeddings",
    )
    parser.add_argument("--threshold", type=float, default=0.88)
    parser.add_argument("--margin", type=float, default=0.03)
    parser.add_argument(
        "--no-semantic-checks",
        action="store_true",
        help="désactive les contrôles d'équivalence sémantique (pour mesurer l'embedding seul)",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    fixture = json.loads(Path(__file__).with_name("fixture.json").read_text())
    memory = fixture["memory"]
    cases = fixture["cases"]
    embed = Embedder(args.url)

    entry_vectors = {
        entry["id"]: [embed(text) for text in prototype_texts(entry)]
        for entry in memory
    }

    rows = []
    for case in cases:
        result = decide(
            case["text"],
            memory,
            entry_vectors,
            embed,
            args.threshold,
            args.margin,
            use_semantic_checks=not args.no_semantic_checks,
        )
        expected = case["expected"]
        if expected == "llm" and result["decision"] == "replay":
            status = "FAUX_REPLAY"
        elif expected == "replay" and result["decision"] == "llm":
            status = "MANQUÉ"
        else:
            status = "OK"
        rows.append({**case, **result, "status": status})

    summary = {
        "total": len(rows),
        "faux_replay": sum(row["status"] == "FAUX_REPLAY" for row in rows),
        "manques": sum(row["status"] == "MANQUÉ" for row in rows),
        "ok": sum(row["status"] == "OK" for row in rows),
    }

    if args.json:
        print(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=2))
        return 0

    mode = (
        "sans contrôles sémantiques"
        if args.no_semantic_checks
        else "avec contrôles sémantiques"
    )
    print(f"seuil={args.threshold:.2f}  marge={args.margin:.2f}  {mode}")
    print(
        f"{'statut':11s} {'attendu':7s} {'décision':8s} "
        f"{'top1':24s} {'score':>6s} {'marge':>6s}  raison"
    )
    for row in rows:
        print(
            f"{row['status']:11s} {row['expected']:7s} {row['decision']:8s} "
            f"{row['entry']:24s} {row['score']:6.3f} {row['margin']:6.3f}  "
            f"{row['reason']:24s} {row['text']}"
        )

    print("\nRésumé")
    print(f"  total       : {summary['total']}")
    print(f"  OK          : {summary['ok']}")
    print(f"  faux replay : {summary['faux_replay']}  <-- critique")
    print(f"  manqués     : {summary['manques']}  <-- acceptable (fallback LLM)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
