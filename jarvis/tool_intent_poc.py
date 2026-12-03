from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

from .frame import get_parser
from .text import normalize_text

_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)
POSITIVE_THRESHOLD = 0.60
NEGATIVE_MARGIN = 0.12

TOOL_INTENTS: tuple[tuple[str, str], ...] = (
    ("open_url", "ouvrir une URL ou un site web dans le navigateur"),
    ("open_app", "lancer une application Android"),
    ("call", "passer un appel téléphonique à un contact"),
    ("sms_send", "envoyer un SMS ou un message à un contact"),
    ("battery_read", "lire le niveau et l'état de la batterie"),
    ("wifi_read", "lire le réseau Wi-Fi, l'IP ou la connectivité"),
    ("weather", "obtenir la météo actuelle ou les prévisions"),
    ("news", "lire les actualités récentes"),
)


@dataclass(frozen=True)
class ToolCase:
    id: str
    text: str
    expected: tuple[str, ...]


TOOL_CASES: tuple[ToolCase, ...] = (
    ToolCase("u1", "Ouvre https://example.com", ("open_url",)),
    ToolCase("u2", "Va sur le site lemonde.fr", ("open_url",)),
    ToolCase("a1", "Lance YouTube", ("open_app",)),
    ToolCase("a2", "Ouvre l'application Gmail", ("open_app",)),
    ToolCase("c1", "Appelle Josette", ("call",)),
    ToolCase("c2", "Téléphone à Paul", ("call",)),
    ToolCase("s1", "Envoie un SMS à Marie pour lui dire que j'arrive", ("sms_send",)),
    ToolCase("s2", "Écris à Gilles : je serai en retard", ("sms_send",)),
    ToolCase("b1", "Quelle est ma batterie ?", ("battery_read",)),
    ToolCase("b2", "Combien de batterie reste-t-il ?", ("battery_read",)),
    ToolCase("w1", "Quel est mon réseau Wi-Fi ?", ("wifi_read",)),
    ToolCase("w2", "Donne-moi mon adresse IP", ("wifi_read",)),
    ToolCase("m1", "Quel temps fait-il à Paris ?", ("weather",)),
    ToolCase("m2", "Météo à Lyon demain", ("weather",)),
    ToolCase("n1", "Les dernières actualités sur la France", ("news",)),
    ToolCase("n2", "Lis les news", ("news",)),
    ToolCase("x1", "Quel est le prix d'un avion ?", ()),
    ToolCase("x2", "C'est quoi un avion ?", ()),
    ToolCase("x3", "C'est quoi une application ?", ()),
    ToolCase("x4", "Explique-moi la photosynthèse", ()),
    ToolCase("x5", "Quelle est la capitale de la France ?", ()),
    ToolCase("x6", "Qui a inventé l'avion ?", ()),
    ToolCase("x7", "Quelle est la vitesse d'un avion ?", ()),
    ToolCase("x8", "Appelle Marie et envoie-lui un SMS", ("call", "sms_send")),
)


@dataclass(frozen=True)
class ToolCatalog:
    intent: str
    positives: tuple[str, ...]
    negatives: tuple[str, ...] = ()
    error: str = ""


@dataclass(frozen=True)
class ToolCaseResult:
    case: ToolCase
    predicted: tuple[str, ...]
    scores: dict[str, float] = field(default_factory=dict)

    @property
    def exact(self) -> bool:
        return set(self.predicted) == set(self.case.expected)


