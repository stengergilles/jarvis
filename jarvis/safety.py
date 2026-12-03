from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from . import ui
from .config import Config

# Niveaux de risque renvoyés par les outils.
SAFE = "safe"
CONFIRM = "confirm"
DANGER = "danger"
DENIED = "denied"


@dataclass(frozen=True)
class ApprovalRequest:
    """Demande de confirmation présentable par un TUI ou un GUI."""

    tool: str
    args: dict[str, Any]
    risk: str
    reason: str
    dangerous: bool


ApprovalProvider = Callable[[ApprovalRequest], bool]


class Safety:
    """Exécute la politique de risque déclarée par chaque outil.

    La décision de sensibilité appartient à l'outil via ``risk()``. ``Safety``
    ne connaît ni les SMS, ni les appels, ni les chemins : elle demande une
    confirmation pour ``confirm``/``danger``, refuse ``denied`` et journalise.
    """

    def __init__(
        self,
        cfg: Config,
        approval_provider: ApprovalProvider | None = None,
    ) -> None:
        self.cfg = cfg
        self.audit_path = Path(cfg.audit_log).expanduser()
        self.approval_provider = approval_provider

    def authorize(
        self,
        tool: str,
        args: dict[str, Any],
        risk: str,
        reason: str = "",
    ) -> bool:
        if risk == DENIED:
            ui.error(f"Action refusée par l'outil: {reason or tool}")
            self.audit(tool, args, risk, "denied", result=reason)
            return False

        if risk == SAFE:
            self.audit(tool, args, risk, "auto")
            return True

        effective = risk if risk in {CONFIRM, DANGER} else CONFIRM
        approved = self._ask(tool, args, effective, reason)
        self.audit(tool, args, effective, "approved" if approved else "refused")
        return approved

    def _ask(
        self,
        tool: str,
        args: dict[str, Any],
        risk: str,
        reason: str,
    ) -> bool:
        if self.approval_provider is not None:
            request = ApprovalRequest(
                tool=tool,
                args=args,
                risk=risk,
                reason=reason,
                dangerous=risk == DANGER,
            )
            try:
                return bool(self.approval_provider(request))
            except Exception as exc:
                ui.error(f"Confirmation graphique impossible: {exc}")
                return False

        if not sys.stdin.isatty():
            ui.warn("Entrée non interactive : confirmation impossible, action refusée.")
            return False

        label = "DANGEREUX" if risk == DANGER else "confirmation"
        print()
        print(ui.yellow(f"┌─ {label} : {tool}"))
        if reason:
            print(ui.yellow(f"│  {reason}"))
        pretty = json.dumps(args, ensure_ascii=False, indent=2)
        for line in pretty.splitlines()[:20]:
            print(ui.dim(f"│  {line}"))
        if len(pretty.splitlines()) > 20:
            print(ui.dim("│  …"))
        print(ui.yellow("└─"))

        try:
            if risk == DANGER:
                answer = input(ui.red("Tape 'oui' pour confirmer : ")).strip().lower()
                return answer in {"oui", "yes", "y"}
            answer = input(ui.yellow("Confirmer ? [y/N] ")).strip().lower()
            return answer in {"y", "o", "oui", "yes"}
        except (EOFError, KeyboardInterrupt):
            print()
            return False

    # ------------------------------------------------------------------
    # Audit
    # ------------------------------------------------------------------
    def audit(
        self,
        tool: str,
        args: dict[str, Any] | None,
        risk: str,
        decision: str,
        *,
        result: Any = None,
        duration_ms: int | None = None,
    ) -> None:
        try:
            entry: dict[str, Any] = {
                "ts": datetime.now().isoformat(timespec="seconds"),
                "tool": tool,
                "risk": risk,
                "decision": decision,
                "args": _short_json(args),
            }
            if result is not None:
                entry["result"] = _short_json(result)
            if duration_ms is not None:
                entry["duration_ms"] = duration_ms

            self.audit_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.audit_path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception:
            # Le journal ne doit jamais faire planter l'agent.
            pass

    def tail_audit(self, n: int = 20) -> list[dict[str, Any]]:
        if not self.audit_path.exists():
            return []
        try:
            lines = self.audit_path.read_text(encoding="utf-8").splitlines()[-n:]
        except Exception:
            return []
        entries: list[dict[str, Any]] = []
        for line in lines:
            try:
                entries.append(json.loads(line))
            except Exception:
                continue
        return entries


def _short_json(value: Any, limit: int = 1200) -> Any:
    if value is None:
        return None
    try:
        text = json.dumps(value, ensure_ascii=False)
    except Exception:
        text = str(value)
    if len(text) <= limit:
        return value
    return ui.truncate(text, limit)
