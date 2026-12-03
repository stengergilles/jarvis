#!/usr/bin/env python3
"""Boucle d'apprentissage du lexique composite.

Cette couche est volontairement indépendante du LLM : elle reçoit des
constructions candidates (produites plus tard par la validation) et exécute
les tests déterministes avant activation.

Flux :
    requête -> fallback (base vide)
    validation -> candidats -> tests -> activation
    requête suivante -> match déterministe
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from .composite import (
    AmbiguousPredicate,
    CompositeFrame,
    CompositeFrameError,
    CompositeFrameExtractor,
    bind_frame_slots,
    frame_shape,
    match_composite,
)
from .lexicon import LexiconStore


@dataclass(frozen=True)
class LearningAttempt:
    status: str
    text: str
    frame: CompositeFrame | None = None
    reason: str = ""

    @property
    def matched(self) -> bool:
        return self.status == "match"


@dataclass(frozen=True)
class LearnedRule:
    text: str
    frame: CompositeFrame
    slot_map: dict[str, str] = field(default_factory=dict)
    constructions: tuple[str, ...] = ()


@dataclass(frozen=True)
class ValidationResult:
    ok: bool
    reason: str = ""
    rule: LearnedRule | None = None
    frame: CompositeFrame | None = None


@dataclass(frozen=True)
class LearningMatch:
    rule: LearnedRule
    bindings: dict[str, str] = field(default_factory=dict)
    query: CompositeFrame | None = None


class LearningHarness:
    """Harnais de test de la boucle apprentissage -> activation -> match."""

    def __init__(
        self,
        lexicon: LexiconStore,
        *,
        parser: Any | None = None,
    ) -> None:
        self.lexicon = lexicon
        self.parser = parser
        self.extractor = CompositeFrameExtractor(
            lexicon, parser=parser, use_candidates=False
        )

    def attempt(self, text: str) -> LearningAttempt:
        try:
            frame = self.extractor.extract(text)
        except CompositeFrameError as exc:
            return LearningAttempt(
                status="fallback",
                text=str(text),
                reason=str(exc),
            )
        return LearningAttempt(status="match", text=str(text), frame=frame)

    def validate(
        self,
        request: str,
        constructions: Iterable[dict[str, Any]],
        *,
        slot_paths: dict[str, str],
        positives: Iterable[str] = (),
        negatives: Iterable[str] = (),
    ) -> ValidationResult:
        """Teste des constructions candidates puis les active.

        ``positives`` sont des paraphrases qui doivent produire la même forme
        de frame. ``negatives`` sont des phrases qui peuvent être valides
        seules mais ne doivent pas produire la même forme composite. Les
        négatifs propres aux constructions sont lus dans
        ``examples.negative``.
        """
        candidate_ids: list[str] = []
        try:
            for payload in constructions:
                candidate_ids.append(self.lexicon.add_candidate(payload))
        except Exception as exc:
            self._reject(candidate_ids)
            return ValidationResult(False, f"candidat invalide: {exc}")

        candidate_extractor = CompositeFrameExtractor(
            self.lexicon,
            parser=self.parser,
            use_candidates=True,
        )
        try:
            frame = candidate_extractor.extract(request)
        except AmbiguousPredicate as exc:
            self._reject(candidate_ids)
            return ValidationResult(False, f"ambiguïté: {exc}")
        except CompositeFrameError as exc:
            self._reject(candidate_ids)
            return ValidationResult(False, f"requête non couverte: {exc}")

        expected_shape = frame_shape(frame)

        for positive in positives:
            try:
                positive_frame = candidate_extractor.extract(positive)
            except CompositeFrameError as exc:
                self._reject(candidate_ids)
                return ValidationResult(
                    False, f"paraphrase refusée: {positive!r}: {exc}"
                )
            if frame_shape(positive_frame) != expected_shape:
                self._reject(candidate_ids)
                return ValidationResult(
                    False, f"paraphrase non équivalente: {positive!r}"
                )

        # Négatifs propres à chaque construction : une phrase comme
        # « prévenir un danger » ne doit pas être acceptée par la construction
        # « prévenir X que ... », même si elle est valide ailleurs.
        for construction in self.lexicon.constructions(
            include_candidates=True
        ):
            if construction.id not in candidate_ids:
                continue
            for negative in construction.examples.get("negative", []):
                try:
                    negative_frame = candidate_extractor.extract(negative)
                except CompositeFrameError:
                    continue
                if any(
                    segment.predicate == construction.predicate
                    for segment in negative_frame.segments
                ):
                    self._reject(candidate_ids)
                    return ValidationResult(
                        False,
                        f"négatif de construction accepté: {negative!r}",
                    )

        # Négatifs de règle composite : ils peuvent être valides seuls, mais
        # ne doivent pas produire la même forme que la règle apprise.
        for negative in negatives:
            try:
                negative_frame = candidate_extractor.extract(negative)
            except CompositeFrameError:
                continue
            if frame_shape(negative_frame) == expected_shape:
                self._reject(candidate_ids)
                return ValidationResult(
                    False, f"négatif accepté: {negative!r}"
                )

        try:
            template = bind_frame_slots(frame, slot_paths)
        except ValueError as exc:
            self._reject(candidate_ids)
            return ValidationResult(False, f"slots invalides: {exc}")

        activated: list[str] = []
        for construction_id in candidate_ids:
            if self.lexicon.activate(construction_id) is not None:
                activated.append(construction_id)
        if not activated:
            return ValidationResult(False, "aucune construction activée")

        rule = LearnedRule(
            text=str(request),
            frame=template,
            slot_map=dict(slot_paths),
            constructions=tuple(activated),
        )
        return ValidationResult(
            True,
            rule=rule,
            frame=frame,
        )

    def match(
        self,
        text: str,
        rules: Iterable[LearnedRule],
    ) -> LearningMatch | None:
        try:
            query = self.extractor.extract(text)
        except CompositeFrameError:
            return None

        matches: list[tuple[LearnedRule, dict[str, str]]] = []
        for rule in rules:
            ok, bindings, _reason = match_composite(rule.frame, query)
            if ok:
                matches.append((rule, bindings))
        if len(matches) != 1:
            return None
        rule, bindings = matches[0]
        return LearningMatch(rule=rule, bindings=bindings, query=query)

    def _reject(self, construction_ids: Iterable[str]) -> None:
        for construction_id in construction_ids:
            self.lexicon.reject(construction_id)
