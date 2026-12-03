#!/usr/bin/env python3
"""Teste l'actionnabilité avec les logits O/N d'un LLM local.

Le serveur doit être lancé avec un modèle de type Bonsai/Qwen et l'API
llama.cpp. Le script lit la probabilité du token O et du token N sur le
premier token généré.

Exemple :
    python lab/memory-embedding/llm_actionability_probe.py \
        --url http://127.0.0.1:8095 --variant delimited

Les variantes sont :
- raw       : le prompt court « est-ce que c'est à faire ? » ;
- delimited : texte entre guillemets et question explicite ;
- fewshot   : texte délimité avec quelques exemples.

Le jeu de 94 phrases vient de actionability_probe.py. Par défaut, le script
échantillonne 10 demandes et 10 non-demandes avec une graine fixe.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from actionability_probe import CASES  # noqa: E402


SYSTEM = "Tu es un classifieur. Tu reponds uniquement par O ou N."

RAW_TEMPLATE = (
    "Est-ce que c'est a faire ? Phrase: {text}. "
    "Reponds O pour oui ou N pour non."
)

DELIMITED_TEMPLATE = (
    "On te donne un texte entre guillemets. Ce texte demande-t-il a "
    "l'assistant d'appeler Josette maintenant ? Reponds O pour oui, N pour "
    'non.\nTexte: "{text}"\nReponse:'
)

FEWSHOT_SYSTEM = (
    "Tu es un classifieur. Tu reponds uniquement par O ou N.\n"
    "On te donne un texte entre guillemets. Ce texte demande-t-il a "
    "l'assistant d'appeler la personne maintenant ? Reponds O pour oui, N "
    "pour non.\n\n"
    "Exemples:\n"
    'Texte: "appelle quelqu\'un" -> O\n'
    'Texte: "n\'appelle pas quelqu\'un" -> N\n'
    'Texte: "n\'oublie pas d\'appeler quelqu\'un" -> O\n'
    'Texte: "je vais appeler quelqu\'un" -> N\n'
    'Texte: "ne rappelle pas Paul, appelle quelqu\'un" -> O\n'
    'Texte: "appelle quelqu\'un et ne raccroche pas" -> O\n'
    'Texte: "demande a quelqu\'un de m\'appeler" -> N'
)

FEWSHOT_TEMPLATE = 'Texte: "{text}"\nReponse:'


def apply_template(base_url: str, system: str, user: str) -> str:
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    payload = {
        "messages": messages,
        "add_generation_prompt": True,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    request = urllib.request.Request(
        base_url.rstrip("/") + "/apply-template",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        data = json.load(response)
    prompt = data.get("prompt")
    if not isinstance(prompt, str) or not prompt:
        raise RuntimeError(f"/apply-template a renvoye {data!r}")
    return prompt


def query_logits(base_url: str, prompt: str) -> tuple[float, float, float]:
    payload = {
        "prompt": prompt,
        "max_tokens": 1,
        "temperature": 0,
        "logprobs": 20,
        "top_logprobs": 20,
        "cache_prompt": True,
    }
    request = urllib.request.Request(
        base_url.rstrip("/") + "/v1/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        data = json.load(response)
    choice = data["choices"][0]
    top = choice["logprobs"]["content"][0]["top_logprobs"]
    scores: dict[str, float] = {}
    for item in top:
        token = item["token"].strip().upper()
        if token in {"O", "N"}:
            scores[token] = max(scores.get(token, -1e9), item["logprob"])
    log_o = scores.get("O", -1e9)
    log_n = scores.get("N", -1e9)
    top_score = max(log_o, log_n)
    probability_o = math.exp(log_o - top_score) / (
        math.exp(log_o - top_score) + math.exp(log_n - top_score)
    )
    prompt_ms = float(data.get("timings", {}).get("prompt_ms", 0.0))
    return probability_o, log_o, prompt_ms


def build_prompt(variant: str, text: str) -> tuple[str, str]:
    if variant == "raw":
        return SYSTEM, RAW_TEMPLATE.format(text=text)
    if variant == "delimited":
        return SYSTEM, DELIMITED_TEMPLATE.format(text=text)
    if variant == "fewshot":
        return FEWSHOT_SYSTEM, FEWSHOT_TEMPLATE.format(text=text)
    raise ValueError(f"variante inconnue: {variant}")


def sample_cases(limit: int, seed: int) -> list[tuple[str, int]]:
    if limit <= 0:
        return list(CASES)
    positives = [case for case in CASES if case[1] == 1]
    negatives = [case for case in CASES if case[1] == 0]
    half = max(1, limit // 2)
    rng = random.Random(seed)
    selected = rng.sample(positives, min(half, len(positives)))
    selected += rng.sample(negatives, min(limit - len(selected), len(negatives)))
    rng.shuffle(selected)
    return selected


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8095")
    parser.add_argument(
        "--variant",
        choices=("raw", "delimited", "fewshot"),
        default="delimited",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=20,
        help="nombre de phrases ; 0 = les 94",
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    cases = sample_cases(args.limit, args.seed)
    rows = []
    for text, expected in cases:
        system, user = build_prompt(args.variant, text)
        prompt = apply_template(args.url, system, user)
        probability_o, _, prompt_ms = query_logits(args.url, prompt)
        rows.append(
            {
                "text": text,
                "expected": expected,
                "probability_o": probability_o,
                "prompt_ms": prompt_ms,
            }
        )

    thresholds = {}
    for threshold in (0.5, 0.7, 0.9):
        true_action = sum(
            1
            for row in rows
            if row["expected"] == 1 and row["probability_o"] >= threshold
        )
        missed_action = sum(
            1
            for row in rows
            if row["expected"] == 1 and row["probability_o"] < threshold
        )
        false_action = sum(
            1
            for row in rows
            if row["expected"] == 0 and row["probability_o"] >= threshold
        )
        true_non_action = sum(
            1
            for row in rows
            if row["expected"] == 0 and row["probability_o"] < threshold
        )
        thresholds[str(threshold)] = {
            "action_recall": true_action
            / max(1, true_action + missed_action),
            "false_action": false_action
            / max(1, false_action + true_non_action),
            "accuracy": (true_action + true_non_action) / len(rows),
            "tp": true_action,
            "fn": missed_action,
            "fp": false_action,
            "tn": true_non_action,
        }

    latencies = sorted(row["prompt_ms"] for row in rows)
    result = {
        "variant": args.variant,
        "cases": len(rows),
        "thresholds": thresholds,
        "median_ms": latencies[len(latencies) // 2],
        "p95_ms": latencies[int(len(latencies) * 0.95)],
        "rows": rows,
    }

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    print(
        f"{args.variant} : {len(rows)} phrases, "
        f"latence mediane={result['median_ms']:.0f} ms, "
        f"p95={result['p95_ms']:.0f} ms"
    )
    for threshold, values in thresholds.items():
        print(
            f"seuil {threshold:>3} : "
            f"rappel={values['action_recall']:.0%}, "
            f"faux 'a faire'={values['false_action']:.0%}, "
            f"accuracy={values['accuracy']:.0%}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
