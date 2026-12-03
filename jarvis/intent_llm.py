from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from .text import clean_subject

ALLOWED_INTENTS = {"explain", "fact", "action", "other"}
_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)


class IntentError(RuntimeError):
    """Extraction d'intention impossible ou hors schéma."""


@dataclass(frozen=True)
class IntentResult:
    intent: str
    topic: str
    confidence: float
    positives: tuple[str, ...] = ()
    negatives: tuple[str, ...] = ()
    raw: str = ""


def build_intent_prompt(text: str) -> str:
    return (
        "Tu es un extracteur d'intention pour un agent personnel francophone.\n"
        "Réponds uniquement avec un objet JSON, sans texte autour.\n\n"
        "Schéma:\n"
        '{"intent":"explain|fact|action|other","topic":"...",'
        '"positives":["..."],"negatives":["..."],"confidence":0.0}\n\n'
        "Règles:\n"
        "- explain: demande d'expliquer, décrire, définir ou comprendre un "
        "sujet (même si la formulation est familière ou inversée).\n"
        "- fact: demande une valeur factuelle précise (capitale, date, "
        "nombre, identité).\n"
        "- action: demande d'effectuer une action sur l'appareil ou "
        "l'environnement.\n"
        "- other: aucune des catégories précédentes.\n"
        "- topic: sujet principal, sans article initial, en minuscules, "
        "sans accents. Pour une définition de la photosynthèse, topic vaut "
        "photosynthese.\n"
        "- positives: 5 à 10 formulations utilisateur équivalentes, avec "
        "des verbes et des ordres de mots variés, qui doivent déclencher la "
        "même intention. Ne mets jamais la réponse.\n"
        "- negatives: 8 à 12 formulations proches mais qui ne doivent pas "
        "déclencher cette intention. Inclus explicitement, quand le sujet le "
        "permet, des questions de prix/coût, quantité, vitesse, taille, "
        "date, lieu, inventeur, fonctionnement, comparaison, avantages ou "
        "inconvénients, et au moins une question hors sujet.\n"
        "- Les négatifs doivent rester des questions utilisateur, pas des "
        "réponses ni des commentaires.\n"
        "- Ne réponds jamais à la question elle-même.\n\n"
        f"Question:\n{text}\n"
    )


def _string_list(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return ()
    return tuple(
        str(item).strip()
        for item in value
        if str(item).strip()
    )


def parse_intent_response(raw: str) -> IntentResult:
    text = str(raw or "").strip()
    match = _JSON_OBJECT_RE.search(text)
    if match is None:
        raise IntentError("aucun objet JSON dans la réponse")
    try:
        payload = json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        raise IntentError(f"JSON invalide: {exc}") from exc
    if not isinstance(payload, dict):
        raise IntentError("la réponse n'est pas un objet JSON")
    intent = str(payload.get("intent") or "").strip().lower()
    if intent not in ALLOWED_INTENTS:
        raise IntentError(f"intention invalide: {intent or '(vide)'}")
    topic = clean_subject(str(payload.get("topic") or ""))
    try:
        confidence = float(payload.get("confidence") or 0.0)
    except (TypeError, ValueError):
        confidence = 0.0
    return IntentResult(
        intent=intent,
        topic=topic,
        confidence=max(0.0, min(1.0, confidence)),
        positives=_string_list(payload.get("positives")),
        negatives=_string_list(payload.get("negatives")),
        raw=text,
    )


def extract_intent(
    client: Any,
    text: str,
    *,
    max_tokens: int = 900,
) -> IntentResult:
    raw_complete = getattr(client, "complete_raw", None)
    if not callable(raw_complete):
        raise IntentError("backend sans complétion one-shot")
    completion = raw_complete(
        build_intent_prompt(text),
        max_tokens=max_tokens,
        temperature=0.0,
    )
    content = (
        completion.get("content") if isinstance(completion, dict) else ""
    )
    return parse_intent_response(str(content or ""))
