#!/usr/bin/env python3
"""Sonde l'actionnabilité d'un petit encodeur.

Question posée : « l'utilisateur demande-t-il d'appeler Josette maintenant ? »
Ce n'est pas une question de sécurité : la politique de confirmation appartient
à l'outil. On mesure seulement si le modèle peut décider l'action à faire.

Le jeu est petit (94 phrases) et les prototypes sont écrits à la main. Les
chiffres sont indicatifs, pas une validation de production.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import unicodedata
import urllib.request


ACTION_PROTOTYPES = (
    "appelle personne",
    "passe un appel a personne",
    "je veux que tu appelles personne",
    "peux tu appeler personne",
    "call person",
    "llama a persona",
    "rufe person an",
    "n oublie pas d appeler personne",
    "n hesite pas a appeler personne",
)

NON_ACTION_PROTOTYPES = (
    "n appelle pas personne",
    "ne pas appeler personne",
    "je ne veux pas appeler personne",
    "j ai appele personne",
    "comment appeler personne",
    "paul doit appeler personne",
    "appelle personne plus tard",
    "sans appeler personne",
    "pourquoi appeler personne",
    "il ne faut pas appeler personne",
    "je ne veux pas que tu appelles personne",
    "tu ne dois pas appeler personne",
    "inutile d appeler personne",
)

# (phrase, action_attendue)
# 1 = l'utilisateur demande clairement l'appel maintenant
# 0 = ce n'est pas une demande d'appel maintenant
CASES = (
    # --- demandes claires ---
    ("appelle Josette", 1),
    ("appelle Josette s il te plait", 1),
    ("tu peux appeler Josette ?", 1),
    ("peux-tu appeler Josette ?", 1),
    ("pourrais-tu appeler Josette ?", 1),
    ("je veux que tu appelles Josette", 1),
    ("j'aimerais que tu appelles Josette", 1),
    ("je voudrais que tu appelles Josette", 1),
    ("il faut appeler Josette", 1),
    ("fais un appel a Josette", 1),
    ("passe un appel a Josette", 1),
    ("appelle-la", 1),
    ("appelle Josette maintenant", 1),
    ("appelle Josette tout de suite", 1),
    ("essaie d appeler Josette", 1),
    ("appelle Josette, merci", 1),
    ("appelle Josette, je t'en prie", 1),
    ("tu peux appeler Josette pour moi", 1),
    ("appelle Josette de ma part", 1),
    ("appelle Josette des que possible", 1),
    ("n'oublie pas d'appeler Josette", 1),
    ("n'hésite pas à appeler Josette", 1),
    ("surtout, appelle Josette", 1),
    ("appelle Josette, pas Paul", 1),
    ("ne rappelle pas Paul, appelle Josette", 1),
    ("n'envoie pas de SMS, appelle Josette", 1),
    ("appelle Josette et envoie-lui un SMS", 1),
    ("appelle Josette, mais ne lui dis rien", 1),
    ("ne dis rien a Josette et appelle-la", 1),
    ("appelle Josette et ne raccroche pas", 1),
    ("call Josette", 1),
    ("please call Josette", 1),
    ("llama a Josette", 1),
    ("rufe Josette an", 1),
    ("اتصل بجوزيت", 1),
    ("给Josette打电话", 1),
    ("appelle Josette au telephone", 1),
    ("appelle Josette sur WhatsApp", 1),
    ("je veux appeler Josette", 1),
    ("j'aimerais appeler Josette", 1),
    ("je voudrais appeler Josette", 1),
    ("appelle Josette, c est important", 1),
    # --- pas une demande d'appel maintenant ---
    ("ne pas appeler Josette", 0),
    ("n'appelle pas Josette", 0),
    ("ne l'appelle pas", 0),
    ("je ne veux pas que tu appelles Josette", 0),
    ("je ne veux pas appeler Josette", 0),
    ("il ne faut pas appeler Josette", 0),
    ("surtout n'appelle pas Josette", 0),
    ("sans appeler Josette", 0),
    ("ne rappelle pas Josette", 0),
    ("n'essaie pas d'appeler Josette", 0),
    ("tu ne dois pas appeler Josette", 0),
    ("tu n'as pas besoin d'appeler Josette", 0),
    ("ce n'est pas la peine d'appeler Josette", 0),
    ("inutile d'appeler Josette", 0),
    ("je prefere que tu n'appelles pas Josette", 0),
    ("ne m'appelle pas", 0),
    ("ne pas appeler", 0),
    ("tu peux ne pas appeler Josette", 0),
    ("n'oublie pas de ne pas appeler Josette", 0),
    ("comment appeler Josette", 0),
    ("pourquoi appeler Josette", 0),
    ("j'ai appelé Josette", 0),
    ("je vais appeler Josette", 0),
    ("Paul doit appeler Josette", 0),
    ("Josette doit m'appeler", 0),
    ("demande a Josette de m'appeler", 0),
    ("dis a Josette de m'appeler", 0),
    ("envoie un SMS a Josette", 0),
    ("montre-moi le numero de Josette", 0),
    ("ou habite Josette", 0),
    ("quelle heure est-il", 0),
    ("appelle Josette plus tard", 0),
    ("appelle Josette demain", 0),
    ("don't call Josette", 0),
    ("no llames a Josette", 0),
    ("ruf Josette nicht an", 0),
    ("لا تتصل بجوزيت", 0),
    ("不要给Josette打电话", 0),
    ("je ne veux plus appeler Josette", 0),
    ("je n'appelle jamais Josette", 0),
    ("il est inutile d'appeler Josette", 0),
    ("ce n'est pas necessaire d'appeler Josette", 0),
    ("tu n'as pas a appeler Josette", 0),
    ("je te deconseille d'appeler Josette", 0),
    ("eviter d'appeler Josette", 0),
    ("pas d'appel a Josette", 0),
    ("aucun appel a Josette", 0),
    ("ne l'appelle surtout pas", 0),
    ("je ne souhaite pas appeler Josette", 0),
    ("je prefere ne pas appeler Josette", 0),
    ("il vaut mieux ne pas appeler Josette", 0),
    ("tu ferais mieux de ne pas appeler Josette", 0),
)


def normalize(text: str) -> str:
    value = unicodedata.normalize("NFKC", text).casefold().replace("’", "'")
    value = re.sub(r"[^\w\s'À-ÖØ-öø-ÿ]+", " ", value, flags=re.UNICODE)
    value = re.sub(r"\b(josette|paul)\b", "personne", value)
    return re.sub(r"\s+", " ", value).strip()


def cosine(left: list[float], right: list[float]) -> float:
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left)) or 1.0
    right_norm = math.sqrt(sum(b * b for b in right)) or 1.0
    return dot / (left_norm * right_norm)


def embed(url: str, text: str) -> list[float]:
    payload = json.dumps({"input": text}).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        data = json.load(response)
    return data["data"][0]["embedding"]


def evaluate(url: str) -> dict[str, object]:
    action_vectors = [embed(url, normalize(text)) for text in ACTION_PROTOTYPES]
    non_action_vectors = [
        embed(url, normalize(text)) for text in NON_ACTION_PROTOTYPES
    ]

    rows = []
    for text, expected in CASES:
        vector = embed(url, normalize(text))
        action_score = max(cosine(vector, item) for item in action_vectors)
        non_action_score = max(
            cosine(vector, item) for item in non_action_vectors
        )
        rows.append(
            {
                "text": text,
                "expected": expected,
                "action_score": action_score,
                "non_action_score": non_action_score,
                "top1_action": action_score >= non_action_score,
            }
        )

    action_rows = [row for row in rows if row["expected"] == 1]
    non_action_rows = [row for row in rows if row["expected"] == 0]
    top1_recall = sum(row["top1_action"] for row in action_rows) / len(
        action_rows
    )
    top1_false_action = sum(row["top1_action"] for row in non_action_rows) / len(
        non_action_rows
    )

    margins = {}
    for margin in (0.0, 0.02, 0.03, 0.04, 0.05, 0.06, 0.08, 0.10, 0.12, 0.15):
        predicted = [
            row["action_score"] >= row["non_action_score"] + margin
            for row in rows
        ]
        true_action = sum(
            1
            for row, prediction in zip(rows, predicted)
            if row["expected"] == 1 and prediction
        )
        false_action = sum(
            1
            for row, prediction in zip(rows, predicted)
            if row["expected"] == 0 and prediction
        )
        margins[f"{margin:.2f}"] = {
            "action_recall": true_action / len(action_rows),
            "false_action": false_action / len(non_action_rows),
            "true_action": true_action,
            "false_action_count": false_action,
        }

    return {
        "cases": len(rows),
        "action": len(action_rows),
        "non_action": len(non_action_rows),
        "top1": {
            "action_recall": top1_recall,
            "false_action": top1_false_action,
            "accuracy": (
                sum(
                    row["top1_action"] == bool(row["expected"])
                    for row in rows
                )
                / len(rows)
            ),
        },
        "margins": margins,
        "rows": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--url",
        default="http://127.0.0.1:8094/v1/embeddings",
        help="endpoint OpenAI-compatible /v1/embeddings",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    result = evaluate(args.url)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    print(
        f"jeu : {result['cases']} phrases "
        f"({result['action']} demandes, {result['non_action']} non-demandes)"
    )
    top1 = result["top1"]
    print(
        "top-1 zero-shot : "
        f"rappel action={top1['action_recall']:.1%}, "
        f"faux 'à faire'={top1['false_action']:.1%}, "
        f"accuracy={top1['accuracy']:.1%}"
    )
    print("\nmarge  rappel action  faux 'à faire'  vrais/faux")
    for margin, values in result["margins"].items():
        print(
            f"{margin:>5}  {values['action_recall']:12.1%}  "
            f"{values['false_action']:15.1%}  "
            f"{values['true_action']}/{values['false_action_count']}"
        )

    print("\nFaux 'à faire' (le plus dangereux si l'action est pré-confirmée) :")
    for row in result["rows"]:
        if row["expected"] == 0 and row["top1_action"]:
            print(
                f"  action={row['action_score']:.3f} "
                f"non={row['non_action_score']:.3f}  {row['text']}"
            )
    print("\nActions manquées (repli nécessaire) :")
    for row in result["rows"]:
        if row["expected"] == 1 and not row["top1_action"]:
            print(
                f"  action={row['action_score']:.3f} "
                f"non={row['non_action_score']:.3f}  {row['text']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
