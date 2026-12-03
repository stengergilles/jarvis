from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

from .links import SourceLink

REDACTED = "***"

# Les clés de configuration sont sérialisées dans le presse-papiers : on ne
# veut jamais y laisser un secret. La liste est volontairement basée sur des
# suffixes/ensembles complets pour ne pas masquer max_output_tokens par erreur.
_SENSITIVE_EXACT = {
    "apikey",
    "api_key",
    "authorization",
    "bearer",
    "cookie",
    "password",
    "passwd",
    "private_key",
    "secret",
    "token",
}
_SENSITIVE_SUFFIXES = (
    "_api_key",
    "_apikey",
    "_access_key",
    "_access_token",
    "_auth_token",
    "_authorization",
    "_bearer",
    "_password",
    "_passwd",
    "_private_key",
    "_secret",
    "_token",
)


def _normalise_key(key: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(key).lower()).strip("_")


def is_sensitive_key(key: Any) -> bool:
    """Vrai si la clé contient une valeur qui ne doit pas être copiée."""
    normalised = _normalise_key(key)
    if normalised in _SENSITIVE_EXACT:
        return True
    if normalised.endswith(_SENSITIVE_SUFFIXES):
        return True
    return "apikey" in normalised


def redact_value(value: Any, *, redact: bool = True) -> Any:
    """Copie récursivement une valeur en masquant les clés sensibles."""
    if not redact:
        return value
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, item in value.items():
            if is_sensitive_key(key):
                result[str(key)] = (
                    REDACTED if item not in (None, "", [], {}) else ""
                )
            else:
                result[str(key)] = redact_value(item, redact=True)
        return result
    if isinstance(value, (list, tuple)):
        return [redact_value(item, redact=True) for item in value]
    return value


def config_dict(config: Any, *, redact: bool = True) -> dict[str, Any]:
    """Retourne la configuration sous forme de dictionnaire sérialisable."""
    if hasattr(config, "to_dict"):
        data = config.to_dict()
    elif isinstance(config, Mapping):
        data = dict(config)
    else:
        raise TypeError("configuration non sérialisable")
    if not isinstance(data, Mapping):
        raise TypeError("configuration non sérialisable")
    return redact_value(data, redact=redact)


def config_markdown(config: Any, *, redact: bool = True) -> str:
    data = config_dict(config, redact=redact)
    payload = json.dumps(
        data,
        ensure_ascii=False,
        indent=2,
        default=str,
        sort_keys=True,
    )
    return f"```json\n{payload}\n```"


def _source_parts(source: Any) -> tuple[str, str, str]:
    if isinstance(source, SourceLink):
        return source.label, source.title, source.url
    if isinstance(source, Mapping):
        return (
            str(source.get("label") or ""),
            str(source.get("title") or ""),
            str(source.get("url") or ""),
        )
    if isinstance(source, str):
        return "", "", source
    return "", "", str(source)


def _source_line(source: Any) -> str:
    label, title, url = _source_parts(source)
    url = url.strip()
    if not url:
        return ""
    title = title.strip()
    label = label.strip()
    if title and label and label.lower() not in title.lower():
        text = f"{title} — {label}"
    elif title:
        text = title
    elif label:
        text = label
    else:
        text = url
    return f"- [{text}]({url})"


def _unique_sources(messages: Iterable[Mapping[str, Any]]) -> list[Any]:
    sources: list[Any] = []
    seen: set[str] = set()
    for message in messages:
        for source in message.get("sources") or []:
            _, _, url = _source_parts(source)
            key = url.strip().rstrip("/").lower()
            if not key or key in seen:
                continue
            seen.add(key)
            sources.append(source)
    return sources


def sources_markdown(messages: Iterable[Mapping[str, Any]]) -> str:
    lines = [_source_line(source) for source in _unique_sources(messages)]
    return "\n".join(line for line in lines if line)


def message_markdown(message: Mapping[str, Any]) -> str:
    role = str(message.get("role") or "assistant")
    labels = {
        "user": "Utilisateur",
        "assistant": "Jarvis",
        "system": "Système",
        "tool": "Outil",
    }
    text = str(message.get("text") or "").strip()
    if not text:
        return ""
    lines = [f"### {labels.get(role, role)}", "", text]
    source_lines = [
        _source_line(source)
        for source in message.get("sources") or []
    ]
    source_lines = [line for line in source_lines if line]
    if source_lines:
        lines.extend(["", "**Sources**", "", *source_lines])
    return "\n".join(lines).rstrip() + "\n"


def conversation_markdown(messages: Iterable[Mapping[str, Any]]) -> str:
    blocks = [message_markdown(message) for message in messages]
    blocks = [block for block in blocks if block.strip()]
    return "\n".join(blocks).strip() or "_Aucun message._"


def last_exchange_markdown(messages: Iterable[Mapping[str, Any]]) -> str:
    items = list(messages)
    if not items:
        return ""
    start = None
    for index in range(len(items) - 1, -1, -1):
        if str(items[index].get("role") or "") == "user":
            start = index
            break
    if start is None:
        for index in range(len(items) - 1, -1, -1):
            if str(items[index].get("role") or "") == "assistant":
                start = index
                break
    if start is None:
        return ""
    selected = [
        item
        for item in items[start:]
        if str(item.get("role") or "") in {"user", "assistant"}
    ]
    return conversation_markdown(selected)


def all_export_markdown(
    messages: Iterable[Mapping[str, Any]],
    config: Any,
    *,
    version: str,
    generated_at: datetime | None = None,
) -> str:
    items = list(messages)
    timestamp = generated_at or datetime.now().astimezone()
    try:
        stamp = timestamp.isoformat(timespec="seconds")
    except TypeError:
        stamp = str(timestamp)
    data = config_dict(config, redact=True)
    model = data.get("llm_model") or data.get("model") or ""
    provider = data.get("llm_provider") or ""
    lines = [
        "# Jarvis — export complet",
        "",
        f"- Version : {version}",
        f"- Généré le : {stamp}",
    ]
    if provider:
        lines.append(f"- Fournisseur : {provider}")
    if model:
        lines.append(f"- Modèle : {model}")
    lines.extend(
        [
            "",
            "## Configuration active",
            "",
            config_markdown(config, redact=True),
            "",
            "## Conversation",
            "",
            conversation_markdown(items),
        ]
    )
    sources = sources_markdown(items)
    if sources:
        lines.extend(["", "## Sources", "", sources])
    return "\n".join(lines).rstrip() + "\n"
