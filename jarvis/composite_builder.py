#!/usr/bin/env python3
"""Construction déterministe d'un candidat composite.

Le LLM n'est pas nécessaire pour décrire la surface d'un tour observé : les
clauses, les arguments et les étapes d'outils sont déjà connus. Cette couche
construit donc un candidat reproductible à partir de l'analyse de surface et
de la trajectoire abstraite, puis le fait valider par ``CompositeMemory``.

Les prédicats restent des candidats : ils ne sont activés qu'avec la règle.
Le mode de capture est ``full`` : les slots ``$1``, ``$2``… et les valeurs
littérales viennent de la capture et sont recopiés dans le patron.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from .composite import analyze_clauses
from .frame import normalize
from .lexicon import (
    PredicateSpec,
    _DETERMINERS,
    _NON_PERSON_NOUNS,
    _is_medium_object_value,
    _is_path_value,
    _is_phone_value,
)

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_SLOT_RE = re.compile(r"^\$(\d+)$")

_ANAPHORA = {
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

_STEP_PREDICATES = {
    ("phone", "call"): "call",
    ("phone", "sms"): "send_sms",
    ("phone", "torch"): "power",
    ("phone", "volume"): "set_volume",
    ("phone", "battery"): "battery",
    ("phone", "wifi"): "wifi",
    ("phone", "location"): "location",
    ("phone", "vibrate"): "vibrate",
    ("phone", "brightness"): "brightness",
    ("phone", "media"): "media",
    ("phone", "clipboard_get"): "clipboard",
    ("contacts", "search"): "find",
    ("files", "move"): "move",
    ("files", "read"): "read",
    ("files", "write"): "write",
    ("answer", "answer"): "answer",
}

_ACTION_VERBS = {
    "call": {"appeler", "telephoner", "rappeler"},
    "sms": {"dire", "envoyer", "prevenir", "informer", "annoncer", "ecrire", "message", "sms"},
    "torch": {"allumer", "eteindre", "torche", "lampe"},
    "volume": {"mettre", "regler", "baisser", "augmenter", "volume", "son"},
    "battery": {"batterie", "autonomie"},
    "wifi": {"wifi", "reseau"},
    "location": {"localisation", "position", "gps"},
    "vibrate": {"vibrer", "vibration"},
    "brightness": {"luminosite", "ecran", "lumiere"},
    "media": {"musique", "pause", "lecture", "suivant", "precedent"},
    "clipboard_get": {"presse", "papiers", "copier", "coller"},
    "search": {"donner", "chercher", "trouver", "numero", "contact"},
    "move": {"ranger", "deplacer", "bouger"},
    "read": {"lire", "ouvrir", "afficher"},
    "write": {"ecrire", "sauvegarder", "enregistrer"},
}


class CompositeBuildError(RuntimeError):
    """Le tour observé ne peut pas être décrit par une règle composite."""


@dataclass
class ClausePlan:
    index: int
    text: str
    predicate: str
    predicate_kind: str
    construction: dict[str, Any] | None
    slot_paths: dict[str, str] = field(default_factory=dict)
    arg_values: dict[str, str] = field(default_factory=dict)
    new_predicate: dict[str, Any] | None = None
    step_indices: tuple[int, ...] = ()


def build_composite_payload(
    request: str,
    steps: Iterable[Any] = (),
    *,
    answer: str = "",
    answer_value: str = "",
    predicates: Any = None,
    parser: Any = None,
) -> dict[str, Any]:
    """Construit le payload attendu par ``CompositeMemory.propose``.

    Le résultat contient ``constructions``, ``predicates``, ``slot_paths``,
    ``positives`` et ``negatives``. Les paraphrases ne sont pas inventées :
    la validation porte sur la demande réelle. Les constructions restent
    générales grâce aux slots de la trajectoire.
    """
    raw_request = str(request or "").strip()
    if not raw_request:
        raise CompositeBuildError("demande vide")
    clauses = analyze_clauses(raw_request, parser=parser)
    if not clauses:
        raise CompositeBuildError("aucune clause analysable")

    normalized_steps = [_step_dict(step) for step in steps]
    assignments = _assign_steps(clauses, normalized_steps, answer)
    base_predicates = dict(getattr(predicates, "predicates", {}) or {})
    available = dict(base_predicates)
    plans: list[ClausePlan] = []
    used_ids: set[str] = set()

    for index, clause in enumerate(clauses):
        assigned = [
            normalized_steps[step_index]
            for step_index in assignments[index]
        ]
        plan = _plan_clause(
            index,
            clause,
            assigned,
            answer=answer,
            available=available,
            used_ids=used_ids,
        )
        plans.append(plan)
        if plan.new_predicate is not None:
            spec = PredicateSpec.from_dict(
                plan.predicate, plan.new_predicate
            )
            available[plan.predicate] = spec

    _assign_slots(plans, normalized_steps, assignments)

    constructions = [
        plan.construction
        for plan in plans
        if plan.construction is not None
    ]
    if not constructions and not str(answer or "").strip():
        raise CompositeBuildError(
            "aucune construction et aucune réponse statique"
        )

    new_predicates: dict[str, dict[str, Any]] = {}
    for plan in plans:
        if plan.new_predicate is not None:
            new_predicates.setdefault(plan.predicate, plan.new_predicate)

    slot_paths: dict[str, str] = {}
    for plan in plans:
        slot_paths.update(plan.slot_paths)

    return {
        "constructions": constructions,
        "predicates": list(new_predicates.values()),
        "slot_paths": slot_paths,
        "positives": [],
        "negatives": [],
    }


# ---------------------------------------------------------------------------
# Attribution des étapes aux clauses
# ---------------------------------------------------------------------------


def _step_dict(step: Any) -> dict[str, Any]:
    if hasattr(step, "as_dict"):
        payload = step.as_dict()
    elif isinstance(step, dict):
        payload = dict(step)
    else:
        raise CompositeBuildError(f"étape invalide: {step!r}")
    args = payload.get("args")
    payload["args"] = dict(args) if isinstance(args, dict) else {}
    return payload


def _assign_steps(
    clauses: list[dict[str, Any]],
    steps: list[dict[str, Any]],
    answer: str,
) -> list[list[int]]:
    count = len(clauses)
    result: list[list[int]] = [[] for _ in range(count)]
    if not steps:
        return result
    if len(steps) == count:
        return [[index] for index in range(count)]
    if len(steps) < count:
        static_count = count - len(steps)
        scored = sorted(
            range(count),
            key=lambda index: (
                _static_score(clauses[index], answer),
                -index,
            ),
            reverse=True,
        )
        static = set(scored[:static_count])
        iterator = iter(range(len(steps)))
        for index in range(count):
            if index in static:
                continue
            result[index].append(next(iterator))
        return result

    # Plus d'étapes que de clauses : une clause peut déclencher plusieurs
    # outils. On choisit la clause la plus proche sémantiquement, puis on
    # équilibre les affectations.
    for step_index, step in enumerate(steps):
        best = max(
            range(count),
            key=lambda index: (
                _step_clause_score(step, clauses[index]),
                -len(result[index]),
                -index,
            ),
        )
        result[best].append(step_index)
    return result


def _static_score(clause: dict[str, Any], answer: str) -> int:
    text = normalize(clause.get("text") or "")
    score = 0
    if not clause.get("verb_lemma"):
        score += 20
    if re.match(
        r"^(quel|quelle|quels|quelles|qui|quand|ou|combien|comment|pourquoi|est ce)\b",
        text,
    ):
        score += 8
    answer_tokens = set(_tokens(answer))
    clause_tokens = set(_tokens(text))
    score += 2 * len(answer_tokens & clause_tokens)
    return score


def _step_clause_score(
    step: dict[str, Any], clause: dict[str, Any]
) -> int:
    tool, action = _step_action(step)
    text = normalize(clause.get("text") or "")
    lemma = normalize(clause.get("verb_lemma") or "")
    score = 0
    if not lemma:
        return -20
    if lemma in _ACTION_VERBS.get(action, set()):
        score += 8
    if lemma in _ACTION_VERBS.get(tool, set()):
        score += 3
    tokens = set(_tokens(text))
    for word in _ACTION_VERBS.get(action, set()) | _ACTION_VERBS.get(tool, set()):
        if word in tokens:
            score += 2
    for value in step.get("args", {}).values():
        raw = str(value or "").strip()
        if not raw or raw.startswith("$"):
            continue
        if normalize(raw) and normalize(raw) in text:
            score += 3
    return score


# ---------------------------------------------------------------------------
# Construction d'une clause
# ---------------------------------------------------------------------------


def _plan_clause(
    index: int,
    clause: dict[str, Any],
    steps: list[dict[str, Any]],
    *,
    answer: str,
    available: dict[str, PredicateSpec],
    used_ids: set[str],
) -> ClausePlan:
    text = str(clause.get("text") or "").strip()
    if not clause.get("verb_lemma"):
        if steps:
            raise CompositeBuildError(
                f"clause sans verbe avec une action observée: {text!r}"
            )
        # Une clause nominale (« capitale de la france ») est une réponse
        # statique. L'extracteur la traitera comme un segment answer ; elle
        # n'a pas besoin de construction.
        return ClausePlan(
            index=index,
            text=text,
            predicate="answer",
            predicate_kind="answer",
            construction=None,
            step_indices=(),
        )

    base = _base_predicate(clause, steps, answer)
    if base == "send_sms":
        sms_sources, _constraints = _sources_for_plan(base, clause)
        has_content = any(
            source["source"] in {"object", "clause"}
            for source in sms_sources
        )
        has_recipient = any(
            source["source"] in {"prepositional", "indirect_object"}
            and _looks_person(source["value"])
            for source in sms_sources
        )
        if not has_content or not has_recipient:
            raise CompositeBuildError(
                f"contenu ou destinataire SMS absent pour {text!r}"
            )
    candidate = _make_plan(
        index,
        clause,
        steps,
        predicate_name=base,
        spec=available.get(base),
        available=available,
        used_ids=used_ids,
        answer=answer,
    )
    if candidate is None:
        variant = _variant_name(base, clause, available)
        candidate = _make_plan(
            index,
            clause,
            steps,
            predicate_name=variant,
            spec=available.get(variant),
            available=available,
            used_ids=used_ids,
            answer=answer,
        )
    if candidate is None:
        raise CompositeBuildError(
            f"arguments non couverts pour la clause {text!r}"
        )
    return candidate


def _make_plan(
    index: int,
    clause: dict[str, Any],
    steps: list[dict[str, Any]],
    *,
    predicate_name: str,
    spec: PredicateSpec | None,
    available: dict[str, PredicateSpec],
    used_ids: set[str],
    answer: str,
) -> ClausePlan | None:
    sources, constraints = _sources_for_plan(predicate_name, clause)
    roles: dict[str, dict[str, Any]] = {}
    arg_values: dict[str, str] = {}
    used_roles: set[str] = set()

    for source in sources:
        role = _pick_role(
            predicate_name,
            spec,
            source,
            used_roles,
        )
        if role is None:
            return None
        role_type = _role_type(
            predicate_name,
            spec,
            role,
            source,
            clause,
        )
        if role_type is None:
            return None
        spec_payload: dict[str, Any] = {
            "source": source["source"],
            "type": role_type,
            "required": True,
        }
        if source["source"] == "prepositional":
            spec_payload["prep"] = [source["prep"]]
        if source["source"] == "clause" and source.get("marker"):
            spec_payload["marker"] = [source["marker"]]
        roles[role] = spec_payload
        arg_values[role] = source["value"]
        used_roles.add(role)

    if spec is not None:
        required = {
            name
            for name, payload in spec.roles.items()
            if bool(payload.get("required", True))
        }
        if not required.issubset(used_roles):
            return None
        kind = spec.kind
        new_predicate = None
    else:
        kind = _predicate_kind(clause, steps, answer=answer)
        new_predicate = {
            "name": predicate_name,
            "kind": kind,
            "roles": {
                role: {
                    "type": str(payload["type"]),
                    "required": True,
                }
                for role, payload in roles.items()
            },
        }

    lemma = str(clause.get("verb_lemma") or "").strip()
    construction_id = _construction_id(
        predicate_name, lemma, roles, used_ids
    )
    construction = {
        "id": construction_id,
        "predicate": predicate_name,
        "surface": {"lemma": lemma, "upos": "VERB"},
        "args": roles,
        "constraints": constraints,
        "examples": {
            "positive": [str(clause.get("text") or "").strip()],
            "negative": [],
        },
    }
    return ClausePlan(
        index=index,
        text=str(clause.get("text") or "").strip(),
        predicate=predicate_name,
        predicate_kind=kind,
        construction=construction,
        arg_values=arg_values,
        new_predicate=new_predicate,
        step_indices=tuple(
            i for i, step in enumerate(steps) if step in steps
        ),
    )


def _sources(clause: dict[str, Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    object_value = str(clause.get("object") or "").strip()
    if object_value:
        result.append(
            {"source": "object", "prep": "", "value": object_value, "key": "object"}
        )
    indirect = str(clause.get("indirect_object") or "").strip()
    if indirect:
        result.append(
            {
                "source": "indirect_object",
                "prep": "",
                "value": indirect,
                "key": "indirect_object",
            }
        )
    prepositions = clause.get("prepositions")
    if isinstance(prepositions, dict):
        for prep, value in prepositions.items():
            prep_text = str(prep or "").strip()
            value_text = str(value or "").strip()
            if not prep_text or not value_text:
                continue
            result.append(
                {
                    "source": "prepositional",
                    "prep": prep_text,
                    "value": value_text,
                    "key": f"prep:{prep_text}",
                }
            )
    content = str(clause.get("clause") or "").strip()
    if content:
        result.append(
            {
                "source": "clause",
                "prep": "",
                "value": content,
                "key": "clause",
                "marker": str(clause.get("marker") or "").strip(),
            }
        )
    return result


def _principal_step(
    clause: dict[str, Any],
    steps: list[dict[str, Any]],
) -> dict[str, Any]:
    """Choisit l'étape qui porte l'action sémantique de la clause.

    Une recherche de contact avant un appel ou un SMS est une étape de
    préparation : elle ne doit pas devenir le prédicat du frame. On privilégie
    l'étape dont l'action correspond au verbe principal, puis les actions
    terminales, puis la première étape non liée aux contacts.
    """
    lemma = normalize(clause.get("verb_lemma") or "")
    for step in reversed(steps):
        _tool, action = _step_action(step)
        if lemma and lemma in _ACTION_VERBS.get(action, set()):
            return step

    terminal = {
        ("phone", "call"),
        ("phone", "sms"),
        ("files", "move"),
        ("files", "read"),
        ("files", "write"),
    }
    for step in reversed(steps):
        if _step_action(step) in terminal:
            return step

    for step in reversed(steps):
        if _step_action(step)[0] != "contacts":
            return step
    return steps[0]


def _sources_for_plan(
    predicate_name: str,
    clause: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Retire les sources de surface non sémantiques d'un envoi de SMS.

    « un SMS » ou « un message » est le support, pas le contenu. « lui » est
    un pronom repris par le destinataire prépositionnel. Ces sources sont
    ignorées par la construction, mais restent acceptées au matching grâce
    aux contraintes ``ignore_object_medium`` et ``ignore_indirect_anaphor``.
    """
    sources = _sources(clause)
    if predicate_name != "send_sms":
        return sources, {}
    has_person_prep = any(
        source["source"] == "prepositional"
        and _looks_person(source["value"])
        for source in sources
    )
    constraints: dict[str, Any] = {}
    kept: list[dict[str, Any]] = []
    for source in sources:
        if source["source"] == "object" and _is_medium_object_value(
            source["value"]
        ):
            constraints["ignore_object_medium"] = True
            continue
        if (
            source["source"] == "indirect_object"
            and _is_anaphor(source["value"])
            and has_person_prep
        ):
            constraints["ignore_indirect_anaphor"] = True
            continue
        kept.append(source)
    return kept, constraints


