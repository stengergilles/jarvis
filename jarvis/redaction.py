from __future__ import annotations

import re

_SECRET_RE = re.compile(
    r"(?i)\b(password|passwd|mot de passe|token|secret|api[_-]?key|"
    r"clé(?: api)?)\b\s*(?:est|:|=)\s*([^\s,;]+)"
)
_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
    re.DOTALL,
)


def redact_text(value: str) -> str:
    """Masque les secrets les plus évidents sans modifier le sens de la phrase."""
    if not value:
        return value
    value = _PRIVATE_KEY_RE.sub("[REDACTED PRIVATE KEY]", value)
    value = _SECRET_RE.sub(
        lambda match: f"{match.group(1)}: [REDACTED]",
        value,
    )
    return value
