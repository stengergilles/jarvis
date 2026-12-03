from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Sequence

from ..parsing import sanitize_model_text


def which(name: str) -> str | None:
    return shutil.which(name)


def available(name: str) -> bool:
    return which(name) is not None


def run_command(
    cmd: str | Sequence[str],
    *,
    timeout: int = 30,
    cwd: str | Path | None = None,
    input_text: str | None = None,
    env_extra: dict[str, str] | None = None,
) -> tuple[int, str, str]:
    """Exécute une commande et retourne (code, stdout, stderr).

    Ne lève pas : les erreurs sont converties en code + message.
    """
    env = os.environ.copy()
    env.update(
        {
            "NO_COLOR": "1",
            "TERM": "dumb",
            "PAGER": "cat",
            "GIT_PAGER": "cat",
            "SYSTEMD_PAGER": "cat",
            "GIT_TERMINAL_PROMPT": "0",
        }
    )
    if env_extra:
        env.update({str(k): str(v) for k, v in env_extra.items()})

    try:
        kwargs: dict[str, Any] = {}
        if input_text is None:
            # Évite qu'une commande (ex: `cmd package list packages`) consomme
            # l'entrée standard du CLI.
            kwargs["stdin"] = subprocess.DEVNULL
        else:
            kwargs["input"] = input_text

        proc = subprocess.run(
            cmd,
            shell=isinstance(cmd, str),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(1, min(int(timeout), 120)),
            cwd=str(cwd) if cwd else None,
            env=env,
            **kwargs,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except subprocess.TimeoutExpired as exc:
        stdout = _to_text(exc.stdout)
        stderr = _to_text(exc.stderr)
        return 124, stdout, (stderr + f"\nTimeout après {timeout}s").strip()
    except FileNotFoundError as exc:
        return 127, "", f"Commande introuvable: {exc}"
    except Exception as exc:
        return 1, "", f"{type(exc).__name__}: {exc}"


def _to_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


def read_text_file(path: str | Path, max_bytes: int = 131072) -> tuple[str, bool]:
    raw = Path(path).read_bytes()
    truncated = len(raw) > max_bytes
    text = raw[:max_bytes].decode("utf-8", "replace")
    return text, truncated


def read_sysfs(path: str | Path) -> str | None:
    try:
        value = Path(path).read_text(encoding="utf-8", errors="replace").strip()
        return value or None
    except Exception:
        return None


def truncate_middle(text: str, limit: int) -> str:
    text = str(text)
    if len(text) <= limit:
        return text
    head = max(0, int(limit * 0.7))
    tail = max(0, limit - head - 48)
    removed = len(text) - head - tail
    return (
        text[:head]
        + f"\n… [{removed} caractères tronqués] …\n"
        + (text[-tail:] if tail else "")
    )


def sanitize_result(value: Any, limit: int) -> Any:
    """Nettoie récursivement un résultat d'outil avant de le mettre au prompt."""
    if isinstance(value, dict):
        return {str(k): sanitize_result(v, limit) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [sanitize_result(v, limit) for v in value]
    if isinstance(value, str):
        return sanitize_model_text(truncate_middle(value, limit), limit)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return sanitize_model_text(truncate_middle(str(value), limit), limit)


def compact_json(value: Any, limit: int = 3000) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except Exception:
        text = str(value)
    return truncate_middle(text, limit)