def _base_predicate(
    clause: dict[str, Any],
    steps: list[dict[str, Any]],
    answer: str,
) -> str:
    if not steps:
        if str(answer or "").strip():
            sources = _sources(clause)
            if len(sources) == 1 and sources[0]["source"] in {
                "object",
                "clause",
            }:
                return "answer"
            if not sources:
                return "answer_empty"
            return "answer_detail"
        return "content"

    tool, action = _step_action(_principal_step(clause, steps))
    predicate = _STEP_PREDICATES.get((tool, action))
    if predicate:
        return predicate
    if action:
        return _slug(f"action_{action}")
    return _slug(f"action_{tool}")


def _variant_name(
    base: str,
    clause: dict[str, Any],
    available: dict[str, PredicateSpec],
) -> str:
    sources = _sources(clause)
    if base == "answer":
        name = "answer_detail" if len(sources) > 1 else "answer_empty"
    elif base == "send_sms" and not any(
        source["source"] in {"indirect_object", "prepositional"}
        for source in sources
    ):
        name = "send_sms_message"
    elif base == "call" and not any(
        _looks_person(source["value"]) for source in sources
    ):
        name = "call_text"
    elif base in {"read", "write"} and not any(
        _looks_path(source["value"]) for source in sources
    ):
        name = f"{base}_text"
    else:
        name = f"{base}_v2"
    if name not in available:
        return name
    for suffix in range(2, 20):
        candidate = f"{name}_{suffix}"
        if candidate not in available:
            return candidate
    raise CompositeBuildError(f"trop de variantes pour {base}")


