from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .intent_llm import (
    ALLOWED_INTENTS,
    build_intent_prompt,
    extract_intent,
)
from .text import clean_subject

_POC_PATH = Path(__file__).resolve().parent / "data" / "intent_poc.json"


@dataclass(frozen=True)
class IntentCase:
    id: str
    text: str
    expected_intent: str
    expected_topic: str = ""
    check_topic: bool = True


@dataclass(frozen=True)
class IntentCaseResult:
    case: IntentCase
    intent: str = ""
    topic: str = ""
    confidence: float = 0.0
    raw: str = ""
    error: str = ""
    duration_s: float = 0.0

    @property
    def intent_ok(self) -> bool:
        if not self.intent:
            return False
        if self.case.id.startswith("c") and self.case.expected_intent:
            # Les contrôles vérifient seulement que ce n'est pas une
            # explication : le modèle peut hésiter entre fact et other.
            return self.intent != "explain"
        return self.intent == self.case.expected_intent

    @property
    def topic_ok(self) -> bool:
        if not self.case.check_topic:
            return True
        expected = clean_subject(self.case.expected_topic)
        return bool(expected) and self.topic == expected

    @property
    def canonical_key(self) -> str:
        return f"{self.intent}:{self.topic}" if self.intent else ""


@dataclass(frozen=True)
class IntentPocReport:
    backend: str
    model: str
    results: tuple[IntentCaseResult, ...] = field(default_factory=tuple)
    error: str = ""

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def intent_correct(self) -> int:
        return sum(1 for result in self.results if result.intent_ok)

    @property
    def topic_total(self) -> int:
        return sum(
            1
            for result in self.results
            if result.case.expected_intent == "explain"
            and result.case.check_topic
        )

    @property
    def topic_correct(self) -> int:
        return sum(
            1
            for result in self.results
            if result.case.expected_intent == "explain"
            and result.case.check_topic
            and result.topic_ok
        )

    @property
    def canonical_correct(self) -> int:
        return sum(
            1
            for result in self.results
            if result.intent_ok and result.topic_ok
        )

    @property
    def mean_duration_s(self) -> float:
        if not self.results:
            return 0.0
        return sum(result.duration_s for result in self.results) / len(
            self.results
        )


def load_intent_cases(path: str | Path | None = None) -> list[IntentCase]:
    target = Path(path) if path is not None else _POC_PATH
    payload = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError("le fichier POC doit contenir une liste")
    cases: list[IntentCase] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        expected = str(item.get("expected_intent") or "").strip().lower()
        if not text or expected not in ALLOWED_INTENTS:
            continue
        cases.append(
            IntentCase(
                id=str(item.get("id") or len(cases) + 1),
                text=text,
                expected_intent=expected,
                expected_topic=str(item.get("expected_topic") or ""),
                check_topic=bool(item.get("check_topic", True)),
            )
        )
    return cases


def run_intent_poc(
    client: Any,
    *,
    cases: list[IntentCase] | None = None,
    max_tokens: int = 900,
) -> IntentPocReport:
    raw_complete = getattr(client, "complete_raw", None)
    if not callable(raw_complete):
        return IntentPocReport(
            backend=getattr(client, "backend", "?"),
            model=str(getattr(client, "model_hint", "?")),
            error="POC disponible uniquement avec un backend API one-shot",
        )
    if hasattr(client, "api_key") and not str(
        getattr(client, "api_key", "")
    ).strip():
        return IntentPocReport(
            backend=getattr(client, "backend", "?"),
            model=str(getattr(client, "model_hint", "?")),
            error="clé API absente",
        )
    selected = cases if cases is not None else load_intent_cases()
    results: list[IntentCaseResult] = []
    for case in selected:
        started = time.monotonic()
        try:
            result = extract_intent(
                client,
                case.text,
                max_tokens=max_tokens,
            )
            results.append(
                IntentCaseResult(
                    case=case,
                    intent=result.intent,
                    topic=result.topic,
                    confidence=result.confidence,
                    duration_s=time.monotonic() - started,
                )
            )
        except Exception as exc:
            results.append(
                IntentCaseResult(
                    case=case,
                    error=f"{type(exc).__name__}: {exc}",
                    duration_s=time.monotonic() - started,
                )
            )
    return IntentPocReport(
        backend=getattr(client, "backend", "?"),
        model=str(getattr(client, "model_hint", "?")),
        results=tuple(results),
    )


def format_intent_poc(report: IntentPocReport) -> str:
    if report.error:
        return f"POC intention impossible: {report.error}"
    lines = [
        f"POC intention · {report.backend} · {report.model}",
        f"Questions: {report.total}",
        f"Intention correcte: {report.intent_correct}/{report.total}",
        f"Thème correct (explications): "
        f"{report.topic_correct}/{report.topic_total}",
        f"Clé canonique complète: {report.canonical_correct}/{report.total}",
        f"Temps moyen: {report.mean_duration_s:.2f}s",
        "",
    ]
    for result in report.results:
        case = result.case
        if result.error:
            lines.append(f"✗ {case.id} · {case.text}")
            lines.append(f"  erreur: {result.error}")
            continue
        status = "✓" if result.intent_ok and result.topic_ok else "✗"
        expected = (
            f"{case.expected_intent}:{clean_subject(case.expected_topic)}"
            if case.check_topic
            else f"{case.expected_intent}:*"
        )
        lines.append(
            f"{status} {case.id} · attendu {expected} · "
            f"obtenu {result.canonical_key} · confiance {result.confidence:.2f}"
        )
        if not result.topic_ok:
            lines.append(
                f"  thème attendu {clean_subject(case.expected_topic)!r}, "
                f"obtenu {result.topic!r}"
            )
    return "\n".join(lines)
