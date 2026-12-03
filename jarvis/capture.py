#!/usr/bin/env python3
"""Abstraction déterministe d'un tour observé.

Cette couche prépare uniquement une capture composite : elle remplace les
valeurs présentes dans la question par des slots ``$1``, ``$2``… et les
valeurs issues du résultat précédent par des références ``$prev``.
Aucun matching, aucun apprentissage et aucun appel LLM n'ont lieu ici.

Le mode de capture est volontairement unique : ``full``. Une valeur absente
de la question et absente du résultat précédent est conservée telle quelle
dans l'étape. La règle n'est donc pas rejetée pour cause de PII ; les garde-
fous d'exécution (confirmation, risque, contact connu) restent appliqués.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass
from typing import Any, Iterable

from .composite_memory import CompositeStep
from .text import normalize_text

_TOKEN_RE = re.compile(r"[a-z0-9]+")

_RISK_SAFE = "safe"
_RISK_CONFIRM = "confirm"
_RISK_DANGER = "danger"
_RISK_DENIED = "denied"
_RISKS = {_RISK_SAFE, _RISK_CONFIRM, _RISK_DANGER}

_GENERIC_PHONE_CONTROL_ACTIONS = frozenset(
    {
        "battery",
        "wifi",
        "location",
        "torch",
        "vibrate",
        "clipboard_get",
        "volume",
        "brightness",
        "wifi_toggle",
        "media",
    }
)


@dataclass(frozen=True)
class AbstractTrajectory:
    """Trajectoire prête à être stockée dans une capture composite."""

    steps: tuple[CompositeStep, ...]
    answer_value: str = ""


def _tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall(normalize_text(text))


def _find_subsequence(
    haystack: list[str], needle: list[str]
) -> tuple[int, int] | None:
    if not needle:
        return None
    for start in range(len(haystack) - len(needle) + 1):
        if haystack[start : start + len(needle)] == needle:
            return start, start + len(needle)
    return None


def _contains_token_run(haystack: list[str], needle: list[str]) -> bool:
    if not needle or len(needle) > len(haystack):
        return False
    width = len(needle)
    return any(
        haystack[start : start + width] == needle
        for start in range(len(haystack) - width + 1)
    )


def _replace_value_in_args(
    value: Any, target: str, replacement: str
) -> Any:
    if isinstance(value, str):
        return replacement if value == target else value
    if isinstance(value, list):
        return [
            _replace_value_in_args(item, target, replacement)
            for item in value
        ]
    if isinstance(value, dict):
        return {
            key: _replace_value_in_args(item, target, replacement)
            for key, item in value.items()
        }
    return value


_RESULT_METADATA_KEYS = frozenset(
    {
        "action",
        "cancelled",
        "count",
        "error",
        "error_code",
        "intent",
        "kind",
        "limit",
        "manual_send_required",
        "ok",
        "outcome",
        "permission",
        "permission_required",
        "risk",
        "route",
        "source",
        "status",
        "success",
        "tool",
        "total",
        "type",
        "version",
    }
)
_RESULT_IGNORED_VALUES = frozenset(
    {
        "cancelled",
        "confirm",
        "danger",
        "denied",
        "done",
        "error",
        "false",
        "manual send required",
        "none",
        "null",
        "ok",
        "safe",
        "success",
        "true",
    }
)


def result_value_paths(result: Any) -> dict[str, str]:
    """Associe les scalaires d'un résultat à un chemin ``$prev``.

    Le résultat n'est jamais conservé : seuls les chemins sont renvoyés. Une
    valeur présente à plusieurs endroits est ignorée pour éviter une
    référence ambiguë. Les clés de métadonnées (statut, risque, action…)
    sont exclues.
    """
    paths: dict[str, list[str]] = {}

    def walk(value: Any, path: tuple[str, ...]) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                key_text = str(key)
                if key_text.startswith("_") or key_text in _RESULT_METADATA_KEYS:
                    continue
                if not re.fullmatch(r"[A-Za-z0-9_-]+", key_text):
                    continue
                walk(item, path + (key_text,))
            return
        if isinstance(value, (list, tuple)):
            for index, item in enumerate(value):
                walk(item, path + (str(index),))
            return
        if isinstance(value, bool) or value is None:
            return
        if not isinstance(value, (str, int, float)):
            return
        text = str(value).strip()
        if len(text) < 3:
            return
        normalized = normalize_text(text)
        if len(normalized) < 3 or normalized in _RESULT_IGNORED_VALUES:
            return
        if not path:
            return
        reference = "$prev." + ".".join(path)
        paths.setdefault(normalized, []).append(reference)

    walk(result, ())
    return {
        value: references[0]
        for value, references in paths.items()
        if len(references) == 1
    }


def _generic_data_fields(
    tool: str, action: str, args: dict[str, Any]
) -> list[tuple[str, str, str]] | None:
    """Liste les arguments variables d'un outil connu.

    Chaque entrée est ``(clé, valeur, type_de_slot)``. ``None`` signifie que
    l'outil n'est pas capturable.
    """
    fields: list[tuple[str, str, str]] = []

    def add(key: str, slot_type: str) -> None:
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            fields.append((key, value, slot_type))

    if tool == "phone":
        if action in {"call", "sms"}:
            value_key = (
                "value"
                if isinstance(args.get("value"), str)
                and str(args.get("value")).strip()
                else "number"
            )
            value = str(args.get(value_key) or "").strip()
            compact = re.sub(r"[\s().-]+", "", value)
            slot_type = (
                "phone"
                if re.fullmatch(r"\+?[0-9]{3,30}", compact)
                else "person_name"
            )
            add(value_key, slot_type)
            if action == "sms":
                add("extra", "free_text")
        elif action in {
            "open_url",
            "open_app",
            "notify",
            "tts",
            "toast",
            "clipboard_set",
        }:
            add("value", "free_text")
            if action == "notify":
                add("extra", "free_text")
        elif action in _GENERIC_PHONE_CONTROL_ACTIONS:
            return fields
        else:
            return None
    elif tool == "weather":
        for key in ("city", "location", "query"):
            add(key, "free_text")
    elif tool == "contacts":
        if action == "search":
            add("query", "person_name")
        elif action != "list":
            return None
    elif tool == "news":
        add("subject", "free_text")
    elif tool == "files":
        add("path", "path")
        if action == "write":
            add("content", "free_text")
    elif tool == "sms":
        if action == "search":
            add("query", "free_text")
        elif action != "list":
            return None
    elif tool == "calendar":
        if str(args.get("start") or "").strip() or str(
            args.get("end") or ""
        ).strip():
            return None
    else:
        return None
    return fields


def _step_payload(step: Any) -> dict[str, Any]:
    if hasattr(step, "as_dict"):
        step = step.as_dict()
    return dict(step) if isinstance(step, dict) else {}


def abstract_trajectory(
    question: str,
    steps: Iterable[Any],
    *,
    answer: str = "",
) -> AbstractTrajectory | None:
    """Abstrait une trajectoire d'outils en étapes composites.

    Les valeurs présentes dans la question deviennent des slots ``$1``,
    ``$2``… Les valeurs issues du résultat de l'étape précédente deviennent
    des références ``$prev.<chemin>``. Les autres valeurs sont conservées
    telles quelles : le mode unique est ``full``, sans rejet pour PII.
    """
    question_tokens = _tokens(question)
    if not question_tokens:
        return None
    answer_tokens = _tokens(answer)

    prepared: list[
        tuple[
            str,
            dict[str, Any],
            list[tuple[str, str, str]],
            str,
            str,
            dict[str, str],
        ]
    ] = []
    for raw in steps:
        payload = _step_payload(raw)
        tool = str(payload.get("tool") or "").strip()
        if not tool:
            return None
        args = payload.get("args")
        if not isinstance(args, dict):
            args = {}
        action = str(args.get("action") or "").strip().lower()
        fields = _generic_data_fields(tool, action, args)
        if fields is None:
            return None
        risk = str(payload.get("risk") or _RISK_SAFE).strip().lower()
        if risk == _RISK_DENIED:
            return None
        if risk not in _RISKS:
            risk = _RISK_SAFE
        aliases = payload.get("result_aliases")
        if not isinstance(aliases, dict):
            aliases = {}
        prepared.append(
            (
                tool,
                copy.deepcopy(args),
                fields,
                str(payload.get("result_status") or ""),
                risk,
                {
                    str(key): str(value)
                    for key, value in aliases.items()
                    if str(key).strip() and str(value).strip()
                },
            )
        )
    if not prepared:
        return None

    unique: dict[str, tuple[str, str]] = {}
    replacements: dict[str, str] = {}
    answer_values: dict[str, int] = {}
    spans: list[tuple[int, int]] = []

    for step_index, (
        _tool,
        _args,
        fields,
        _status,
        _risk,
        _aliases,
    ) in enumerate(prepared):
        previous_aliases = (
            prepared[step_index - 1][5] if step_index > 0 else {}
        )
        for _key, value, slot_type in fields:
            normalized = value.strip()
            if normalized in unique or normalized in replacements:
                continue
            value_tokens = _tokens(normalized)
            if not value_tokens:
                continue
            match = _find_subsequence(question_tokens, value_tokens)
            if match is not None:
                start, end = match
                if any(
                    not (end <= other_start or start >= other_end)
                    for other_start, other_end in spans
                ):
                    # Valeur ambiguë ou chevauchante : on la laisse littérale
                    # plutôt que de refuser toute la capture.
                    continue
                repeated = False
                for other_start in range(
                    len(question_tokens) - len(value_tokens) + 1
                ):
                    if other_start == start:
                        continue
                    if (
                        question_tokens[
                            other_start : other_start + len(value_tokens)
                        ]
                        == value_tokens
                    ):
                        repeated = True
                        break
                if repeated:
                    continue
                slot = f"${len(unique) + 1}"
                unique[normalized] = (slot, slot_type)
                replacements[normalized] = slot
                spans.append((start, end))
                continue

            alias = previous_aliases.get(normalize_text(normalized))
            if alias:
                replacements[normalized] = alias
                continue
            if (
                step_index == 0
                and slot_type == "free_text"
                and _contains_token_run(answer_tokens, value_tokens)
            ):
                replacements[normalized] = "$prev.value"
                answer_values[normalized] = step_index
                continue
            # Mode full : aucune autre valeur n'est refusée. L'étape garde
            # la valeur brute, y compris un numéro ou un nom hors question.

    if len(answer_values) > 1:
        return None
    answer_value = next(iter(answer_values), "")

    abstracted: list[CompositeStep] = []
    for step_index, (tool, args, fields, status, risk, _aliases) in enumerate(
        prepared
    ):
        args_template = copy.deepcopy(args)
        for key, value, _slot_type in fields:
            normalized = value.strip()
            replacement = replacements.get(normalized)
            if replacement is None:
                continue
            if key in args_template and isinstance(
                args_template[key], str
            ):
                args_template[key] = replacement
            args_template = _replace_value_in_args(
                args_template, value, replacement
            )
            if value != normalized:
                args_template = _replace_value_in_args(
                    args_template, normalized, replacement
                )
            if tool == "news":
                for extra_key in ("query", "news_query", "key"):
                    current = args_template.get(extra_key)
                    if not isinstance(current, str) or not current:
                        continue
                    if current == replacement:
                        continue
                    args_template[extra_key] = re.sub(
                        re.escape(value),
                        replacement,
                        current,
                        flags=re.IGNORECASE,
                    )
        abstracted.append(
            CompositeStep(
                tool=tool,
                args=args_template,
                route=tool,
                intent=tool,
                result_status=status,
                risk=risk,
            )
        )
    return AbstractTrajectory(tuple(abstracted), answer_value)
