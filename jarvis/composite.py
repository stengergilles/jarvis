#!/usr/bin/env python3
"""Moteur de frames composites.

Un frame composite est une suite ordonnée de segments :
- action : un verbe d'action et ses rôles ;
- content : un contenu rapporté (dire, prévenir, informer) ;
- answer : une réponse directe ;
- condition : plus tard.

Le moteur ne connaît aucun outil. Il transforme une phrase en frame
sémantique, puis compare deux frames. La trajectoire reste opaque et portée
par la règle mémoire.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from .frame import (
    LEMMA_FIX,
    MODAL_LEMMAS,
    NEG_LEMMAS,
    PERSON_PRONOUNS,
    POLITE_RE,
    fix_lemma,
    get_parser,
    normalize,
)
from .lexicon import (
    ClauseAnalysis,
    ConstructionMatch,
    LexiconStore,
    _marker_key,
)

COMPOSITE_SCHEMA_VERSION = "composite-v1"

_ANAPHORA_PRONOUNS = set(PERSON_PRONOUNS) | {
    "lui",
    "leur",
    "elle",
    "il",
    "ils",
    "elles",
    "moi",
    "toi",
    "nous",
    "vous",
    "le",
    "la",
    "les",
    "l'",
    "l",
}

_PREV_CONTENT_VALUES = {
    "le contenu",
    "la contenu",
    "le resultat",
    "la reponse",
    "le",
    "la",
    "les",
    "ce contenu",
    "cette reponse",
    "le texte",
}

_HYPHEN_PRONOUN_RE = re.compile(
    r"(?i)-(lui|leur|moi|toi|nous|vous|le|la|les|y|en)\b"
)
_TRAILING_PUNCT_RE = re.compile(r"[\s.!?;:]+$")
_PATH_TOKEN_RE = re.compile(r"(?:[A-Za-z0-9_.-]+[/\\])*[A-Za-z0-9_.-]+\.[A-Za-z0-9]+$")


def _looks_like_path_token(token: Any) -> bool:
    return bool(_PATH_TOKEN_RE.fullmatch(str(token.text or "").strip()))


class CompositeFrameError(RuntimeError):
    """Erreur de découpage ou de canonicalisation."""


class MissingVerb(CompositeFrameError):
    def __init__(self, text: str) -> None:
        super().__init__(f"verbe absent: {text}")


class UnknownPredicate(CompositeFrameError):
    def __init__(self, lemma: str, text: str) -> None:
        self.lemma = lemma
        self.text = text
        super().__init__(
            "aucune construction ne couvre le verbe "
            f"{lemma!r} (prédicat inconnu) dans {text!r}"
        )


class AmbiguousPredicate(CompositeFrameError):
    def __init__(self, lemma: str, construction_ids: Iterable[str]) -> None:
        self.lemma = lemma
        self.construction_ids = tuple(construction_ids)
        super().__init__(
            "prédicat ambigu: "
            + lemma
            + " ("
            + ", ".join(self.construction_ids)
            + ")"
        )


@dataclass
class Segment:
    kind: str
    predicate: str
    args: dict[str, Any] = field(default_factory=dict)
    features: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "predicate": self.predicate,
            "args": copy.deepcopy(self.args),
            "features": copy.deepcopy(self.features),
        }

    @classmethod
    def from_dict(cls, payload: Any) -> "Segment | None":
        if not isinstance(payload, dict):
            return None
        kind = str(payload.get("kind") or "").strip()
        predicate = str(payload.get("predicate") or "").strip()
        if not kind or not predicate:
            return None
        args = payload.get("args")
        features = payload.get("features")
        return cls(
            kind=kind,
            predicate=predicate,
            args=copy.deepcopy(args) if isinstance(args, dict) else {},
            features=copy.deepcopy(features) if isinstance(features, dict) else {},
        )


@dataclass
class CompositeFrame:
    text: str
    segments: list[Segment] = field(default_factory=list)
    relations: list[dict[str, Any]] = field(default_factory=list)
    features: dict[str, Any] = field(default_factory=dict)
    version: str = COMPOSITE_SCHEMA_VERSION
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "version": self.version,
            "segments": [segment.as_dict() for segment in self.segments],
            "relations": copy.deepcopy(self.relations),
            "features": copy.deepcopy(self.features),
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, payload: Any) -> "CompositeFrame | None":
        if not isinstance(payload, dict):
            return None
        text = str(payload.get("text") or "")
        if not text:
            return None
        raw_segments = payload.get("segments")
        if not isinstance(raw_segments, list):
            return None
        segments = [
            segment
            for segment in (Segment.from_dict(item) for item in raw_segments)
            if segment is not None
        ]
        if not segments:
            return None
        relations = payload.get("relations")
        features = payload.get("features")
        notes = payload.get("notes")
        return cls(
            text=text,
            segments=segments,
            relations=copy.deepcopy(relations)
            if isinstance(relations, list)
            else [],
            features=copy.deepcopy(features)
            if isinstance(features, dict)
            else {},
            version=str(payload.get("version") or COMPOSITE_SCHEMA_VERSION),
            notes=[str(item) for item in notes]
            if isinstance(notes, list)
            else [],
        )


# ---------------------------------------------------------------------------
# Analyse de surface
# ---------------------------------------------------------------------------


def effective_lemma(token: Any) -> str:
    lower = token.lower_
    if lower in LEMMA_FIX:
        return LEMMA_FIX[lower]
    return fix_lemma(token)


def _normalize_clause_text(text: str) -> str:
    value = _HYPHEN_PRONOUN_RE.sub(r" \1", str(text or ""))
    return re.sub(r"\s+", " ", value).strip()


_A_PREP_ACTIONS = {
    "annonce",
    "annoncer",
    "appelle",
    "appeler",
    "dis",
    "dire",
    "donne",
    "donner",
    "ecris",
    "ecrire",
    "envoie",
    "envoyer",
    "envoi",
    "informe",
    "informer",
    "passe",
    "passer",
    "previens",
    "prevenir",
    "rappelle",
    "rappeler",
}


def _normalize_unaccented_a(text: str) -> str:
    """Restaure ``à`` après un verbe d'action lorsque l'utilisateur écrit ``a``.

    Le parseur français prend ``a`` pour le verbe *avoir* et rate alors le
    destinataire (« envoie un sms a gilles »). On ne remplace que dans un
    voisinage d'action, jamais dans « il a faim » ou « Jarvis a un problème ».
    """
    words = str(text or "").split()
    if not words:
        return str(text or "")
    for index, word in enumerate(words):
        clean = word.strip(".,;:!?")
        if clean.casefold() != "a":
            continue
        before = {
            item.strip(".,;:!?").casefold()
            for item in words[max(0, index - 4) : index]
        }
        if not before & _A_PREP_ACTIONS:
            continue
        words[index] = "à" + word[len(clean) :]
    return " ".join(words)


def _has_verb_fragment(doc: Any, start_index: int) -> bool:
    for token in doc[start_index:]:
        if token.pos_ in {"VERB", "AUX"} and token.dep_ not in {
            "aux",
            "aux:pass",
        }:
            return True
        if token.lower_ in LEMMA_FIX:
            return True
    return False


def split_clauses(doc: Any, text: str) -> list[str]:
    """Découpe les coordinations explicites de premier niveau.

    On ne coupe pas sur un ``et`` qui se trouve dans une complétive
    (« que je vais être en retard et ... »), ni sur une coordination de
    groupes nominaux (« appelle Josette et Paul »). Le découpage reste une
    heuristique de surface : les constructions et les tests font le reste.
    """
    splits: list[tuple[int, int]] = []
    in_content = False
    for token in doc:
        lower = token.lower_
        if lower in {"que", "qu'", "qu"} and token.pos_ in {
            "SCONJ",
            "PRON",
            "CCONJ",
        }:
            in_content = True
        if token.pos_ == "PUNCT" and token.text in {".", "!", "?"}:
            in_content = False
            continue
        if in_content:
            continue
        if token.text == ";":
            splits.append((token.idx, token.idx + len(token.text)))
            continue
        if lower in {"et", "puis", "ensuite"} and token.pos_ in {
            "CCONJ",
            "ADV",
        }:
            if _has_verb_fragment(doc, token.i + 1):
                splits.append((token.idx, token.idx + len(token.text)))

    if not splits:
        return [_normalize_clause_text(text)]

    clauses: list[str] = []
    start = 0
    for split_start, split_end in splits:
        chunk = text[start:split_start].strip()
        if chunk:
            clauses.append(_normalize_clause_text(chunk))
        start = split_end
    tail = text[start:].strip()
    if tail:
        clauses.append(_normalize_clause_text(tail))
    return [clause for clause in clauses if clause]


def find_main_verb(doc: Any) -> Any | None:
    candidates: list[Any] = []
    seen: set[int] = set()
    for token in doc:
        if token.i in seen:
            continue
        if token.pos_ in {"VERB", "AUX"} and token.dep_ not in {
            "aux",
            "aux:pass",
        }:
            candidates.append(token)
            seen.add(token.i)
        elif token.lower_ in LEMMA_FIX and token.pos_ not in {
            "DET",
            "ADP",
            "CCONJ",
            "SCONJ",
            "PUNCT",
        }:
            candidates.append(token)
            seen.add(token.i)

    if not candidates:
        return None

    first = candidates[0]
    if effective_lemma(first) in MODAL_LEMMAS:
        for token in candidates[1:]:
            if (
                effective_lemma(token) not in MODAL_LEMMAS
                and token.pos_ in {"VERB", "AUX"}
            ):
                return token
        return first

    if first.pos_ == "AUX":
        for token in candidates[1:]:
            if token.pos_ == "VERB":
                return token
    return first


def _token_span_text(doc: Any, tokens: list[Any]) -> str:
    if not tokens:
        return ""
    start = tokens[0].idx
    end = tokens[-1].idx + len(tokens[-1].text)
    return re.sub(r"\s+", " ", doc.text[start:end]).strip()


_REPORT_INTRODUCERS = {
    "dis",
    "dit",
    "dire",
    "disant",
    "raconte",
    "racontant",
    "annonce",
    "annoncant",
    "informe",
    "informant",
    "previens",
    "prevenant",
    "ecris",
    "ecrivant",
}

_IMPLICIT_CONTENT_PUNCT = {":", ",", ";"}


def _next_content_token(doc: Any, index: int) -> int:
    """Saute la ponctuation et les tirets d'un contenu rapporté."""
    while index < len(doc) and (
        doc[index].pos_ == "PUNCT" or doc[index].is_space
    ):
        index += 1
    return index


