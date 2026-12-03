"""Dispatcher minimal : mémoire composite validée, puis LLM.

Il n'y a plus de routeur d'intentions, de garde-fous sémantiques, de NewsGuard
ni de couche de connaissances. Le dispatcher répond à une seule question :
une règle composite validée correspond-elle à ce tour ?

Les outils restent responsables de leur risque, de leur confirmation et de
leurs validations. Le LLM choisit librement les outils pour tout le reste.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .composite_memory import CompositeMatch, CompositeMemory
from .config import Config


@dataclass(frozen=True)
class DispatchDecision:
    """Résultat du dispatcher, avant exécution par l'agent."""

    kind: Literal["memory", "llm"]
    reason: str = ""
    memory: CompositeMatch | None = None


class TurnDispatcher:
    """Ordonne la mémoire composite validée avant le LLM."""

    def __init__(
        self,
        cfg: Config,
        *,
        composite: CompositeMemory | None = None,
    ) -> None:
        self.cfg = cfg
        self.composite = composite

    def decide(self, user_text: str) -> DispatchDecision:
        text = (user_text or "").strip()
        if not text:
            return DispatchDecision(kind="llm", reason="texte vide")
        if self.composite is None or not self.composite.enabled:
            return DispatchDecision(kind="llm", reason="mémoire désactivée")
        match = self.composite.match(text)
        if match is None:
            match = self.composite.match_semantic(text)
            if match is not None:
                return DispatchDecision(
                    kind="memory",
                    reason="règle d'explication validée par thème",
                    memory=match,
                )
            return DispatchDecision(kind="llm", reason="aucune règle mémoire")
        return DispatchDecision(
            kind="memory",
            reason="règle composite validée",
            memory=match,
        )
