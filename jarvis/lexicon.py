#!/usr/bin/env python3
"""Lexique de constructions pour le moteur composite.

Le lexique ne contient pas de phrases complètes ni de noms d'outils. Il
associe une construction de surface (verbe + arguments) à un prédicat
canonique et à ses rôles.

La base embarquée est volontairement vide. Les constructions sont ajoutées
par la boucle de validation : candidat -> tests déterministes -> activation.
Le lexique local est un overlay versionné, séparé de la base.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field, replace
from importlib import resources
from pathlib import Path
from typing import Any, Iterable

from .frame import (
    LEMMA_FIX,
    PERSON_PRONOUNS,
    normalize,
)

PREDICATE_RESOURCE = "predicates.json"
CONSTRUCTION_RESOURCE = "constructions.json"

ALLOWED_ARG_SOURCES = {
    "object",
    "indirect_object",
    "prepositional",
    "clause",
    "subject",
}
ALLOWED_STATUSES = {"candidate", "active", "deprecated", "rejected"}

_DETERMINERS = {
    "le",
    "la",
    "les",
    "l'",
    "l",
    "un",
    "une",
    "des",
    "du",
    "de",
    "d'",
    "d",
    "ce",
    "cet",
    "cette",
    "ces",
    "mon",
    "ma",
    "mes",
    "ton",
    "ta",
    "tes",
    "son",
    "sa",
    "ses",
    "notre",
    "nos",
    "votre",
    "vos",
    "leur",
    "leurs",
}

_PERSON_PRONOUNS = set(PERSON_PRONOUNS) | {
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

# Mots fréquents qui ne sont pas des personnes lorsqu'ils sont précédés d'un
# déterminant. Ce n'est pas une liste de synonymes : c'est uniquement un
# garde-fou de type pour les objets nus.
_NON_PERSON_NOUNS = {
    "danger",
    "problème",
    "probleme",
    "chose",
    "truc",
    "message",
    "sms",
    "texto",
    "contenu",
    "fichier",
    "note",
    "document",
    "dossier",
}

_MEDIUM_OBJECT_NOUNS = {"message", "mms", "sms", "texto"}


def _is_medium_object_value(value: str) -> bool:
    """Vrai pour « un SMS », « le message », « texto », etc."""
    tokens = [
        token
        for token in normalize(value).split()
        if token and token not in _DETERMINERS
    ]
    return bool(tokens) and all(
        token in _MEDIUM_OBJECT_NOUNS for token in tokens
    )

_PATH_RE = re.compile(r"(?:[A-Za-z0-9_.-]+[/\\])*[A-Za-z0-9_.-]+\.[A-Za-z0-9]+$")
_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)
_TRAILING_PATH_PUNCT = ".,;:!?)]}\"'"


def _resource_json(name: str) -> dict[str, Any]:
    path = resources.files("jarvis").joinpath("data", name)
    try:
        with path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except FileNotFoundError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _read_json(path: str | Path | None, resource_name: str) -> dict[str, Any]:
    if path is None:
        return _resource_json(resource_name)
    file_path = Path(path).expanduser()
    if not file_path.exists():
        return {}
    with file_path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    return payload if isinstance(payload, dict) else {}


def _as_str(value: Any) -> str:
    return str(value or "").strip()


def _as_str_list(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _marker_key(value: Any) -> str:
    text = _as_str(value).lower().replace("’", "'")
    if text in {"qu'", "qu"}:
        return "que"
    return text


def _content_tokens(tokens: Iterable[Any]) -> list[Any]:
    return [
        token
        for token in tokens
        if token.lower_ not in _DETERMINERS
        and token.pos_ not in {"DET", "ADP", "CCONJ", "SCONJ", "PUNCT"}
        and not token.is_punct
        and not token.is_space
    ]


def _is_person_value(value: str, tokens: Iterable[Any]) -> bool:
    value_norm = normalize(value)
    if not value_norm:
        return False
    if value_norm in _PERSON_PRONOUNS:
        return True

    token_list = list(tokens)
    content = _content_tokens(token_list)
    if not content:
        return False

    if len(content) == 1:
        token = content[0]
        if token.ent_type_ == "PER" or token.pos_ == "PROPN":
            return True
        if token.text[:1].isupper():
            return True
        has_determiner = any(
            token.lower_ in _DETERMINERS for token in token_list
        )
        if (
            not has_determiner
            and token.pos_ in {"ADJ", "NOUN", "PROPN", "PRON"}
            and token.lower_ not in _NON_PERSON_NOUNS
        ):
            # Prénoms minuscules : « josette » peut être étiqueté NOUN ou
            # ADJ selon la phrase (« gilles » dans « envoie a gilles »).
            return True
    return False


def _is_phone_value(value: str) -> bool:
    return bool(re.fullmatch(r"\+?[0-9][0-9 .-]{2,30}", value.strip()))


def _is_path_value(value: str) -> bool:
    text = value.strip()
    if not text:
        return False
    if "/" in text or "\\" in text:
        return True
    return bool(_PATH_RE.fullmatch(text))


def _extract_path_value(value: str) -> str:
    """Extrait l'URL ou le chemin utile d'un objet de surface.

    Le parseur conserve parfois le libellé (« l'url https://… », « le fichier
    notes.txt »). Un rôle typé ``path`` doit recevoir uniquement la valeur
    exécutable : sinon ``phone open_url`` reçoit « l'url https://… » et refuse
    l'action avec « URL http(s) attendue ».
    """
    text = str(value or "").strip()
    if not text:
        return text
    url = _URL_RE.search(text)
    if url:
        return url.group(0).rstrip(_TRAILING_PATH_PUNCT)
    for token in text.split():
        candidate = token.strip(_TRAILING_PATH_PUNCT)
        if candidate and _is_path_value(candidate):
            return candidate
    return text


def _coerce_typed_value(spec_type: str, value: str) -> str:
    types = {
        item.strip().lower()
        for item in str(spec_type or "text").split("|")
        if item.strip()
    }
    if "path" in types:
        return _extract_path_value(value)
    return value


def _type_ok(spec_type: str, value: str, tokens: Iterable[Any]) -> bool:
    types = {
        item.strip().lower()
        for item in str(spec_type or "text").split("|")
        if item.strip()
    }
    if not types:
        types = {"text"}
    checks = {
        "person": lambda: _is_person_value(value, tokens),
        "phone": lambda: _is_phone_value(value),
        "path": lambda: _is_path_value(value),
        "text": lambda: bool(value.strip()),
        "country": lambda: bool(value.strip()),
        "city": lambda: bool(value.strip()),
        "clause": lambda: bool(value.strip()),
        "previous_result": lambda: normalize(value)
        in {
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
        },
    }
    return any(checks.get(name, lambda: False)() for name in types)


@dataclass(frozen=True)
class PredicateSpec:
    name: str
    kind: str = "action"
    roles: dict[str, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, name: str, payload: Any) -> "PredicateSpec":
        data = payload if isinstance(payload, dict) else {}
        roles = data.get("roles")
        return cls(
            name=str(name),
            kind=str(data.get("kind") or "action"),
            roles=copy.deepcopy(roles) if isinstance(roles, dict) else {},
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "roles": copy.deepcopy(self.roles),
        }


class PredicateRegistry:
    """Petit registre de prédicats canoniques, chargé depuis les données."""

    def __init__(
        self,
        predicates: dict[str, PredicateSpec],
        *,
        version: int = 1,
    ) -> None:
        self.predicates = dict(predicates)
        self.version = int(version or 1)

    @classmethod
    def load(cls, path: str | Path | None = None) -> "PredicateRegistry":
        payload = _read_json(path, PREDICATE_RESOURCE)
        raw = payload.get("predicates")
        predicates: dict[str, PredicateSpec] = {}
        if isinstance(raw, dict):
            for name, spec in raw.items():
                predicates[str(name)] = PredicateSpec.from_dict(str(name), spec)
        return cls(predicates, version=int(payload.get("version") or 1))

    def get(self, name: str) -> PredicateSpec | None:
        return self.predicates.get(str(name or ""))


@dataclass(frozen=True)
class ClauseAnalysis:
    """Analyse de surface d'une clause, produite par le moteur composite."""

    text: str
    doc: Any
    verb: Any
    verb_lemma: str
    verb_text: str
    object: str = ""
    object_tokens: list[Any] = field(default_factory=list)
    indirect_object: str = ""
    indirect_tokens: list[Any] = field(default_factory=list)
    subject: str = ""
    prepositions: dict[str, str] = field(default_factory=dict)
    preposition_tokens: dict[str, list[Any]] = field(default_factory=dict)
    clause: str = ""
    marker: str = ""


