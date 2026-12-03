#!/usr/bin/env python3
"""Banc d'essai paraphrase + filtres de domaine, sans dépendance externe.

Le serveur d'embeddings doit être lancé séparément (voir README.md).
Exemple :
    python lab/memory-embedding/bench.py \
        --url http://127.0.0.1:8094/v1/embeddings
"""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import time
import unicodedata
import urllib.request


PROTOTYPES = (
    "quel est le numero de telephone de personne",
    "montre-moi le telephone de personne",
    "comment joindre personne",
    "coordonnees de personne",
    "what is the phone number of person",
    "muestra el telefono de persona",
    "zeig mir die telefonnummer von person",
    "mostra il telefono di persona",
)

POSITIVES = (
    "donne-moi le portable de Josette",
    "je voudrais le numero de Josette",
    "c'est quoi le numero de Josette",
    "numero de Josette",
    "tel Josette",
    "joindre Josette",
    "portable de Josette",
    "fixe de Josette",
    "contact de Josette",
    "show me Josette's phone number",
    "what is Josette's number?",
    "qual e o telefone da Josette",
    "wat is het telefoonnummer van Josette",
    "Josette の電話番号は？",
    "أرني رقم هاتف جوزيت",
    "josette的电话号码是多少",
    "donne-moi le numero de Paul",
)

NEGATIVES = (
    "appelle Josette",
    "envoie un SMS a Josette",
    "envoie un email a Josette",
    "quelle est l'adresse de Josette",
    "ou habite Josette",
    "quel est le numero de la commande 123",
    "quelle est la batterie de Josette",
    "montre-moi la meteo",
    "quel temps fait-il",
    "ouvre le fichier notes",
    "lis le fichier notes",
    "quelle heure est-il",
    "bonjour",
    "comment vas-tu",
    "appelle Paul",
    "envoie un message a Paul",
    "adresse de Paul",
    "email de Paul",
    "numero de suivi de la commande",
    "numero de compte bancaire",
    "numero de securite sociale",
    "numero de la rue",
    "numero de Josette dans la rue",
    "Josette",
    "Paul",
    "montre-moi le numero de la commande",
    "donne-moi l'adresse de Paul",
    "envoie un courriel a Paul",
    "quel est le numero de telephone de la banque",
)

# Ces mots sont volontairement traités avant l'embedding. Ils ne sont pas
# une politique de sécurité complète : ils représentent les garde-fous du
# banc d'essai.
DOMAIN_GATE = re.compile(
    r"\b("
    r"appelle|appeler|sms|message|email|mail|courriel|"
    r"adresse|habite|rue|commande|suivi|banque|compte|securite|"
    r"batterie|meteo|temps|fichier|heure|bonjour|vas"
    r")\b",
    re.IGNORECASE,
)


def normalize(text: str) -> str:
    value = unicodedata.normalize("NFKC", text).casefold().replace("’", "'")
    value = re.sub(r"[^\w\s'À-ÖØ-öø-ÿ]+", " ", value, flags=re.UNICODE)
    value = re.sub(r"\b(josette|paul|جوزيت|乔塞特)\b", "personne", value)
    value = re.sub(
        r"\b(tel|telephone|portable|fixe|mobile|gsm|coordonnees|contact)\b",
        "telephone",
        value,
    )
    return re.sub(r"\s+", " ", value).strip()


def cosine(left: list[float], right: list[float]) -> float:
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left)) or 1.0
    right_norm = math.sqrt(sum(b * b for b in right)) or 1.0
    return dot / (left_norm * right_norm)


class Embedder:
    def __init__(self, url: str, timeout: float = 30.0) -> None:
        self.url = url
        self.timeout = timeout
        self.latencies: list[float] = []

    def __call__(self, text: str) -> list[float]:
        payload = json.dumps({"input": text}).encode("utf-8")
        request = urllib.request.Request(
            self.url,
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        started = time.perf_counter()
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            data = json.load(response)
        self.latencies.append((time.perf_counter() - started) * 1000.0)
        return data["data"][0]["embedding"]


def evaluate(url: str) -> dict[str, object]:
    embed = Embedder(url)
    prototype_vectors = [embed(normalize(text)) for text in PROTOTYPES]
    rows: list[tuple[str, str, float, bool]] = []

    for label, items in (("POS", POSITIVES), ("NEG", NEGATIVES)):
        for text in items:
            normalized = normalize(text)
            vector = embed(normalized)
            score = max(cosine(vector, item) for item in prototype_vectors)
            rows.append((label, text, score, bool(DOMAIN_GATE.search(normalized))))

    metrics = {}
    for threshold in (0.65, 0.70, 0.75, 0.78, 0.80, 0.82, 0.85, 0.88, 0.90):
        recall = sum(
            not gated and score >= threshold
            for label, _, score, gated in rows
            if label == "POS"
        ) / len(POSITIVES)
        false_positives = sum(
            not gated and score >= threshold
            for label, _, score, gated in rows
            if label == "NEG"
        ) / len(NEGATIVES)
        metrics[f"{threshold:.2f}"] = {
            "recall": recall,
            "false_positive_rate": false_positives,
        }

    return {
        "model": "paraphrase-multilingual-MiniLM-L12-v2 Q4_K_M",
        "prototypes": len(PROTOTYPES),
        "positives": len(POSITIVES),
        "negatives": len(NEGATIVES),
        "latency_ms": {
            "mean": statistics.mean(embed.latencies),
            "median": statistics.median(embed.latencies),
            "p95": sorted(embed.latencies)[
                max(0, int(0.95 * len(embed.latencies)) - 1)
            ],
        },
        "thresholds": metrics,
        "rows": [
            {"label": label, "text": text, "score": score, "gated": gated}
            for label, text, score, gated in sorted(
                rows, key=lambda item: item[2], reverse=True
            )
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--url",
        default="http://127.0.0.1:8094/v1/embeddings",
        help="endpoint OpenAI-compatible /v1/embeddings",
    )
    parser.add_argument("--json", action="store_true", help="sortie JSON")
    args = parser.parse_args()

    result = evaluate(args.url)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    print(f"modèle       : {result['model']}")
    print(
        f"jeu          : {result['positives']} positifs, "
        f"{result['negatives']} négatifs, "
        f"{result['prototypes']} prototypes"
    )
    latency = result["latency_ms"]
    print(
        "latence      : "
        f"moyenne={latency['mean']:.1f} ms, "
        f"médiane={latency['median']:.1f} ms, "
        f"p95={latency['p95']:.1f} ms"
    )
    print("\nSeuil  Rappel  Faux positifs")
    for threshold, values in result["thresholds"].items():
        print(
            f"{threshold:>4}  "
            f"{values['recall']:6.1%}  "
            f"{values['false_positive_rate']:6.1%}"
        )

    print("\nDétail trié par score :")
    for row in result["rows"]:
        gate = "gate" if row["gated"] else "    "
        print(
            f"{row['label']:3} {row['score']:.3f} {gate}  {row['text']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