_IMPLICIT_CONTENT_VERBS = {
    "annoncer",
    "ecrire",
    "envoyer",
    "informer",
    "prevenir",
}

_IMPLICIT_CONTENT_WORDS = {
    "courriel",
    "email",
    "mail",
    "message",
    "sms",
}


def _implicit_content_index(doc: Any, verb: Any) -> int | None:
    """Repère un contenu rapporté sans complétive explicite.

    « Envoie un SMS à Gilles dis-lui je serai en retard » ou
    « Envoie un SMS à Gilles : je serai en retard » n'ont pas de marqueur
    ``que``. Sans ce repérage, spaCy range « je » dans l'objet et « en
    retard » dans les prépositions, ce qui empêche de construire le contenu
    du SMS. On ne bascule en complétive implicite que si la suite contient
    réellement un verbe : « dis-lui bonjour » reste un objet simple.
    """
    if verb.i + 1 >= len(doc):
        return None
    text_words = set(normalize(doc.text).split())
    if (
        effective_lemma(verb) not in _IMPLICIT_CONTENT_VERBS
        and not text_words & _IMPLICIT_CONTENT_WORDS
    ):
        return None
    for token in doc[verb.i + 1 :]:
        lower = token.lower_
        if token.text in _IMPLICIT_CONTENT_PUNCT:
            index = _next_content_token(doc, token.i + 1)
            if _has_verb_fragment(doc, index):
                return index
            continue
        if lower not in _REPORT_INTRODUCERS:
            continue
        index = _next_content_token(doc, token.i + 1)
        if index < len(doc) and doc[index].lower_ in {"lui", "leur"}:
            index = _next_content_token(doc, index + 1)
        if _has_verb_fragment(doc, index):
            return index
    return None