@dataclass(frozen=True)
class ToolPocReport:
    backend: str
    model: str
    catalogs: tuple[ToolCatalog, ...]
    results: tuple[ToolCaseResult, ...]
    generation_seconds: float = 0.0
    error: str = ""

    @property
    def exact_correct(self) -> int:
        return sum(1 for result in self.results if result.exact)

    @property
    def false_positives(self) -> list[tuple[str, str]]:
        errors: list[tuple[str, str]] = []
        for result in self.results:
            for intent in result.predicted:
                if intent not in result.case.expected:
                    errors.append((result.case.id, f"{result.case.text} → {intent}"))
        return errors

    @property
    def false_negatives(self) -> list[tuple[str, str]]:
        errors: list[tuple[str, str]] = []
        for result in self.results:
            for intent in result.case.expected:
                if intent not in result.predicted:
                    errors.append((result.case.id, f"{result.case.text} → manque {intent}"))
        return errors

    def intent_metrics(self) -> dict[str, tuple[int, int, int]]:
        metrics: dict[str, list[int]] = {
            intent: [0, 0, 0] for intent, _description in TOOL_INTENTS
        }
        for result in self.results:
            for intent in set(result.case.expected) | set(result.predicted):
                if intent not in metrics:
                    continue
                expected = intent in result.case.expected
                predicted = intent in result.predicted
                if expected and predicted:
                    metrics[intent][0] += 1
                elif predicted:
                    metrics[intent][1] += 1
                elif expected:
                    metrics[intent][2] += 1
        return {key: tuple(value) for key, value in metrics.items()}