def _pick_role(
    predicate_name: str,
    spec: PredicateSpec | None,
    source: dict[str, Any],
    used: set[str],
) -> str | None:
    candidates = _preferred_roles(
        predicate_name,
        source["source"],
        source.get("prep", ""),
    )
    if spec is None:
        for candidate in candidates:
            if candidate not in used:
                return candidate
        base = candidates[0] if candidates else "arg"
        for suffix in range(2, 20):
            candidate = f"{base}_{suffix}"
            if candidate not in used:
                return candidate
        return None

    for candidate in candidates:
        if candidate in spec.roles and candidate not in used:
            if _type_compatible(
                str(spec.roles[candidate].get("type") or "text"),
                source["value"],
            ):
                return candidate
    for role in spec.roles:
        if role in used:
            continue
        if _type_compatible(
            str(spec.roles[role].get("type") or "text"),
            source["value"],
        ):
            return role
    return None


def _role_type(
    predicate_name: str,
    spec: PredicateSpec | None,
    role: str,
    source: dict[str, Any],
    clause: dict[str, Any],
) -> str | None:
    if spec is not None:
        declared = str(spec.roles.get(role, {}).get("type") or "text")
        if not _type_compatible(declared, source["value"]):
            return None
        return declared
    return _infer_type(predicate_name, source, clause)