def extract_arguments(doc: Any, verb: Any) -> ClauseAnalysis:
    """Extrait les arguments de surface d'une clause.

    On utilise les catégories génériques objet / objet indirect / syntagme
    prépositionnel / complétive. On ne dépend pas des étiquettes de
    dépendances de spaCy, qui sont instables sur les impératifs courts.
    """
    marker_index: int | None = None
    marker = ""
    for token in doc[verb.i + 1 :]:
        if token.lower_ in {"que", "qu'", "qu"}:
            marker_index = token.i
            marker = _marker_key(token.text)
            break

    implicit_index = (
        _implicit_content_index(doc, verb)
        if marker_index is None
        else None
    )
    boundary = (
        marker_index
        if marker_index is not None
        else implicit_index
        if implicit_index is not None
        else len(doc)
    )

    object_value = ""
    object_tokens: list[Any] = []
    indirect_value = ""
    indirect_tokens: list[Any] = []
    subject_value = ""
    prepositions: dict[str, str] = {}
    preposition_tokens: dict[str, list[Any]] = {}

    # Pronoms objets antéposés : « la prévenir », « le lire ».
    for token in doc[: verb.i]:
        lower = token.lower_
        if lower in {"le", "la", "les", "l'", "l"} and (
            token.pos_ == "PRON"
            or (
                token.i + 1 < len(doc)
                and doc[token.i + 1].i == verb.i
            )
        ):
            object_value = token.text
            object_tokens = [token]
        elif lower in {"lui", "leur"} and token.pos_ == "PRON":
            indirect_value = token.text
            indirect_tokens = [token]
        elif token.pos_ in {"PRON", "NOUN", "PROPN"} and not subject_value:
            subject_value = token.text

    index = verb.i + 1
    while index < boundary:
        token = doc[index]
        if token.pos_ == "PUNCT" or token.is_space:
            index += 1
            continue
        if token.pos_ == "ADP":
            prep = token.lemma_.lower() or token.lower_
            phrase_tokens: list[Any] = []
            cursor = index + 1
            while cursor < boundary:
                child = doc[cursor]
                if child.pos_ in {"ADP", "CCONJ", "PUNCT"}:
                    break
                if child.pos_ in {"VERB", "AUX"} and not _looks_like_path_token(
                    child
                ):
                    break
                phrase_tokens.append(child)
                cursor += 1
            if phrase_tokens:
                prepositions.setdefault(prep, _token_span_text(doc, phrase_tokens))
                preposition_tokens.setdefault(prep, phrase_tokens)
            index = cursor
            continue
        if token.pos_ == "PRON" and token.lower_ in {"lui", "leur"}:
            indirect_value = token.text
            indirect_tokens = [token]
            index += 1
            continue
        if token.pos_ in {
            "DET",
            "NOUN",
            "PROPN",
            "PRON",
            "ADJ",
            "NUM",
        } or _looks_like_path_token(token):
            phrase_tokens = []
            cursor = index
            while cursor < boundary:
                child = doc[cursor]
                if child.pos_ in {"ADP", "CCONJ", "PUNCT"}:
                    break
                if child.pos_ in {"VERB", "AUX"} and not _looks_like_path_token(
                    child
                ):
                    break
                phrase_tokens.append(child)
                cursor += 1
            if phrase_tokens:
                object_value = _token_span_text(doc, phrase_tokens)
                object_tokens = phrase_tokens
            index = cursor
            continue
        index += 1

    clause_value = ""
    if marker_index is not None:
        marker_token = doc[marker_index]
        content_start = marker_token.idx + len(marker_token.text)
        clause_value = _TRAILING_PUNCT_RE.sub(
            "", doc.text[content_start:].strip()
        ).strip()
    elif implicit_index is not None:
        content_start = doc[implicit_index].idx
        clause_value = _TRAILING_PUNCT_RE.sub(
            "", doc.text[content_start:].strip()
        ).strip()

    return ClauseAnalysis(
        text=doc.text,
        doc=doc,
        verb=verb,
        verb_lemma=effective_lemma(verb),
        verb_text=verb.text,
        object=object_value,
        object_tokens=object_tokens,
        indirect_object=indirect_value,
        indirect_tokens=indirect_tokens,
        subject=subject_value,
        prepositions=prepositions,
        preposition_tokens=preposition_tokens,
        clause=clause_value,
        marker=marker,
    )