@dataclass(frozen=True)
class Construction:
    """Construction de surface -> prédicat canonique + rôles."""

    id: str
    predicate: str
    surface_lemma: str
    args: dict[str, dict[str, Any]] = field(default_factory=dict)
    surface_upos: str = "VERB"
    status: str = "candidate"
    constraints: dict[str, Any] = field(default_factory=dict)
    examples: dict[str, list[str]] = field(default_factory=dict)
    provenance: dict[str, Any] = field(default_factory=dict)
    tests: dict[str, str] = field(default_factory=dict)
    version: int = 1

    @classmethod
    def from_dict(
        cls,
        payload: Any,
        *,
        default_status: str | None = None,
    ) -> "Construction":
        if not isinstance(payload, dict):
            raise ValueError("construction invalide")
        construction_id = _as_str(payload.get("id"))
        predicate = _as_str(payload.get("predicate"))
        surface = payload.get("surface")
        if not isinstance(surface, dict):
            surface = {}
        lemma = _as_str(surface.get("lemma") or payload.get("lemma"))
        if not construction_id:
            raise ValueError("construction sans id")
        if not predicate:
            raise ValueError(f"construction {construction_id} sans prédicat")
        if not lemma:
            raise ValueError(f"construction {construction_id} sans lemme")
        raw_args = payload.get("args")
        if not isinstance(raw_args, dict):
            raw_args = {}
        args: dict[str, dict[str, Any]] = {}
        for role, spec in raw_args.items():
            if not isinstance(spec, dict):
                raise ValueError(
                    f"argument {role} invalide dans {construction_id}"
                )
            source = _as_str(spec.get("source"))
            if source not in ALLOWED_ARG_SOURCES:
                raise ValueError(
                    f"source d'argument inconnue {source!r} dans {construction_id}"
                )
            clean = copy.deepcopy(spec)
            clean["source"] = source
            clean["type"] = _as_str(spec.get("type") or "text")
            clean["required"] = bool(spec.get("required", True))
            if "prep" in clean:
                clean["prep"] = _as_str_list(clean.get("prep"))
            if "marker" in clean:
                clean["marker"] = [
                    _marker_key(item) for item in _as_str_list(clean.get("marker"))
                ]
            args[str(role)] = clean

        status = _as_str(
            default_status or payload.get("status") or "candidate"
        ).lower()
        if status not in ALLOWED_STATUSES:
            status = "candidate"

        examples = payload.get("examples")
        if not isinstance(examples, dict):
            examples = {}
        provenance = payload.get("provenance")
        if not isinstance(provenance, dict):
            provenance = {}
        tests = payload.get("tests")
        if not isinstance(tests, dict):
            tests = {}
        constraints = payload.get("constraints")
        if not isinstance(constraints, dict):
            constraints = {}

        return cls(
            id=construction_id,
            predicate=predicate,
            surface_lemma=normalize(lemma),
            args=args,
            surface_upos=_as_str(surface.get("upos") or "VERB").upper(),
            status=status,
            constraints=copy.deepcopy(constraints),
            examples={
                "positive": _as_str_list(examples.get("positive")),
                "negative": _as_str_list(examples.get("negative")),
            },
            provenance=copy.deepcopy(provenance),
            tests={str(k): str(v) for k, v in tests.items()},
            version=max(1, int(payload.get("version") or 1)),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "predicate": self.predicate,
            "surface": {"lemma": self.surface_lemma, "upos": self.surface_upos},
            "args": copy.deepcopy(self.args),
            "status": self.status,
            "constraints": copy.deepcopy(self.constraints),
            "examples": copy.deepcopy(self.examples),
            "provenance": copy.deepcopy(self.provenance),
            "tests": dict(self.tests),
            "version": self.version,
        }

    def matches(self, analysis: ClauseAnalysis) -> "ConstructionMatch | None":
        if analysis.verb_lemma != self.surface_lemma:
            return None

        object_contains = _as_str_list(self.constraints.get("object_contains"))
        if object_contains:
            object_norm = normalize(analysis.object)
            if not any(normalize(word) in object_norm for word in object_contains):
                return None

        ignore_object_medium = bool(
            self.constraints.get("ignore_object_medium")
        )
        ignore_indirect_anaphor = bool(
            self.constraints.get("ignore_indirect_anaphor")
        )
        values: dict[str, str] = {}
        used_object = False
        used_indirect = False
        used_clause = False
        used_preps: set[str] = set()

        for role, spec in self.args.items():
            source = spec["source"]
            required = bool(spec.get("required", True))

            if source == "object":
                value = analysis.object
                if not value:
                    if required:
                        return None
                    continue
                if not _type_ok(spec.get("type", "text"), value, analysis.object_tokens):
                    return None
                values[str(role)] = _coerce_typed_value(
                    spec.get("type", "text"), value
                )
                used_object = True
                continue

            if source == "indirect_object":
                value = analysis.indirect_object
                if not value:
                    if required:
                        return None
                    continue
                if not _type_ok(
                    spec.get("type", "text"), value, analysis.indirect_tokens
                ):
                    return None
                values[str(role)] = _coerce_typed_value(
                    spec.get("type", "text"), value
                )
                used_indirect = True
                continue

            if source == "prepositional":
                preps = _as_str_list(spec.get("prep"))
                found = next(
                    (prep for prep in preps if prep in analysis.prepositions),
                    "",
                )
                if not found:
                    if required:
                        return None
                    continue
                value = analysis.prepositions[found]
                if not _type_ok(
                    spec.get("type", "text"),
                    value,
                    analysis.preposition_tokens.get(found, []),
                ):
                    return None
                values[str(role)] = _coerce_typed_value(
                    spec.get("type", "text"), value
                )
                used_preps.add(found)
                continue

            if source == "clause":
                if not analysis.clause:
                    if required:
                        return None
                    continue
                markers = [
                    _marker_key(item)
                    for item in _as_str_list(spec.get("marker"))
                ]
                if markers and analysis.marker not in markers:
                    return None
                if not _type_ok(spec.get("type", "clause"), analysis.clause, []):
                    return None
                values[str(role)] = _coerce_typed_value(
                    spec.get("type", "clause"), analysis.clause
                )
                used_clause = True
                continue

            if source == "subject":
                if not analysis.subject:
                    if required:
                        return None
                    continue
                values[str(role)] = analysis.subject
                continue

            return None

        # Précision : aucun argument de surface non consommé. C'est ce qui
        # empêche « appelle Josette avec moi » de rejouer « appelle Josette ».
        if analysis.object and not used_object:
            if not (
                ignore_object_medium
                and _is_medium_object_value(analysis.object)
            ):
                return None
        if analysis.indirect_object and not used_indirect:
            if not (
                ignore_indirect_anaphor
                and normalize(analysis.indirect_object) in _PERSON_PRONOUNS
            ):
                return None
        if analysis.clause and not used_clause:
            return None
        if set(analysis.prepositions) - used_preps:
            return None

        return ConstructionMatch(construction=self, args=values)