def _infer_type(
    predicate_name: str,
    source: dict[str, Any],
    clause: dict[str, Any],
) -> str:
    value = source["value"]
    if source["source"] == "clause":
        return "clause"
    if source["source"] == "prepositional" and source.get("prep") in {
        "dans",
        "sur",
        "sous",
    }:
        return "path" if _looks_path(value) else "text"
    if predicate_name in {"call", "find", "send_sms", "inform"} and source[
        "source"
    ] in {"object", "indirect_object", "prepositional"}:
        return "person|phone" if _looks_person(value) else "text"
    if _looks_path(value):
        return "path"
    return "text"


def _predicate_kind(
    clause: dict[str, Any],
    steps: list[dict[str, Any]],
    *,
    answer: str,
) -> str:
    if steps:
        return "action"
    if str(answer or "").strip():
        return "answer"
    if str(clause.get("clause") or "").strip():
        return "content"
    return "action"


# ---------------------------------------------------------------------------
# Slots
# ---------------------------------------------------------------------------


def _assign_slots(
    plans: list[ClausePlan],
    steps: list[dict[str, Any]],
    assignments: list[list[int]],
) -> None:
    covered: set[str] = set()
    step_owner: dict[int, ClausePlan] = {}
    for plan, step_indices in zip(plans, assignments):
        for step_index in step_indices:
            step_owner[step_index] = plan
            step = steps[step_index]
            for field, value in step.get("args", {}).items():
                match = _SLOT_RE.fullmatch(str(value or "").strip())
                if match is None:
                    continue
                slot = match.group(1)
                role = _role_for_step_field(plan, step, field)
                if role is None:
                    continue
                current = plan.arg_values.get(role)
                if current is None or _is_anaphor(current):
                    continue
                plan.slot_paths[
                    f"segments.{plan.index}.args.{role}"
                ] = slot
                covered.add(slot)

    # Un slot peut être porté par une autre clause (par exemple « Josette »
    # dans « appelle Josette et dis-lui… »). S'il reste un slot non couvert,
    # on cherche un argument non anaphorique dans la clause propriétaire.
    for step_index, step in enumerate(steps):
        plan = step_owner.get(step_index)
        if plan is None:
            continue
        for field, value in step.get("args", {}).items():
            match = _SLOT_RE.fullmatch(str(value or "").strip())
            if match is None:
                continue
            slot = match.group(1)
            if slot in covered:
                continue
            role = _fallback_role_for_slot(plan, step, field)
            if role is None:
                continue
            plan.slot_paths[
                f"segments.{plan.index}.args.{role}"
            ] = slot
            covered.add(slot)

    missing = sorted(
        {
            match.group(1)
            for step in steps
            for value in step.get("args", {}).values()
            if (match := _SLOT_RE.fullmatch(str(value or "").strip()))
        }
        - covered
    )
    if missing:
        raise CompositeBuildError(
            "slots de trajectoire non couverts: "
            + ", ".join(f"${slot}" for slot in missing)
        )