# ---------------------------------------------------------------------------
# Features
# ---------------------------------------------------------------------------


def _features(doc: Any, verb: Any, text: str) -> dict[str, Any]:
    lower = normalize(text)
    negation = any(
        token.morph.get("Polarity") == ["Neg"]
        or token.lower_ in NEG_LEMMAS
        for token in doc
    )

    has_question = "?" in text or any(
        token.morph.get("PronType") == ["Int"] for token in doc
    )

    modality = "none"
    for token in doc:
        lemma = effective_lemma(token)
        if lemma == "pouvoir":
            modality = "ability"
            break
        if lemma in {"vouloir", "souhaiter", "aimer"}:
            modality = "desire"
            break
        if lemma in {"devoir", "falloir"}:
            modality = "obligation"
            break
        if lemma == "aller":
            modality = "future"
            break

    polite = bool(POLITE_RE.search(lower))
    starts_with_verb = bool(doc) and (
        doc[0].pos_ in {"VERB", "AUX"} or doc[0].lower_ in LEMMA_FIX
    )
    subject_before_verb = any(
        token.dep_ in {"nsubj", "nsubj:pass"} and token.i < verb.i
        for token in doc
    )
    imperative = (
        starts_with_verb and not has_question and not subject_before_verb
    )
    modal_request = any(
        effective_lemma(token) in {"pouvoir", "vouloir", "devoir", "falloir"}
        for token in doc
    ) and any(token.lower_ in {"tu", "vous"} for token in doc)
    infinitive_request = (
        verb.morph.get("VerbForm") == ["Inf"] and not subject_before_verb
    )
    request = imperative or polite or modal_request or infinitive_request

    if has_question:
        speech_act = "question"
    elif request:
        speech_act = "request"
    else:
        speech_act = "assertion"

    if verb.morph.get("Mood") == ["Imp"] or verb.morph.get("Tense") == ["Imp"]:
        tense = "present"
    elif verb.morph.get("Tense") == ["Past"]:
        tense = "past"
    elif verb.morph.get("Tense") == ["Fut"]:
        tense = "future"
    elif verb.morph.get("Tense") == ["Pres"]:
        tense = "present"
    elif verb.morph.get("Mood") == ["Cnd"]:
        tense = "conditional"
    elif verb.morph.get("VerbForm") == ["Inf"]:
        tense = "infinitive"
    else:
        tense = "unknown"

    # spaCy étiquette parfois l'impératif « lis » comme un passé selon le
    # token suivant. Un impératif sans sujet reste un ordre au présent.
    if imperative and not has_question:
        tense = "present"

    if speech_act == "question":
        actionability = "query"
    elif modality == "future" or tense == "future":
        actionability = "later"
    elif tense == "past":
        actionability = "past"
    elif speech_act == "request":
        actionability = "now"
    elif speech_act == "assertion":
        actionability = "statement"
    else:
        actionability = "unknown"

    voice = "passive" if any(
        token.morph.get("Voice") == ["Pass"]
        or token.dep_ in {"nsubj:pass", "aux:pass"}
        for token in doc
    ) else "active"

    return {
        "polarity": "negative" if negation else "positive",
        "speech_act": speech_act,
        "modality": modality,
        "tense": tense,
        "actionability": actionability,
        "voice": voice,
    }


