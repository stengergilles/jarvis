#!/usr/bin/env python3
"""Sonde l'extraction de concepts depuis une réponse LLM directe.

Le serveur d'embeddings doit être lancé séparément (voir README.md).
Ce test ne fait que proposer un concept ; il ne valide rien et n'exécute
aucun outil.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import unicodedata
import urllib.request


CONCEPTS = {
    "contacts.lookup_phone": (
        "numero de telephone de personne",
        "telephone de personne",
        "coordonnees de personne",
    ),
    "contacts.lookup_address": (
        "adresse de personne",
        "ou habite personne",
        "domicile de personne",
    ),
    "phone.call": (
        "appeler personne",
        "passer un appel a personne",
    ),
    "sms.send": (
        "envoyer un sms a personne",
        "envoyer un message a personne",
    ),
    "email.send": (
        "envoyer un email a personne",
        "envoyer un courriel a personne",
    ),
    "weather": (
        "meteo",
        "temps qu il fait",
        "temperature",
    ),
    "battery": (
        "niveau de batterie",
        "pourcentage de batterie",
        "autonomie",
    ),
    "files.read": (
        "lire un fichier",
        "contenu d un fichier",
    ),
    "calendar": (
        "rendez vous",
        "agenda",
        "calendrier",
    ),
}

ANSWERS = {
    "Le numero de Josette est le 06 12 34 56 78.": "contacts.lookup_phone",
    "Josette habite au 12 rue des Lilas.": "contacts.lookup_address",
    "J'ai envoye un SMS a Josette.": "sms.send",
    "J'ai envoye un courriel a Josette.": "email.send",
    "Il fait 12 degres et il pleut.": "weather",
    "La batterie est a 80 pour cent.": "battery",
    "Le fichier notes.txt contient trois lignes.": "files.read",
    "Ton rendez-vous est demain a 14 heures.": "calendar",
    "J'appelle Josette maintenant.": "phone.call",
}


def normalize(text: str) -> str:
    value = unicodedata.normalize("NFKC", text).casefold().replace("’", "'")
    value = re.sub(r"[^\w\s'À-ÖØ-öø-ÿ]+", " ", value, flags=re.UNICODE)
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


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--url",
        default="http://127.0.0.1:8094/v1/embeddings",
        help="endpoint OpenAI-compatible /v1/embeddings",
    )
    args = parser.parse_args()

    concept_vectors = {
        name: [embed(args.url, normalize(text)) for text in texts]
        for name, texts in CONCEPTS.items()
    }
    correct = 0
    for answer, expected in ANSWERS.items():
        vector = embed(args.url, normalize(answer))
        scores = {
            name: max(cosine(vector, item) for item in vectors)
            for name, vectors in concept_vectors.items()
        }
        top = sorted(scores.items(), key=lambda item: item[1], reverse=True)[:3]
        if top[0][0] == expected:
            correct += 1
        rendered = ", ".join(f"{name}={score:.3f}" for name, score in top)
        print(f"attendu={expected:24} top={rendered}")

    print(f"\nconcept correct en tête : {correct}/{len(ANSWERS)}")
    print("Ces concepts sont des propositions de revue, jamais des activations.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