def _role_for_step_field(
    plan: ClausePlan,
    step: dict[str, Any],
    field: str,
) -> str | None:
    candidates = _step_field_roles(step, field)
    for candidate in candidates:
        if candidate in plan.construction.get("args", {}):
            return candidate
    return _fallback_role_for_slot(plan, step, field)


def _fallback_role_for_slot(
    plan: ClausePlan,
    step: dict[str, Any],
    field: str,
) -> str | None:
    args = plan.construction.get("args", {}) if plan.construction else {}
    candidates = _step_field_roles(step, field)
    for candidate in candidates:
        if candidate in args and not _is_anaphor(
            plan.arg_values.get(candidate, "")
        ):
            return candidate
    for role in args:
        if not _is_anaphor(plan.arg_values.get(role, "")):
            return role
    return None


def _step_field_roles(
    step: dict[str, Any], field: str
) -> list[str]:
    tool, action = _step_action(step)
    if tool == "phone":
        if action == "call":
            return ["patient", "recipient"]
        if action == "sms":
            if field == "value":
                return ["recipient", "patient"]
            if field == "extra":
                return ["content", "patient"]
        if action == "torch":
            return ["state", "patient"]
        if action == "volume":
            return ["level", "patient"]
        return ["content", "patient"]
    if tool == "contacts":
        if action == "search":
            return ["recipient", "patient", "content"]
        return ["patient", "content"]
    if tool == "files":
        if field in {"source", "path"}:
            return ["patient", "path", "source"]
        if field == "destination":
            return ["destination", "path", "patient"]
        if field == "content":
            return ["content"]
        return ["patient", "path", "destination", "content"]
    if tool == "answer":
        return ["content"]
    return [field, "patient", "content", "recipient", "path"]