def _features_compatible(
    memory: dict[str, Any], query: dict[str, Any]
) -> bool:
    if not memory or not query:
        return True
    for key in ("polarity", "speech_act", "actionability", "voice"):
        if memory.get(key) != query.get(key):
            return False
    if memory.get("modality") != query.get("modality"):
        if not (
            memory.get("modality") == "none"
            and query.get("modality") in {"ability", "desire"}
            and query.get("speech_act") == "request"
            and query.get("actionability") == "now"
        ):
            return False
    if memory.get("tense") != query.get("tense"):
        if not (
            memory.get("tense") == "present"
            and query.get("tense") in {"infinitive", "conditional"}
            and query.get("speech_act") == "request"
            and query.get("actionability") == "now"
        ):
            return False
    return True


# ---------------------------------------------------------------------------
# Extraction composite
# ---------------------------------------------------------------------------


class CompositeFrameExtractor:
    def __init__(
        self,
        lexicon: LexiconStore,
        *,
        parser: Any | None = None,
        use_candidates: bool = False,
    ) -> None:
        self.lexicon = lexicon
        self.parser = parser or get_parser()
        self.use_candidates = bool(use_candidates)

    def extract(self, text: str) -> CompositeFrame:
        raw_text = _normalize_unaccented_a(str(text or "").strip())
        if not raw_text:
            raise MissingVerb(raw_text)
        doc = self.parser(raw_text)
        clauses = split_clauses(doc, raw_text)
        segments: list[Segment] = []
        for clause_text in clauses:
            clause_doc = self.parser(clause_text)
            segments.append(self._extract_segment(clause_text, clause_doc))
        if not segments:
            raise MissingVerb(raw_text)

        _apply_previous_result(segments)
        _resolve_anaphora(segments)
        relations = _relations_for(segments)
        notes = ["multi-clause"] if len(segments) > 1 else []
        return CompositeFrame(
            text=raw_text,
            segments=segments,
            relations=relations,
            features=dict(segments[0].features),
            notes=notes,
        )

    def _extract_segment(self, clause_text: str, doc: Any) -> Segment:
        verb = find_main_verb(doc)
        if verb is None:
            # Une clause nominale (« capitale de la France ») ne porte pas
            # d'action : c'est une réponse statique. La traiter comme un
            # segment answer permet aux tours mixtes de rester couverts sans
            # inventer un verbe ni une construction.
            return Segment(
                kind="answer",
                predicate="answer",
                args={"content": clause_text},
                features={},
            )
        analysis = extract_arguments(doc, verb)
        matches = self.lexicon.match_clause(
            analysis, include_candidates=self.use_candidates
        )
        if not matches:
            raise UnknownPredicate(analysis.verb_lemma, clause_text)
        if len(matches) > 1:
            raise AmbiguousPredicate(
                analysis.verb_lemma,
                [match.construction.id for match in matches],
            )
        match: ConstructionMatch = matches[0]
        predicate = self.lexicon.predicates.get(match.construction.predicate)
        if predicate is None:
            raise UnknownPredicate(
                match.construction.predicate, clause_text
            )
        return Segment(
            kind=predicate.kind,
            predicate=predicate.name,
            args=dict(match.args),
            features=_features(doc, verb, clause_text),
        )