def build_tool_examples_prompt(
    intent: str,
    description: str,
) -> str:
    return (
        "Tu prépares les exemples d'un classifieur d'intentions d'outils pour "
        "un agent personnel francophone.\n"
        "Réponds uniquement avec un objet JSON, sans texte autour.\n\n"
        f"Intention: {intent}\n"
        f"Description: {description}\n\n"
        "Génère:\n"
        '- 10 paraphrases positives: des demandes utilisateur explicites qui '
        "doivent activer cette intention, avec des verbes et des ordres de "
        "mots variés.\n"
        '- 8 paraphrases négatives proches: questions de définition ou de '
        "fait, autres actions, ou mentions du nom sans action explicite.\n"
        "Les négatifs ne doivent pas être des demandes de cette intention.\n"
        "Ne réponds jamais aux exemples, ne les explique pas.\n\n"
        'Schéma: {"positives":["..."],"negatives":["..."]}\n'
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


def parse_tool_examples(raw: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    text = str(raw or "").strip()
    match = _JSON_OBJECT_RE.search(text)
    if match is None:
        raise ValueError("aucun objet JSON dans la réponse")
    payload = json.loads(match.group(0))
    if not isinstance(payload, dict):
        raise ValueError("la réponse n'est pas un objet JSON")
    positives = _string_list(payload.get("positives"))
    negatives = _string_list(payload.get("negatives"))
    if not positives:
        raise ValueError("aucun exemple positif")
    return positives, negatives


def generate_tool_catalog(
    client: Any,
    intent: str,
    description: str,
    *,
    max_tokens: int = 700,
) -> ToolCatalog:
    raw_complete = getattr(client, "complete_raw", None)
    if not callable(raw_complete):
        return ToolCatalog(
            intent=intent,
            positives=(),
            error="backend sans complétion one-shot",
        )
    try:
        completion = raw_complete(
            build_tool_examples_prompt(intent, description),
            max_tokens=max_tokens,
            temperature=0.0,
        )
        content = completion.get("content") if isinstance(completion, dict) else ""
        positives, negatives = parse_tool_examples(str(content or ""))
        return ToolCatalog(
            intent=intent,
            positives=positives,
            negatives=negatives,
        )
    except Exception as exc:
        return ToolCatalog(
            intent=intent,
            positives=(),
            error=f"{type(exc).__name__}: {exc}",
        )


def _tokens(doc: Any) -> set[str]:
    values: set[str] = set()
    for token in doc:
        if token.is_stop or token.is_punct or token.is_space:
            continue
        key = normalize_text(token.lemma_ or token.text)
        if len(key) > 1:
            values.add(key)
    return values


def _score(
    query_doc: Any,
    query_tokens: set[str],
    example_doc: Any,
    example_tokens: set[str],
) -> float:
    if not query_tokens or not example_tokens:
        return 0.0
    union = query_tokens | example_tokens
    jaccard = len(query_tokens & example_tokens) / len(union) if union else 0.0
    try:
        cosine = max(0.0, float(query_doc.similarity(example_doc)))
    except Exception:
        cosine = 0.0
    return (0.55 * jaccard) + (0.45 * cosine)


def run_tool_intent_poc(
    client: Any,
    *,
    catalogs: tuple[ToolCatalog, ...] | None = None,
    max_tokens: int = 700,
) -> ToolPocReport:
    backend = getattr(client, "backend", "?")
    model = str(getattr(client, "model_hint", "?"))
    if hasattr(client, "api_key") and not str(
        getattr(client, "api_key", "")
    ).strip():
        return ToolPocReport(
            backend=backend,
            model=model,
            catalogs=(),
            results=(),
            error="clé API absente",
        )
    started_generation = time.monotonic()
    if catalogs is None:
        catalogs = tuple(
            generate_tool_catalog(
                client,
                intent,
                description,
                max_tokens=max_tokens,
            )
            for intent, description in TOOL_INTENTS
        )
    generation_seconds = time.monotonic() - started_generation
    available = {
        catalog.intent: catalog
        for catalog in catalogs
        if catalog.positives
    }
    if not available:
        errors = "; ".join(
            f"{catalog.intent}: {catalog.error}"
            for catalog in catalogs
        )
        return ToolPocReport(
            backend=backend,
            model=model,
            catalogs=catalogs,
            results=(),
            generation_seconds=generation_seconds,
            error=f"aucun catalogue généré ({errors})",
        )
    try:
        parser = get_parser()
    except Exception as exc:
        return ToolPocReport(
            backend=backend,
            model=model,
            catalogs=catalogs,
            results=(),
            generation_seconds=generation_seconds,
            error=f"spaCy indisponible: {exc}",
        )

    prepared: dict[str, tuple[list[Any], list[Any]]] = {}
    for intent, catalog in available.items():
        prepared[intent] = (
            [parser(text) for text in catalog.positives],
            [parser(text) for text in catalog.negatives],
        )
    results: list[ToolCaseResult] = []
    for case in TOOL_CASES:
        query_doc = parser(case.text)
        query_tokens = _tokens(query_doc)
        scores: dict[str, float] = {}
        predicted: list[str] = []
        for intent, (positive_docs, negative_docs) in prepared.items():
            positive_score = max(
                (
                    _score(
                        query_doc,
                        query_tokens,
                        doc,
                        _tokens(doc),
                    )
                    for doc in positive_docs
                ),
                default=0.0,
            )
            negative_score = max(
                (
                    _score(
                        query_doc,
                        query_tokens,
                        doc,
                        _tokens(doc),
                    )
                    for doc in negative_docs
                ),
                default=0.0,
            )
            scores[intent] = positive_score - negative_score
            if (
                positive_score >= POSITIVE_THRESHOLD
                and positive_score - negative_score >= NEGATIVE_MARGIN
            ):
                predicted.append(intent)
        results.append(
            ToolCaseResult(
                case=case,
                predicted=tuple(predicted),
                scores=scores,
            )
        )
    return ToolPocReport(
        backend=backend,
        model=model,
        catalogs=catalogs,
        results=tuple(results),
        generation_seconds=generation_seconds,
    )


def format_tool_intent_poc(report: ToolPocReport) -> str:
    if report.error:
        return f"POC outils impossible: {report.error}"
    lines = [
        f"POC outils · {report.backend} · {report.model}",
        f"Intentions: {len(TOOL_INTENTS)} · cas: {len(report.results)}",
        f"Catalogues générés: "
        f"{sum(1 for c in report.catalogs if c.positives)}/"
        f"{len(report.catalogs)}",
        f"Generation: {report.generation_seconds:.1f}s",
        f"Ensemble exact: {report.exact_correct}/{len(report.results)}",
        "",
    ]
    metrics = report.intent_metrics()
    for intent, (tp, fp, fn) in metrics.items():
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        lines.append(
            f"{intent:12} · TP={tp} FP={fp} FN={fn} "
            f"P={precision:.2f} R={recall:.2f}"
        )
    if report.false_positives:
        lines.append("")
        lines.append("Faux positifs:")
        for case_id, detail in report.false_positives[:20]:
            lines.append(f"- {case_id} · {detail}")
    if report.false_negatives:
        lines.append("")
        lines.append("Faux négatifs:")
        for case_id, detail in report.false_negatives[:20]:
            lines.append(f"- {case_id} · {detail}")
    return "\n".join(lines)