# ---------------------------------------------------------------------------
# Petits utilitaires
# ---------------------------------------------------------------------------


def _step_action(step: dict[str, Any]) -> tuple[str, str]:
    tool = normalize(step.get("tool") or "")
    args = step.get("args")
    action = normalize(args.get("action") or "") if isinstance(args, dict) else ""
    return tool, action


def _tokens(value: str) -> list[str]:
    return _TOKEN_RE.findall(normalize(value))


def _looks_person(value: str) -> bool:
    text = str(value or "").strip()
    norm = normalize(text)
    if not norm:
        return False
    if norm in _ANAPHORA:
        return True
    if _is_phone_value(text):
        return True
    words = text.split()
    if not words:
        return False
    if any(word.lower() in _DETERMINERS for word in words):
        return False
    if len(words) == 1:
        if words[0][:1].isupper():
            return True
        return words[0].lower() not in _NON_PERSON_NOUNS
    return False


def _looks_path(value: str) -> bool:
    text = str(value or "").strip()
    if not text:
        return False
    if _is_path_value(text):
        return True
    return any(char in text for char in ("/", "\\", "~"))


def _type_compatible(spec_type: str, value: str) -> bool:
    types = {
        item.strip().lower()
        for item in str(spec_type or "text").split("|")
        if item.strip()
    }
    if not types or "text" in types:
        return bool(str(value or "").strip())
    if "clause" in types:
        return bool(str(value or "").strip())
    if "person" in types and _looks_person(value):
        return True
    if "phone" in types and _is_phone_value(value):
        return True
    if "path" in types and _looks_path(value):
        return True
    return False