def analyze_clauses(
    text: str,
    *,
    parser: Any | None = None,
) -> list[dict[str, Any]]:
    """Analyse les clauses sans exiger de construction connue.

    Sert uniquement à fournir au LLM les indices de surface observés
    (lemme verbal, objet, prépositions, complétive). Aucun prédicat n'est
    résolu ici.
    """
    raw_text = _normalize_unaccented_a(str(text or "").strip())
    if not raw_text:
        return []
    parse = parser or get_parser()
    doc = parse(raw_text)
    clauses = split_clauses(doc, raw_text)
    result: list[dict[str, Any]] = []
    for clause_text in clauses:
        clause_doc = parse(clause_text)
        verb = find_main_verb(clause_doc)
        if verb is None:
            result.append(
                {
                    "text": clause_text,
                    "verb_lemma": "",
                    "verb_text": "",
                }
            )
            continue
        analysis = extract_arguments(clause_doc, verb)
        result.append(
            {
                "text": clause_text,
                "verb_lemma": analysis.verb_lemma,
                "verb_text": analysis.verb_text,
                "object": analysis.object,
                "indirect_object": analysis.indirect_object,
                "subject": analysis.subject,
                "prepositions": dict(analysis.prepositions),
                "clause": analysis.clause,
                "marker": analysis.marker,
            }
        )
    return result


