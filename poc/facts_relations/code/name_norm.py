from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from dictionary import lemma

BASE = Path(__file__).resolve().parent
ROLES_PATH = BASE / "token_roles.json"


def load_roles() -> dict[str, set[str]]:
    payload = json.loads(ROLES_PATH.read_text(encoding="utf-8"))
    return {
        "function": set(payload.get("function") or []),
        "shape": set(payload.get("shape") or []),
        "measure": set(payload.get("measure") or []),
        "group": set(payload.get("group") or []),
    }


ROLES = load_roles()


def tokenize(name: str) -> list[str]:
    return [token for token in re.split(r"[_\s]+", str(name).lower()) if token]


def classify_role(tokens: list[str]) -> str | None:
    for token in tokens:
        if token in ROLES["shape"]:
            return "shape"
        if token in ROLES["measure"]:
            return "measure"
        if token in ROLES["group"]:
            return "group"
    return None


def normalize_name(name: str, value_type: str | None = None) -> dict[str, Any]:
    tokens = tokenize(name)
    content = [token for token in tokens if token not in ROLES["function"]]

    role_tokens: list[str] = []
    concept_tokens: list[str] = []

    if "of" in tokens:
        of_index = tokens.index("of")
        before = [token for token in tokens[:of_index] if token not in ROLES["function"]]
        after = [token for token in tokens[of_index + 1 :] if token not in ROLES["function"]]
        if after:
            role_tokens = before
            concept_tokens = after
        else:
            concept_tokens = content
    else:
        if len(content) > 1:
            head = content[-1]
            if classify_role([head]) is not None:
                role_tokens = [head]
                concept_tokens = content[:-1]
            else:
                concept_tokens = content
        else:
            concept_tokens = content

    role_type = classify_role(role_tokens)
    role = role_tokens[0] if role_tokens else None
    if role_type is None and value_type == "list" and "shape" in ROLES:
        # The value type itself is a shape signal, but we only move a role
        # word if one is present; we do not invent tokens.
        pass

    concept_parts = []
    for token in concept_tokens:
        base = lemma(token, "n")
        concept_parts.append(base or token)
    concept = "_".join(concept_parts) or "_".join(content)

    return {
        "raw": name,
        "tokens": tokens,
        "content_tokens": content,
        "concept": concept,
        "role": role,
        "role_type": role_type,
        "value_type": value_type,
    }
