#!/usr/bin/env python3
"""Proposition de constructions composites par le LLM, hors runtime.

Le LLM ne participe qu'à la préparation d'un candidat. Le résultat est
toujours revalidé par les tests déterministes de ``CompositeMemory.propose``
avant de pouvoir être activé. Il peut proposer de nouveaux prédicats : ils
restent candidats jusqu'à la validation de la règle qui les utilise.
"""

from __future__ import annotations

import json
import re
from typing import Any, Iterable


class ProposalError(RuntimeError):
    """Réponse LLM absente, illisible ou hors schéma."""


_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def _extract_json_object(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        raise ProposalError("réponse vide")
    fenced = _FENCE_RE.search(text)
    if fenced:
        return fenced.group(1).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ProposalError("aucun objet JSON dans la réponse")
    return text[start : end + 1].strip()


def _normalize_predicates(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if isinstance(value, dict):
        items: list[Any] = []
        for name, spec in value.items():
            if isinstance(spec, dict):
                # La clé du registre fait foi : un ``name`` vide ou différent
                # dans la valeur ne doit pas effacer le nom du prédicat.
                payload = {
                    key: item
                    for key, item in spec.items()
                    if str(key) != "name"
                }
                items.append({"name": str(name), **payload})
            else:
                items.append({"name": str(name)})
    elif isinstance(value, list):
        items = list(value)
    else:
        raise ProposalError("'predicates' doit être une liste ou un objet")

    predicates: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            raise ProposalError("chaque prédicat doit être un objet")
        name = str(item.get("name") or "").strip()
        if not name:
            # Une entrée sans nom est une scorie du LLM, pas une raison de
            # rejeter toute la proposition. Les constructions qui feraient
            # référence à ce prédicat échoueront à la validation locale et
            # déclencheront une nouvelle tentative avec feedback.
            continue
        kind = str(item.get("kind") or "action").strip() or "action"
        roles = item.get("roles", {})
        if roles is None:
            roles = {}
        if not isinstance(roles, dict):
            raise ProposalError(
                f"'roles' doit être un objet pour le prédicat {name}"
            )
        normalized = {
            "name": name,
            "kind": kind,
            "roles": roles,
        }
        description = str(item.get("description") or "").strip()
        if description:
            normalized["description"] = description
        predicates.append(normalized)
    return predicates


def parse_proposal(raw: str) -> dict[str, Any]:
    """Extrait et normalise la proposition JSON du LLM."""
    payload_text = _extract_json_object(raw)
    try:
        payload = json.loads(payload_text)
    except json.JSONDecodeError as exc:
        raise ProposalError(f"JSON invalide: {exc}") from exc
    if not isinstance(payload, dict):
        raise ProposalError("la proposition doit être un objet JSON")

    raw_constructions = payload.get("constructions")
    if not isinstance(raw_constructions, list):
        raise ProposalError("'constructions' doit être une liste")
    constructions: list[dict[str, Any]] = []
    for item in raw_constructions:
        if not isinstance(item, dict):
            raise ProposalError("chaque construction doit être un objet")
        construction_id = str(item.get("id") or "").strip()
        predicate = str(item.get("predicate") or "").strip()
        surface = item.get("surface")
        if not construction_id or not predicate:
            raise ProposalError(
                "chaque construction doit avoir un id et un predicate"
            )
        if not isinstance(surface, dict):
            raise ProposalError(
                f"surface absente pour la construction {construction_id}"
            )
        constructions.append(item)

    slot_paths_raw = payload.get("slot_paths")
    if not isinstance(slot_paths_raw, dict):
        raise ProposalError("'slot_paths' doit être un objet")
    slot_paths = {
        str(key): str(value)
        for key, value in slot_paths_raw.items()
        if str(key).strip() and str(value).strip()
    }

    positives = _string_list(payload.get("positives"))
    negatives = _string_list(payload.get("negatives"))
    return {
        "predicates": _normalize_predicates(payload.get("predicates")),
        "constructions": constructions,
        "slot_paths": slot_paths,
        "positives": positives,
        "negatives": negatives,
    }


def _string_list(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _predicate_lines(predicates: Any) -> list[str]:
    lines: list[str] = []
    registry = getattr(predicates, "predicates", predicates)
    if not isinstance(registry, dict):
        return lines
    for name, spec in registry.items():
        roles = getattr(spec, "roles", None)
        kind = getattr(spec, "kind", "")
        if roles is None and isinstance(spec, dict):
            roles = spec.get("roles")
            kind = spec.get("kind", "")
        role_bits = []
        if isinstance(roles, dict):
            for role, role_spec in roles.items():
                if not isinstance(role_spec, dict):
                    continue
                role_type = str(role_spec.get("type") or "text")
                required = bool(role_spec.get("required", True))
                role_bits.append(
                    f"{role}:{role_type}{'' if required else '?'}"
                )
        lines.append(
            f"- {name} ({kind or 'action'})"
            + (f" · rôles: {', '.join(role_bits)}" if role_bits else "")
        )
    return lines


def _active_lines(constructions: Iterable[Any]) -> list[str]:
    lines: list[str] = []
    for construction in list(constructions)[:20]:
        construction_id = getattr(construction, "id", "")
        predicate = getattr(construction, "predicate", "")
        lemma = getattr(construction, "surface_lemma", "")
        if construction_id:
            lines.append(
                f"- {construction_id} · {predicate} · lemme {lemma}"
            )
    return lines


def _json_block(value: Any, empty: str) -> str:
    if value is None or value == "" or value == [] or value == {}:
        return empty
    try:
        return json.dumps(value, ensure_ascii=False, indent=2)
    except (TypeError, ValueError):
        return str(value)


def _static_schema(analysis: Any, request: str) -> dict[str, Any]:
    """Scaffold de réponse statique construit depuis les arguments observés."""
    clause = analysis[0] if isinstance(analysis, list) and analysis else {}
    if not isinstance(clause, dict):
        clause = {}
    args: dict[str, Any] = {}
    if str(clause.get("object") or "").strip():
        args["content"] = {
            "source": "object",
            "type": "text",
            "required": True,
        }
    elif str(clause.get("subject") or "").strip():
        args["content"] = {
            "source": "subject",
            "type": "text",
            "required": True,
        }
    prepositions = clause.get("prepositions")
    if isinstance(prepositions, dict):
        for index, prep in enumerate(prepositions, start=1):
            if not str(prepositions.get(prep) or "").strip():
                continue
            role = "complement" if index == 1 else f"complement_{index}"
            args[role] = {
                "source": "prepositional",
                "prep": [str(prep)],
                "type": "text",
                "required": True,
            }
    clause_value = str(clause.get("clause") or "").strip()
    if clause_value:
        args.setdefault(
            "content",
            {
                "source": "clause",
                "marker": [str(clause.get("marker") or "")],
                "type": "clause",
                "required": True,
            },
        )
    lemma = str(clause.get("verb_lemma") or "être").strip() or "être"
    return {
        "predicates": [],
        "constructions": [
            {
                "id": f"fr.answer.{lemma}.v1",
                "predicate": "answer",
                "surface": {"lemma": lemma, "upos": "VERB"},
                "args": args,
                "examples": {
                    "positive": [str(request or "").strip()],
                    "negative": [],
                },
            }
        ],
        "slot_paths": {},
        "positives": [str(request or "").strip()],
        "negatives": [],
    }


def _surface_lines(analysis: Any) -> list[str]:
    """Résume les arguments de surface que la construction doit consommer."""
    if not isinstance(analysis, list):
        return []
    lines: list[str] = []
    for index, clause in enumerate(analysis):
        if not isinstance(clause, dict):
            continue
        for source, key in (
            ("object", "object"),
            ("indirect_object", "indirect_object"),
            ("subject", "subject"),
        ):
            value = str(clause.get(key) or "").strip()
            if value:
                lines.append(
                    f"- segments.{index}: source={source}, texte={value!r}"
                )
        prepositions = clause.get("prepositions")
        if isinstance(prepositions, dict):
            for prep, value in prepositions.items():
                if str(value or "").strip():
                    lines.append(
                        f"- segments.{index}: source=prepositional, "
                        f"prep={str(prep)!r}, texte={str(value)!r}"
                    )
        clause_value = str(clause.get("clause") or "").strip()
        if clause_value:
            marker = str(clause.get("marker") or "").strip()
            lines.append(
                f"- segments.{index}: source=clause, "
                f"marker={marker!r}, texte={clause_value!r}"
            )
    return lines


def build_proposal_prompt(
    request: str,
    predicates: Any,
    active_constructions: Iterable[Any] = (),
    *,
    analysis: Any = None,
    observed_turn: Any = None,
    feedback: str = "",
    instruction: str = "",
) -> str:
    """Construit un prompt compact, sans liste de synonymes."""
    predicate_lines = "\n".join(_predicate_lines(predicates))
    active_lines = "\n".join(_active_lines(active_constructions))
    if not active_lines:
        active_lines = "(aucune)"
    observed = observed_turn if isinstance(observed_turn, dict) else {}
    has_tools = bool(observed.get("tool_calls"))
    if not has_tools and str(observed.get("answer") or "").strip():
        schema = _static_schema(analysis, request)
    else:
        schema = {
            "predicates": [],
            "constructions": [
                {
                    "id": "fr.<predicate>.<lemme>.<forme>.v1",
                    "predicate": "<predicate>",
                    "surface": {"lemma": "<lemme observé>", "upos": "VERB"},
                    "args": {
                        "<role>": {
                            "source": "object",
                            "type": "text",
                            "required": True,
                        }
                    },
                    "examples": {
                        "positive": ["<requête équivalente>"],
                        "negative": ["<requête à refuser>"],
                    },
                }
            ],
            "slot_paths": {"segments.0.args.<role>": "1"},
            "positives": ["<reformulation de la requête>"],
            "negatives": ["<requête qui ne doit pas matcher>"],
        }
    feedback_block = (
        "\nTentative précédente refusée par les tests locaux:\n"
        f"{str(feedback).strip()}\n"
        "Corrige la proposition en conséquence.\n"
        if str(feedback).strip()
        else ""
    )
    instruction_block = (
        "\nConsigne supplémentaire:\n"
        f"{str(instruction).strip()}\n"
        if str(instruction).strip()
        else ""
    )
    return (
        "Tu prépares un candidat de lexique pour un moteur déterministe. "
        "Réponds uniquement avec un objet JSON, sans texte autour.\n\n"
        "La requête doit être analysée en constructions de surface. "
        "Une construction associe un lemme verbal et des rôles de surface "
        "à un prédicat canonique. Le tour observé est la source de vérité : "
        "n'invente ni outil, ni valeur personnelle, ni réponse finale.\n\n"
        "Règles:\n"
        "- Utilise un prédicat existant s'il convient. Sinon, propose un "
        "nouveau prédicat dans `predicates` et utilise-le dans les "
        "constructions. Les prédicats proposés restent candidats jusqu'à "
        "la validation de la règle.\n"
        "- `predicates` ne contient que les prédicats nouveaux, absents du "
        "registre. Ne recopie jamais un prédicat existant, même pour "
        "ajouter un rôle ou le préciser ; laisse `predicates` vide dans ce "
        "cas.\n"
        "- `surface.lemma` doit être exactement le `verb_lemma` de "
        "l'analyse. Ne remplace jamais un verbe par un synonyme : `ranger` "
        "ne devient pas `déplacer`.\n"
        "- Le prédicat n'est pas le verbe de surface. Pour une réponse "
        "directe statique sans outil, utilise le prédicat existant "
        "`answer`, jamais `être`.\n"
        "- Les clés de `args` sont les rôles du prédicat (`call` utilise "
        "`patient`, `inform` utilise `recipient` et `content`, etc.), "
        "jamais le mot générique `object`. Recopie un rôle de la ligne du "
        "prédicat choisi.\n"
        "- Recopie aussi le `type` du rôle depuis le registre. Pour `call`, "
        "`patient` vaut `person|phone`, pas `text`. N'utilise `text` que "
        "si le registre l'indique.\n"
        "- Chaque objet, objet indirect, préposition et complétive de "
        "l'analyse doit être consommé par un argument de construction avec "
        "le bon `source`, `prep` ou `marker`. Pour une préposition, écris "
        "par exemple `{\"source\": \"prepositional\", \"prep\": "
        "[\"dans\"], \"type\": \"text\", \"required\": true}`. Sinon la "
        "construction ne matchera pas.\n"
        "- Chaque phrase de `positives` doit être couverte par les "
        "constructions proposées et produire le même frame. Si une "
        "reformulation demande une autre construction, ajoute-la ; sinon "
        "retire la reformulation.\n"
        "- `positives` et `negatives` sont des requêtes utilisateur, jamais "
        "la réponse finale. Elles restent à la racine du JSON.\n"
        "- Un prédicat `answer` existe déjà pour une réponse directe sans "
        "outil. Pour une réponse statique : construction sur le verbe "
        "observé, valeurs concrètes dans les `args`, `slot_paths` vide, "
        "`positives` = uniquement la requête observée, `negatives` peut "
        "être vide. Les valeurs concrètes des args suffisent à refuser une "
        "autre entité. Ne transforme pas une valeur fixe en slot.\n"
        "- Exemple statique : « Quelle est la capitale de la France ? » "
        "avec l'analyse object=`la capitale` et prepositional `de`=`la "
        "France` donne une construction `answer`, lemme `être`, args "
        "`content` source object et `pays` source prepositional prep de ; "
        "`slot_paths` est vide. Les valeurs concrètes restent dans les "
        "args pour que « la Belgique » ne matche pas.\n"
        "- `source` vaut object, indirect_object, prepositional, clause "
        "ou subject.\n"
        "- Pour un contenu de type proposition, utilise `source: \"clause\"` "
        "et indique le marqueur de surface observé dans `marker`.\n"
        "- `id` stable: fr.<predicate>.<lemme>.<forme>.v1.\n"
        "- `slot_paths` associe chaque rôle variable à $1, $2, ... avec un "
        "chemin `segments.<index>.args.<role>` "
        "(exemple: `segments.0.args.patient`). Ce champ, comme `positives` "
        "et `negatives`, est à la racine, pas dans une construction.\n"
        "- `positives` contient 1 à 3 reformulations équivalentes.\n"
        "- `negatives` contient 0 à 3 phrases (1 à 3 hors réponse "
        "statique) qui ne doivent pas produire ce frame. Une autre valeur "
        "valide du même slot est un positif, "
        "pas un négatif : pour un appel, `appelle Marie` est positif ; "
        "utilise `appelle ça un problème`. Pour une réponse statique, "
        "ajoute une variante avec une autre entité (par exemple un autre "
        "pays) afin d'interdire un slot trop large.\n"
        "- Ne décris aucun outil, aucun appel et aucune réponse finale.\n\n"
        "Registre des prédicats:\n"
        f"{predicate_lines or '(vide)'}\n\n"
        "Constructions déjà actives:\n"
        f"{active_lines}\n\n"
        "Analyse déterministe de la requête (verbe, objet, prépositions):\n"
        f"{_json_block(analysis, '(indisponible)')}\n\n"
        "Arguments de surface à consommer obligatoirement:\n"
        f"{chr(10).join(_surface_lines(analysis)) or '(aucun)'}\n\n"
        "Tour observé (trajectoire abstraite et réponse éventuelle):\n"
        f"{_json_block(observed_turn, '(aucun)')}\n\n"
        f"Requête:\n{str(request or '').strip()}\n"
        f"{feedback_block}"
        f"{instruction_block}\n"
        "Schéma JSON attendu (adapte-le à la requête):\n"
        f"{json.dumps(schema, ensure_ascii=False)}\n"
    )


def request_proposal(
    client: Any,
    request: str,
    predicates: Any,
    active_constructions: Iterable[Any] = (),
    *,
    analysis: Any = None,
    observed_turn: Any = None,
    feedback: str = "",
    instruction: str = "",
    max_tokens: int = 1200,
) -> dict[str, Any]:
    """Demande une proposition au LLM et la normalise."""
    prompt = build_proposal_prompt(
        request,
        predicates,
        active_constructions,
        analysis=analysis,
        observed_turn=observed_turn,
        feedback=feedback,
        instruction=instruction,
    )
    try:
        raw_complete = getattr(client, "complete_raw", None)
        if callable(raw_complete):
            completion = raw_complete(
                prompt,
                max_tokens=max(128, int(max_tokens)),
                temperature=0.0,
            )
        else:
            completion = client.complete(
                prompt,
                max_tokens=max(128, int(max_tokens)),
                temperature=0.0,
            )
    except Exception as exc:
        raise ProposalError(f"appel LLM impossible: {exc}") from exc
    if not isinstance(completion, dict):
        raise ProposalError("réponse LLM invalide")
    content = completion.get("content")
    if not isinstance(content, str) or not content.strip():
        raise ProposalError("réponse LLM vide")
    return parse_proposal(content)