def _apply_previous_result(segments: list[Segment]) -> None:
    for index, segment in enumerate(segments):
        if index == 0 or segment.predicate != "write":
            continue
        content = segment.args.get("content")
        if isinstance(content, str) and normalize(content) in _PREV_CONTENT_VALUES:
            segment.args["content"] = {
                "$prev": f"segments.{index - 1}.result"
            }


def _resolve_anaphora(segments: list[Segment]) -> None:
    for index, segment in enumerate(segments):
        for role, value in list(segment.args.items()):
            if not isinstance(value, str):
                continue
            if normalize(value) not in _ANAPHORA_PRONOUNS:
                continue
            reference = _previous_person(segments, index)
            if reference is None:
                continue
            previous_index, previous_role = reference
            segment.args[role] = {
                "$ref": f"segments.{previous_index}.args.{previous_role}"
            }


def _previous_person(
    segments: list[Segment], before: int
) -> tuple[int, str] | None:
    for index in range(before - 1, -1, -1):
        segment = segments[index]
        for role in ("patient", "recipient"):
            value = segment.args.get(role)
            if (
                isinstance(value, str)
                and value
                and normalize(value) not in _ANAPHORA_PRONOUNS
            ):
                return index, role
    return None


def _relations_for(segments: list[Segment]) -> list[dict[str, Any]]:
    relations: list[dict[str, Any]] = []
    for index in range(1, len(segments)):
        relations.append(
            {"type": "sequence", "source": index - 1, "target": index}
        )
    for index, segment in enumerate(segments):
        if index == 0:
            continue
        if segment.kind == "content":
            relations.append(
                {
                    "type": "reported_speech",
                    "source": index - 1,
                    "target": index,
                }
            )
        if segment.predicate == "write" and isinstance(
            segment.args.get("content"), dict
        ):
            if "$prev" in segment.args["content"]:
                relations.append(
                    {
                        "type": "content_from_previous",
                        "source": index - 1,
                        "target": index,
                    }
                )
    return relations


# ---------------------------------------------------------------------------
# Comparaison et templates
# ---------------------------------------------------------------------------


def _resolve_path(frame: CompositeFrame, path: str) -> Any:
    current: Any = frame
    for part in str(path or "").split("."):
        if isinstance(current, CompositeFrame):
            if part == "segments":
                current = current.segments
            elif part == "features":
                current = current.features
            elif part == "relations":
                current = current.relations
            else:
                return None
        elif isinstance(current, list):
            try:
                current = current[int(part)]
            except (ValueError, IndexError):
                return None
        elif isinstance(current, Segment):
            if part == "args":
                current = current.args
            elif part == "features":
                current = current.features
            elif part == "kind":
                current = current.kind
            elif part == "predicate":
                current = current.predicate
            else:
                return None
        elif isinstance(current, dict):
            current = current.get(part)
        else:
            return None
    return current