@dataclass(frozen=True)
class ConstructionMatch:
    construction: Construction
    args: dict[str, str] = field(default_factory=dict)


class LexiconStore:
    """Base embarquée + overlay local + file de candidats.

    La base est immuable. L'overlay local peut ajouter ou désactiver des
    constructions, mais il ne remplace jamais silencieusement une entrée de
    base : les conflits sont résolus par le statut et les tests.
    """

    def __init__(
        self,
        *,
        base_path: str | Path | None = None,
        local_path: str | Path | None = None,
        predicates_path: str | Path | None = None,
    ) -> None:
        self.base_path = str(base_path) if base_path is not None else ""
        self.local_path = str(local_path) if local_path is not None else ""
        self.predicates = PredicateRegistry.load(predicates_path)
        self._base: dict[str, Construction] = {}
        self._local: dict[str, Construction] = {}
        self._candidates: dict[str, Construction] = {}
        self._deprecated: set[str] = set()
        self._version = 1
        self._load()

    # ------------------------------------------------------------------
    # Chargement / sauvegarde
    # ------------------------------------------------------------------
    def _load(self) -> None:
        base_payload = _read_json(
            self.base_path or None, CONSTRUCTION_RESOURCE
        )
        self._version = int(base_payload.get("version") or 1)
        for payload in base_payload.get("constructions") or []:
            try:
                construction = Construction.from_dict(
                    payload, default_status="active"
                )
            except ValueError:
                continue
            if self.predicates.get(construction.predicate) is None:
                continue
            self._base[construction.id] = construction

        if not self.local_path:
            return
        local_file = Path(self.local_path).expanduser()
        if not local_file.exists():
            return
        try:
            with local_file.open("r", encoding="utf-8") as handle:
                local_payload = json.load(handle)
        except Exception:
            return
        if not isinstance(local_payload, dict):
            return
        self._version = max(
            self._version, int(local_payload.get("version") or self._version)
        )
        self._deprecated = {
            str(item)
            for item in (local_payload.get("deprecated") or [])
            if str(item).strip()
        }
        for payload in local_payload.get("constructions") or []:
            try:
                construction = Construction.from_dict(
                    payload, default_status="active"
                )
            except ValueError:
                continue
            if self.predicates.get(construction.predicate) is None:
                continue
            self._local[construction.id] = replace(
                construction, status="active"
            )
        for payload in local_payload.get("candidates") or []:
            try:
                construction = Construction.from_dict(
                    payload, default_status="candidate"
                )
            except ValueError:
                continue
            if self.predicates.get(construction.predicate) is None:
                continue
            self._candidates[construction.id] = replace(
                construction, status="candidate"
            )

    def _save(self) -> None:
        if not self.local_path:
            return
        path = Path(self.local_path).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": self._version,
            "constructions": [
                construction.as_dict()
                for construction in self._local.values()
                if construction.status == "active"
            ],
            "candidates": [
                construction.as_dict()
                for construction in self._candidates.values()
            ],
            "deprecated": sorted(self._deprecated),
        }
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        tmp.replace(path)

    # ------------------------------------------------------------------
    # Lecture
    # ------------------------------------------------------------------
    def active_constructions(self) -> tuple[Construction, ...]:
        merged = {
            construction_id: construction
            for construction_id, construction in self._base.items()
            if construction_id not in self._deprecated
        }
        for construction_id, construction in self._local.items():
            if construction_id in self._deprecated:
                continue
            if construction.status == "active":
                merged[construction_id] = construction
        return tuple(merged.values())

    def constructions(
        self, *, include_candidates: bool = False
    ) -> tuple[Construction, ...]:
        result = list(self.active_constructions())
        if include_candidates:
            active_ids = {construction.id for construction in result}
            result.extend(
                construction
                for construction_id, construction in self._candidates.items()
                if construction_id not in active_ids
            )
        return tuple(result)

    def match_clause(
        self,
        analysis: ClauseAnalysis,
        *,
        include_candidates: bool = False,
    ) -> list[ConstructionMatch]:
        matches = []
        for construction in self.constructions(
            include_candidates=include_candidates
        ):
            match = construction.matches(analysis)
            if match is not None:
                matches.append(match)
        return matches

    def status(self) -> dict[str, Any]:
        return {
            "version": self._version,
            "base": len(self._base),
            "local": len(self._local),
            "candidates": len(self._candidates),
            "deprecated": len(self._deprecated),
            "active": len(self.active_constructions()),
            "predicates": len(self.predicates.predicates),
        }

    def snapshot(self) -> dict[str, Any]:
        return {
            "version": self._version,
            "constructions": [
                construction.as_dict()
                for construction in self.active_constructions()
            ],
        }

    # ------------------------------------------------------------------
    # Écriture / validation
    # ------------------------------------------------------------------
    def add_candidate(self, payload: Any) -> str:
        construction = Construction.from_dict(
            payload, default_status="candidate"
        )
        if self.predicates.get(construction.predicate) is None:
            raise ValueError(
                f"prédicat inconnu: {construction.predicate}"
            )
        if construction.id in self._base or construction.id in self._local:
            raise ValueError(
                f"construction déjà active: {construction.id}"
            )
        self._candidates[construction.id] = replace(
            construction, status="candidate"
        )
        self._save()
        return construction.id

    def activate(self, construction_id: str) -> Construction | None:
        construction = self._candidates.pop(str(construction_id), None)
        if construction is None:
            return None
        active = replace(construction, status="active")
        self._local[active.id] = active
        self._deprecated.discard(active.id)
        self._version += 1
        self._save()
        return active

    def reject(self, construction_id: str) -> bool:
        removed = self._candidates.pop(str(construction_id), None)
        if removed is None:
            return False
        self._save()
        return True

    def deactivate(self, construction_id: str) -> bool:
        target = str(construction_id)
        changed = False
        if target in self._local:
            self._local.pop(target, None)
            changed = True
        if target in self._base:
            self._deprecated.add(target)
            changed = True
        if changed:
            self._version += 1
            self._save()
        return changed