def _preferred_roles(
    predicate_name: str,
    source: str,
    prep: str,
) -> list[str]:
    if source == "object":
        if predicate_name in {"call", "move", "power"}:
            return ["patient", "content", "path", "object"]
        if predicate_name == "read":
            return ["path", "patient", "content"]
        if predicate_name == "write":
            return ["content", "path", "patient"]
        if predicate_name in {"send_sms", "inform", "find"}:
            return ["content", "patient", "recipient"]
        if predicate_name in {"answer", "answer_detail", "answer_empty"}:
            return ["content", "topic", "patient"]
        if predicate_name in {"set_volume", "brightness", "volume"}:
            return ["level", "patient", "content"]
        if predicate_name in {
            "battery",
            "wifi",
            "location",
            "vibrate",
            "media",
            "clipboard",
        }:
            return ["content", "patient"]
        return ["patient", "content", "object"]
    if source == "indirect_object":
        return ["recipient", "patient", "content"]
    if source == "clause":
        return ["content", "clause"]
    if source == "prepositional":
        normalized = normalize(prep)
        if normalized in {"a", "à"}:
            if predicate_name in {"send_sms", "inform"}:
                return ["recipient", "destination", "level", "complement"]
            if predicate_name in {"set_volume", "power"}:
                return ["level", "state", "destination", "complement"]
            return ["destination", "recipient", "level", "complement"]
        if normalized in {"de", "d", "du", "des"}:
            if predicate_name == "find":
                return ["patient", "source", "topic", "complement"]
            if predicate_name in {"answer", "answer_detail"}:
                return ["topic", "source", "patient", "complement"]
            if predicate_name == "move":
                return ["source", "patient", "complement"]
            return ["patient", "source", "topic", "complement"]
        if normalized in {"dans", "sur", "sous"}:
            if predicate_name in {"write", "read"}:
                return ["path", "destination", "location", "complement"]
            if predicate_name == "move":
                return ["destination", "path", "location", "complement"]
            return ["destination", "path", "location", "complement"]
        if normalized == "avec":
            return ["instrument", "complement", "patient"]
        if normalized == "pour":
            return ["purpose", "recipient", "destination", "complement"]
        return ["complement", "topic", "patient"]
    return ["content"]


def _is_anaphor(value: str) -> bool:
    return normalize(value) in _ANAPHORA


def _construction_id(
    predicate: str,
    lemma: str,
    args: dict[str, Any],
    used: set[str],
) -> str:
    signature = "_".join(
        f"{role}_{spec.get('source', '')}"
        for role, spec in args.items()
    )
    base = _slug(f"fr.{predicate}.{lemma}.{signature}.v1")
    candidate = base
    suffix = 2
    while candidate in used:
        candidate = f"{base[:-3]}_{suffix}.v1"
        suffix += 1
    used.add(candidate)
    return candidate


def _slug(value: str) -> str:
    text = normalize(value)
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    return text or "item"