def _resolve_value(frame: CompositeFrame, value: Any) -> Any:
    if isinstance(value, dict) and "$ref" in value:
        return _resolve_value(frame, _resolve_path(frame, value["$ref"]))
    return value


def _set_path(frame: CompositeFrame, path: str, value: Any) -> None:
    parts = str(path or "").split(".")
    if not parts or parts[0] != "segments" or len(parts) < 4:
        raise ValueError(f"chemin de slot invalide: {path}")
    try:
        segment = frame.segments[int(parts[1])]
    except (ValueError, IndexError) as exc:
        raise ValueError(f"segment invalide: {path}") from exc
    if parts[2] != "args" or parts[3] not in segment.args:
        raise ValueError(f"argument inconnu: {path}")
    current = segment.args[parts[3]]
    if not isinstance(current, str):
        raise ValueError(f"slot non textuel: {path}")
    segment.args[parts[3]] = value


def bind_frame_slots(
    frame: CompositeFrame, slot_paths: dict[str, str]
) -> CompositeFrame:
    payload = copy.deepcopy(frame.as_dict())
    template = CompositeFrame.from_dict(payload)
    if template is None:
        raise ValueError("frame invalide")
    for path, slot in slot_paths.items():
        name = str(slot or "").lstrip("$")
        if not name:
            raise ValueError(f"slot invalide: {slot!r}")
        _set_path(template, path, f"${name}")
    return template


def frame_shape(frame: CompositeFrame) -> dict[str, Any]:
    return {
        "segments": [
            (
                segment.kind,
                segment.predicate,
                tuple(sorted(segment.args.keys())),
            )
            for segment in frame.segments
        ],
        "relations": [
            (
                relation.get("type"),
                relation.get("source"),
                relation.get("target"),
            )
            for relation in frame.relations
        ],
    }


def _values_equal(expected: Any, actual: Any) -> bool:
    if isinstance(expected, str) and isinstance(actual, str):
        return normalize(expected) == normalize(actual)
    return expected == actual


def match_composite(
    memory: CompositeFrame,
    query: CompositeFrame,
) -> tuple[bool, dict[str, str], str]:
    if memory.version != query.version:
        return False, {}, "version de frame différente"
    if len(memory.segments) != len(query.segments):
        return False, {}, "nombre de segments différent"
    if not _features_compatible(memory.features, query.features):
        return False, {}, "features incompatibles"
    if memory.relations != query.relations:
        return False, {}, "relations différentes"

    bindings: dict[str, str] = {}
    for index, (memory_segment, query_segment) in enumerate(
        zip(memory.segments, query.segments)
    ):
        if memory_segment.kind != query_segment.kind:
            return False, {}, f"type de segment {index} différent"
        if memory_segment.predicate != query_segment.predicate:
            return False, {}, f"prédicat {index} différent"
        if set(memory_segment.args) != set(query_segment.args):
            return False, {}, f"rôles {index} différents"

        for role, expected_raw in memory_segment.args.items():
            actual_raw = query_segment.args.get(role)
            expected = _resolve_value(memory, expected_raw)
            actual = _resolve_value(query, actual_raw)
            if expected is None or actual is None:
                return False, {}, f"argument {index}.{role} absent"

            if isinstance(expected, str) and re.fullmatch(r"\$\d+", expected):
                slot = expected[1:]
                actual_text = (
                    actual
                    if isinstance(actual, str)
                    else json.dumps(actual, ensure_ascii=False, sort_keys=True)
                )
                previous = bindings.get(slot)
                if previous is not None and not _values_equal(
                    previous, actual_text
                ):
                    return False, {}, f"slot {slot} incohérent"
                bindings[slot] = actual_text
                continue

            if isinstance(expected, dict) and "$prev" in expected:
                if expected != actual:
                    return False, {}, f"référence $prev différente en {index}.{role}"
                continue

            if not _values_equal(expected, actual):
                return False, {}, f"argument {index}.{role} différent"

    return True, bindings, ""
