from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from . import ui
from .capture import abstract_trajectory, result_value_paths
from .composite import analyze_clauses
from .composite_builder import (
    CompositeBuildError,
    build_composite_payload,
)
from .composite_memory import (
    CompositeCapture,
    CompositeMatch,
    CompositeMemory,
    CompositeProposal,
    CompositeStep,
)
from .composite_proposal import ProposalError, request_proposal
from .config import Config
from .dispatcher import TurnDispatcher
from .env import EnvInfo
from .intent_llm import IntentError, extract_intent
from .llm import LlamaClient, LlamaError
from .parsing import (
    ToolParseError,
    extract_tool_calls,
    normalise_tool_calls,
    sanitize_for_template,
)
from .prompts import build_system_prompt, build_tool_retry_prompt
from .responses import ResponsePlanner
from .safety import DENIED, Safety
from .text import normalize_text
from .tools import ToolRegistry
from .tools.common import sanitize_result
from .toolset import (
    detect_groups,
    select_groups,
    tool_names_for_groups,
)
from .verifier import ResponseVerifier


class ContextError(RuntimeError):
    pass


class MemoryReferenceError(RuntimeError):
    """Référence ``$prev`` absente, ambiguë ou non exploitable."""


EventCallback = Callable[[str, dict[str, Any]], None]

_MISSING = object()


class Agent:
    def __init__(
        self,
        cfg: Config,
        client: LlamaClient,
        registry: ToolRegistry,
        safety: Safety,
        env: EnvInfo,
        composite: CompositeMemory | None = None,
        dispatcher: TurnDispatcher | None = None,
    ) -> None:
        self.cfg = cfg
        self.client = client
        self.registry = registry
        self.safety = safety
        self.env = env
        self.composite = composite
        self.dispatcher = dispatcher or TurnDispatcher(
            cfg, composite=composite
        )
        self.active_tools: tuple[str, ...] = ()
        self._recent_groups: tuple[str, ...] = ()
        self._system_signature: tuple[tuple[str, ...], int, bool, bool] | None = None
        self._sync_system_prompt(force=True)
        self.messages: list[dict[str, Any]] = [
            {"role": "system", "content": self.system_prompt}
        ]
        self.last_prompt_tokens = 0
        self.last_completion: dict[str, Any] | None = None
        self.last_meta: dict[str, Any] = {}
        self.last_route: dict[str, Any] = {}
        self.last_verification: dict[str, Any] | None = None
        self.verifier = (
            ResponseVerifier()
            if getattr(cfg, "response_verification", True)
            else None
        )
        self._turn_evidence: list[dict[str, Any]] = []
        self._turn_capture_steps: list[dict[str, Any]] = []
        self._turn_direct_texts: list[dict[str, Any]] = []
        self._turn_capture_incomplete = False
        self._last_abstract_steps: tuple[CompositeStep, ...] = ()
        self._last_capture_answer = ""
        self._last_capture_answer_value = ""
        self._turn_llm_rounds = 0
        self._turn_llm_calls = 0
        self._turn_tool_calls = 0
        self._turn_tool_retry_done = False
        self.response_planner = (
            ResponsePlanner()
            if getattr(cfg, "local_response_planner", True)
            else None
        )
        self._trimmed = False
        self._call_counter = 0

    # ------------------------------------------------------------------
    # Boucle principale
    # ------------------------------------------------------------------
    def run_turn(self, user_text: str, on_event: EventCallback | None = None) -> str:
        """Exécute un tour utilisateur."""
        user_text = (user_text or "").strip()
        if not user_text:
            return ""
        answer = self._run_turn(user_text, on_event)
        return self._finalize_turn(user_text, answer, on_event)



    def _turn_invariants(self) -> dict[str, Any]:
        bounded = self._turn_llm_rounds <= self.cfg.max_tool_rounds + 1
        return {
            "llm_round_count": self._turn_llm_rounds,
            "llm_call_count": self._turn_llm_calls,
            "tool_call_count": self._turn_tool_calls,
            "bounded_rounds": bounded,
            "ok": bounded,
        }

    def _run_turn(
        self,
        user_text: str,
        on_event: EventCallback | None = None,
    ) -> str:
        on_event = on_event or (lambda _kind, _payload: None)
        user_text = (user_text or "").strip()
        if not user_text:
            self._last_abstract_steps = ()
            self._last_capture_answer = ""
            self._last_capture_answer_value = ""
            return ""
        self.last_route = {}
        self.last_verification = None
        self.last_meta = {}
        self._turn_evidence = []
        self._turn_capture_steps = []
        self._turn_direct_texts = []
        self._turn_capture_incomplete = False
        self._last_abstract_steps = ()
        self._last_capture_answer = ""
        self._last_capture_answer_value = ""
        self._turn_llm_rounds = 0
        self._turn_llm_calls = 0
        self._turn_tool_calls = 0
        self._turn_tool_retry_done = False

        self.messages.append({"role": "user", "content": user_text})
        self._trimmed = False

        dispatched = None
        try:
            dispatched = self.dispatcher.decide(user_text)
        except Exception as exc:
            ui.warn(f"Dispatcher mémoire ignoré: {exc}")

        if (
            dispatched is not None
            and dispatched.kind == "memory"
            and dispatched.memory is not None
        ):
            match = dispatched.memory
            payload = match.payload()
            payload["memory_kind"] = (
                "procedure" if match.rule.steps else "direct"
            )
            payload["kind"] = "memory"
            payload["backend"] = "composite"
            payload["score"] = 1.0
            self.last_route = payload
            on_event("resolution", self.last_route)
            answer = self._run_memory_decision(match, on_event, user_text)
            if answer is not None:
                self.last_meta["resolution"] = "memory"
                return answer
            self.last_route["memory_miss"] = True
        else:
            reason = (
                dispatched.reason
                if dispatched is not None
                else "dispatcher indisponible"
            )
            self.last_route = {"kind": "llm", "reason": reason}
            on_event("resolution", self.last_route)

        # Le LLM ne reçoit que les schémas utiles au tour. Le prompt système
        # est reconstruit uniquement si le groupe ou le backend change.
        self._select_llm_toolset(user_text)
        self._sync_system_prompt()

        for round_index in range(self.cfg.max_tool_rounds + 1):
            prompt, prompt_tokens = self._render_prompt()
            self.last_prompt_tokens = prompt_tokens

            remaining = self._active_context_window() - prompt_tokens - 32
            max_tokens = max(32, min(self.cfg.max_output_tokens, remaining))

            self._turn_llm_rounds += 1
            self._turn_llm_calls += 1
            on_event("llm_start", {"tokens": prompt_tokens, "max_tokens": max_tokens})
            try:
                completion = self.client.complete(
                    prompt,
                    max_tokens=max_tokens,
                    temperature=self.cfg.temperature,
                    top_p=self.cfg.top_p,
                    top_k=self.cfg.top_k,
                    repeat_penalty=self.cfg.repeat_penalty,
                )
            except LlamaError:
                raise
            on_event("llm_end", completion)

            self.last_completion = completion
            self.last_meta = {
                "prompt_tokens": prompt_tokens,
                "max_tokens": max_tokens,
                "round": round_index,
                "timings": completion.get("timings", {}),
            }
            self.last_meta.update(self._backend_meta())

            try:
                calls, text = self._completion_calls(completion)
            except ToolParseError as exc:
                message = f"Le modèle a produit un appel d'outil illisible: {exc}"
                ui.error(message)
                return message

            text = text.strip()

            # Le petit modèle local répond parfois « Je ne sais pas » alors
            # qu'un outil est présenté. Une seule relance avec un prompt
            # ultra-court lui redonne la demande ; le choix de l'outil et des
            # arguments reste entièrement au LLM.
            if (
                not calls
                and self.active_tools
                and self._turn_tool_calls == 0
                and round_index == 0
                and not self._turn_tool_retry_done
                and self._looks_like_tool_abstention(text)
            ):
                retry = self._retry_tool_call(user_text, on_event)
                if retry is not None:
                    calls, retry_text, _, _, _ = retry
                    text = retry_text.strip()

            if not calls:
                answer = text or "(réponse vide — le modèle a peut-être atteint sa limite)"
                self._turn_direct_texts.append(
                    {"round": round_index, "kind": "final", "text": answer}
                )
                self.messages.append({"role": "assistant", "content": answer})
                return answer

            if text:
                self._turn_direct_texts.append(
                    {"round": round_index, "kind": "pre_tool", "text": text}
                )
                on_event("assistant_text", {"text": text})

            for call in calls:
                self._call_counter += 1
                self._turn_tool_calls += 1
                call["id"] = f"call_{self._call_counter}"

            self.messages.append(
                {
                    "role": "assistant",
                    "content": text or None,
                    "tool_calls": calls,
                }
            )

            for call in calls:
                name = call["function"]["name"]
                args = call["function"]["arguments"]
                on_event("tool_call", call)
                result = self._execute_tool(
                    name, args, allowed=set(self.active_tools)
                )
                self._turn_evidence.append(
                    {"name": name, "args": dict(args), "result": result}
                )
                on_event("tool_result", {"name": name, "result": result})
                # Capture différée : on collecte tous les appels du tour pour
                # les grouper en une seule procédure. Un refus, une annulation,
                # une erreur ou un envoi manuel invalide tout le tour.
                self._queue_capture_step(name, args, result)
                self.messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "name": name,
                        "content": json.dumps(
                            result, ensure_ascii=False, separators=(",", ":")
                        ),
                    }
                )

            # Une lecture mono-outil peut être rendue localement : le LLM a
            # déjà choisi l'outil, le planner ne fait que formuler les champs
            # structurés. On évite ainsi un appel de génération final.
            local = self._local_response(user_text, calls, result)
            if local is not None:
                planned, tool_name, action = local
                self.messages.append({"role": "assistant", "content": planned})
                self.last_meta["response_planner"] = "local"
                self.last_meta["planner_tool"] = tool_name
                event: dict[str, Any] = {
                    "tool": tool_name,
                    "planner": "local",
                }
                if action:
                    self.last_meta["planner_action"] = action
                    event["action"] = action
                on_event("local_answer", event)
                return planned

            if round_index >= self.cfg.max_tool_rounds:
                return (
                    f"Limite de {self.cfg.max_tool_rounds} tours d'outils atteinte. "
                    "Dis-moi comment continuer."
                )

        return "Limite d'outils atteinte."

    @staticmethod
    def _completion_calls(
        completion: dict[str, Any],
    ) -> tuple[list[dict[str, Any]], str]:
        """Extrait les appels natifs ou textuels d'une complétion LLM."""
        content = completion.get("content") or ""
        native = completion.get("tool_calls")
        if isinstance(native, list) and native:
            return normalise_tool_calls(native), str(content).strip()
        return extract_tool_calls(content)

    @staticmethod
    def _looks_like_tool_abstention(text: str) -> bool:
        """Une relance outillée n'est utile que si le modèle s'abstient.

        Une vraie réponse textuelle à une question générale ne doit pas être
        transformée en lecture d'outil simplement parce qu'un mot-clé a fait
        présenter l'outil.
        """
        low = (text or "").strip().lower()
        if not low:
            return True
        return any(
            marker in low
            for marker in (
                "je ne sais pas",
                "je ne peux pas",
                "je ne suis pas",
                "je n ai pas",
                "je n'ai pas",
                "desole",
                "désolé",
                "impossible",
                "pas acces",
                "pas accès",
                "aucune information",
            )
        )

    def _retry_tool_call(
        self,
        user_text: str,
        on_event: EventCallback,
    ) -> tuple[list[dict[str, Any]], str, dict[str, Any], int, int] | None:
        """Relance le LLM avec un prompt court s'il n'a appelé aucun outil.

        Le petit modèle local peut répondre « Je ne sais pas » alors qu'un
        outil est présenté. On ne choisit pas l'action à sa place : on lui
        redonne la demande avec un rappel de format ultra-court, et il produit
        lui-même les appels. La relance n'a lieu qu'une fois par tour, avant
        toute exécution d'outil.
        """
        self._turn_tool_retry_done = True
        if not self.active_tools:
            return None
        retry_prompt = build_tool_retry_prompt(
            self.active_tools,
            context_window=self._active_context_window(),
        )
        retry_messages = [{"role": "system", "content": retry_prompt}]
        retry_messages.extend(
            message
            for message in self.messages
            if message.get("role") != "system"
        )
        compact, read_only = self._schema_profile()
        try:
            prompt = self.client.apply_template(
                retry_messages,
                self.registry.schemas_for(
                    self.active_tools,
                    compact=compact,
                    read_only=read_only,
                ),
                enable_thinking=False,
            )
            prompt_tokens = self.client.tokenize(prompt)
        except LlamaError as exc:
            ui.warn(f"Relance outillée ignorée: {exc}")
            return None
        remaining = self._active_context_window() - prompt_tokens - 32
        max_tokens = max(
            32, min(self.cfg.max_output_tokens, remaining)
        )
        self._turn_llm_calls += 1
        on_event(
            "llm_start",
            {
                "tokens": prompt_tokens,
                "max_tokens": max_tokens,
                "retry": "tools",
            },
        )
        try:
            completion = self.client.complete(
                prompt,
                max_tokens=max_tokens,
                temperature=self.cfg.temperature,
                top_p=self.cfg.top_p,
                top_k=self.cfg.top_k,
                repeat_penalty=self.cfg.repeat_penalty,
            )
        except LlamaError as exc:
            ui.warn(f"Relance outillée impossible: {exc}")
            return None
        on_event("llm_end", completion)
        try:
            calls, text = self._completion_calls(completion)
        except ToolParseError as exc:
            ui.warn(f"Relance outillée illisible: {exc}")
            return None
        self.last_completion = completion
        self.last_meta = {
            "prompt_tokens": prompt_tokens,
            "max_tokens": max_tokens,
            "round": 0,
            "retry_tool_prompt": True,
            "timings": completion.get("timings", {}),
        }
        self.last_meta.update(self._backend_meta())
        return calls, text.strip(), completion, prompt_tokens, max_tokens

    def _local_response(
        self,
        user_text: str,
        calls: list[dict[str, Any]],
        result: dict[str, Any],
    ) -> tuple[str, str, str] | None:
        """Rend une lecture mono-outil sans appel LLM final.

        Le LLM a déjà choisi l'outil et ses arguments. Le planner ne décide
        rien : il formule seulement le résultat structuré. Pour le téléphone,
        on exige en plus une intention unique et l'action attendue, afin de ne
        jamais répondre à la batterie quand l'utilisateur demande aussi le
        Wi-Fi.
        """
        planner = self.response_planner
        if (
            planner is None
            or len(calls) != 1
            or self._turn_tool_calls != 1
        ):
            return None
        function = calls[0].get("function") or {}
        name = str(function.get("name") or "")
        args = function.get("arguments") or {}
        if not isinstance(args, dict):
            return None
        if name == "weather" and set(self.active_tools) == {"weather"}:
            planned = planner.render("weather", args, result, user_text)
            return (planned, "weather", "") if planned else None
        if name == "phone" and set(self.active_tools) == {"phone"}:
            action = str(args.get("action") or "").strip().lower()
            if action not in {"battery", "wifi", "location"}:
                return None
            if planner.phone_read_action(user_text) != action:
                return None
            planned = planner.render("phone", args, result, user_text)
            return (planned, "phone", action) if planned else None
        return None

    def _queue_capture_step(
        self, name: str, args: dict[str, Any], result: Any
    ) -> None:
        """Ajoute un appel exécuté à la trajectoire mémoire du tour.

        Un refus, une annulation, une erreur ou un envoi manuel marque le tour
        comme incomplet : aucune partie de ce tour ne doit devenir une règle.
        """
        if self.composite is None or not isinstance(result, dict):
            return
        outcome = str(result.get("outcome") or "")
        if outcome and outcome != "ok":
            # Seul un appel réellement exécuté avec succès peut entrer dans
            # une procédure. Un refus, une annulation, une erreur ou un envoi
            # manuel laisse le tour incomplet : on ne fabrique pas de règle à
            # partir d'une trajectoire partielle.
            self._turn_capture_incomplete = True
            return
        if not outcome:
            if result.get("manual_send_required"):
                outcome = "manual_send_required"
            elif result.get("cancelled"):
                outcome = "cancelled"
            elif result.get("error"):
                outcome = "error"
            else:
                outcome = "ok"
        if outcome != "ok":
            self._turn_capture_incomplete = True
            return
        capture_risk = ""
        tool_impl = self.registry.get(name)
        if tool_impl is not None:
            try:
                capture_risk, _reason = tool_impl.risk(
                    sanitize_for_template(args)
                )
            except Exception:
                capture_risk = ""
        self._turn_capture_steps.append(
            {
                "tool": name,
                "args": dict(args),
                "result_status": outcome,
                "risk": capture_risk,
                # Les valeurs du résultat ne sont pas conservées : seuls les
                # chemins $prev sont mémorisés pour l'étape suivante.
                "result_aliases": result_value_paths(result),
            }
        )

    def _capture_turn_tools(
        self, user_text: str, *, final_answer: str = ""
    ) -> None:
        """Prépare la trajectoire abstraite d'un tour d'outils.

        Les appels d'un même tour forment une seule procédure. Une trajectoire
        incomplète est ignorée en entier, y compris une éventuelle réponse
        directe : on ne capture jamais un tour partiel. Le mode de capture est
        ``full`` : les valeurs hors question sont conservées, sauf celles qui
        viennent du résultat précédent et deviennent des références ``$prev``.
        """
        steps = list(self._turn_capture_steps)
        incomplete = self._turn_capture_incomplete
        self._turn_capture_steps = []
        self._turn_capture_incomplete = False
        self._last_abstract_steps = ()
        self._last_capture_answer = ""
        self._last_capture_answer_value = ""
        if self.composite is None or not steps:
            return
        if incomplete:
            return
        direct_text = self._direct_answer_text(final_answer)
        self._last_capture_answer = direct_text
        try:
            trajectory = abstract_trajectory(
                user_text, steps, answer=direct_text
            )
        except Exception as exc:
            ui.warn(f"Capture composite ignorée: {exc}")
            return
        if trajectory is None:
            return
        self._last_abstract_steps = trajectory.steps
        self._last_capture_answer_value = trajectory.answer_value

    def _direct_answer_text(self, final_answer: str) -> str:
        """Extrait une réponse directe statique d'un tour mixte.

        Priorité au texte émis avant les appels d'outils. À défaut, on garde
        les phrases de la réponse finale qui ne contiennent aucune valeur
        issue des résultats d'outils : le POC ne fige ni numéro ni contact.
        """
        if not getattr(self.cfg, "memory_capture_answers", False):
            return ""
        blocked = self._tool_result_values()
        candidates = [
            str(item.get("text") or "")
            for item in self._turn_direct_texts
            if item.get("kind") == "pre_tool"
        ]
        # La réponse finale contient souvent la partie directe et le résultat
        # d'outil dans des phrases distinctes. On la filtre aussi, sans
        # remplacer un éventuel texte pré-outil.
        candidates.append(str(final_answer or ""))
        kept: list[str] = []
        for candidate in candidates:
            kept.extend(self._direct_text_sentences(candidate, blocked))
        # Conserver l'ordre observé sans répéter une phrase identique.
        return " ".join(dict.fromkeys(part for part in kept if part)).strip()

    @staticmethod
    def _is_refusal(text: str) -> bool:
        normalized = str(text or "").strip().lower()
        return normalized.startswith(
            (
                "je ne sais pas",
                "je ne peux pas",
                "je ne suis pas",
                "je ne connais pas",
                "désolé",
                "desole",
                "impossible",
            )
        )

    def _tool_result_values(self) -> tuple[str, ...]:
        """Valeurs scalaires des résultats, normalisées pour filtrage."""
        values: set[str] = set()

        def walk(value: Any) -> None:
            if isinstance(value, dict):
                for item in value.values():
                    walk(item)
                return
            if isinstance(value, (list, tuple)):
                for item in value:
                    walk(item)
                return
            if isinstance(value, bool) or value is None:
                return
            if not isinstance(value, (str, int, float)):
                return
            text = normalize_text(str(value))
            if len(text) < 3:
                return
            if text in {
                "ok",
                "done",
                "true",
                "false",
                "none",
                "null",
                "success",
                "error",
            }:
                return
            values.add(text)

        for item in self._turn_evidence:
            walk(item.get("result"))
        return tuple(sorted(values, key=len, reverse=True))

    @staticmethod
    def _direct_text_sentences(
        text: str, blocked: tuple[str, ...]
    ) -> list[str]:
        """Découpe et retire les phrases qui citent un résultat d'outil."""
        parts = re.split(r"(?<=[.!?…])\s+|\n+", str(text or "").strip())
        kept: list[str] = []
        for part in parts:
            sentence = part.strip()
            normalized = normalize_text(sentence)
            if not normalized:
                continue
            if any(value and value in normalized for value in blocked):
                continue
            if normalized.startswith(
                (
                    "je vais ",
                    "je cherche ",
                    "je regarde ",
                    "je consulte ",
                    "je verifie ",
                    "un instant",
                    "un moment",
                    "voici ",
                )
            ):
                continue
            kept.append(sentence)
        return kept

    def _finalize_turn(
        self,
        user_text: str,
        answer: str,
        on_event: EventCallback | None,
    ) -> str:
        """Qualifie la réponse finale contre les preuves d'outils du tour."""
        self._capture_turn_tools(user_text, final_answer=answer)
        self.last_meta["turn"] = self._turn_invariants()
        final_answer = answer
        # Une règle composite validée est une décision de confiance : le
        # vérificateur de réponse ne la rejuge pas.
        trusted_memory = self.last_meta.get("kind") == "memory"
        if answer and self.verifier is not None and not trusted_memory:
            try:
                result = self.verifier.verify(
                    user_text,
                    answer,
                    self._turn_evidence,
                    route=self.last_route,
                )
            except Exception as exc:
                # Une vérification défaillante ne doit jamais bloquer une
                # réponse déjà produite ; on la laisse passer sans la certifier.
                ui.warn(f"Vérification de réponse ignorée: {exc}")
            else:
                meta = result.as_meta()
                self.last_verification = meta
                self.last_meta["verification"] = meta
                if on_event is not None:
                    on_event("verification", meta)
                if result.modified and result.answer != answer:
                    self._replace_last_assistant_answer(answer, result.answer)
                final_answer = result.answer
        self._maybe_capture_composite_turn(user_text, final_answer)
        return final_answer

    def _maybe_capture_composite_turn(
        self, user_text: str, answer: str
    ) -> None:
        """Capture le tour LLM sans rappeler le LLM.

        La proposition de constructions/prédicats est différée à
        ``/memory review`` ou ``validate``. Le tour capturé reste inactif.
        """
        if self.composite is None:
            return
        if not getattr(self.cfg, "memory_capture_composite", False):
            return
        if self.last_meta.get("resolution") == "memory":
            return
        if self.last_meta.get("kind") == "memory":
            return
        if self._turn_llm_calls <= 0:
            return
        turn = self._turn_invariants()
        if not turn.get("bounded_rounds"):
            return
        if self._turn_llm_rounds > self.cfg.max_tool_rounds + 1:
            return
        answer_low = (answer or "").strip().lower()
        if answer_low.startswith(
            (
                "limite de ",
                "limite d'outils",
                "limite d outils",
            )
        ):
            return
        steps = self._last_abstract_steps
        if self._turn_tool_calls:
            answer_text = self._last_capture_answer
            answer_value = self._last_capture_answer_value
        else:
            answer_text = self._direct_answer_text(answer)
            answer_value = ""
        if self._is_refusal(answer_text):
            answer_text = ""
        if not steps and not answer_text:
            return
        try:
            self.composite.capture_turn(
                user_text,
                steps=[step.as_dict() for step in steps],
                answer=answer_text,
                answer_value=answer_value,
                source="llm",
            )
        except Exception as exc:
            ui.warn(f"Capture composite ignorée: {exc}")

    def _replace_last_assistant_answer(
        self, original: str, replacement: str
    ) -> None:
        """Remplace la réponse finale dans l'historique envoyé au LLM."""
        for message in reversed(self.messages):
            if (
                message.get("role") == "assistant"
                and message.get("content") == original
            ):
                message["content"] = replacement
                return
        self.messages.append({"role": "assistant", "content": replacement})

    # ------------------------------------------------------------------
    # Mémoire de connaissances
    # ------------------------------------------------------------------





    # ------------------------------------------------------------------
    # Mémoire composite
    # ------------------------------------------------------------------
    def composite_status(self) -> dict[str, Any]:
        if self.composite is None:
            return {
                "enabled": False,
                "path": "",
                "active": 0,
                "base_constructions": 0,
                "local_constructions": 0,
                "candidate_constructions": 0,
                "deprecated_constructions": 0,
                "predicates": 0,
                "rules": 0,
                "candidates": 0,
                "validated": 0,
                "executable": 0,
                "rejected": 0,
            }
        return self.composite.status()

    def composite_entries(
        self, *, status: str | None = None, limit: int = 50
    ) -> list[Any]:
        if self.composite is None:
            return []
        return self.composite.list_rules(status=status, limit=limit)

    def composite_get(self, rule_id: int) -> Any | None:
        if self.composite is None:
            return None
        return self.composite.get_rule(rule_id)

    def composite_validate(self, rule_id: int) -> Any | None:
        if self.composite is None:
            return None
        rule = self.composite.approve(rule_id)
        if rule is not None:
            rule = self._ensure_rule_semantics(rule)
        return rule

    def composite_extract_semantics(
        self, rule_id: int
    ) -> tuple[Any | None, str]:
        if self.composite is None:
            return None, "mémoire composite indisponible"
        rule = self.composite.get_rule(int(rule_id))
        if rule is None:
            return None, f"règle composite {rule_id} introuvable"
        try:
            result = extract_intent(self.client, str(rule.text or ""))
        except (IntentError, LlamaError) as exc:
            return rule, str(exc)
        except Exception as exc:
            return rule, f"{type(exc).__name__}: {exc}"
        positives = result.positives or (str(rule.text or ""),)
        updated = self.composite.set_rule_semantics(
            rule.id,
            result.intent,
            result.topic,
            confidence=result.confidence,
            source="llm",
            positives=positives,
            negatives=result.negatives,
        )
        if updated is None:
            return rule, "enregistrement sémantique impossible"
        return updated, ""

    def composite_set_semantics(
        self, rule_id: int, intent: str, topic: str
    ) -> Any | None:
        if self.composite is None:
            return None
        return self.composite.set_rule_semantics(
            int(rule_id),
            intent,
            topic,
            confidence=1.0,
            source="manual",
        )

    def composite_add_semantic_example(
        self,
        rule_id: int,
        text: str,
        *,
        negative: bool = False,
    ) -> Any | None:
        if self.composite is None:
            return None
        rule = self.composite.get_rule(int(rule_id))
        if rule is None or not rule.semantic_intent or not rule.semantic_topic:
            return None
        example = str(text or "").strip()
        if not example:
            return None
        positives = list(rule.semantic_positives)
        negatives = list(rule.semantic_negatives)
        target = negatives if negative else positives
        if example not in target:
            target.append(example)
        return self.composite.set_rule_semantics(
            rule.id,
            rule.semantic_intent,
            rule.semantic_topic,
            confidence=rule.semantic_confidence,
            source="manual",
            positives=positives,
            negatives=negatives,
        )

    def composite_reject(self, rule_id: int) -> Any | None:
        if self.composite is None:
            return None
        return self.composite.reject(rule_id)

    def composite_revoke(self, rule_id: int) -> Any | None:
        if self.composite is None:
            return None
        return self.composite.revoke(rule_id)

    def composite_match(self, text: str) -> Any | None:
        if self.composite is None:
            return None
        return self.composite.match(text)

    def composite_snapshot(self) -> dict[str, Any]:
        if self.composite is None:
            return {"version": 1, "constructions": [], "rules": []}
        return self.composite.snapshot()

    def composite_clear(self) -> int:
        if self.composite is None:
            return 0
        return self.composite.clear()

    def composite_capture_turn(
        self,
        user_text: str,
        steps: Any = (),
        *,
        answer: str = "",
        answer_value: str = "",
    ) -> CompositeCapture | None:
        """Capture un tour LLM pour une revue/validation ultérieure."""
        if self.composite is None:
            return None
        return self.composite.capture_turn(
            user_text,
            steps=[
                step.as_dict() if hasattr(step, "as_dict") else dict(step)
                for step in steps
            ],
            answer=str(answer or ""),
            answer_value=str(answer_value or ""),
            source="llm",
        )

    def composite_captures(
        self, *, status: str | None = None, limit: int = 50
    ) -> list[CompositeCapture]:
        if self.composite is None:
            return []
        return self.composite.list_captures(status=status, limit=limit)

    def composite_get_capture(
        self, capture_id: int
    ) -> CompositeCapture | None:
        if self.composite is None:
            return None
        return self.composite.get_capture(capture_id)

    def composite_prepare_capture(
        self, capture_id: int
    ) -> CompositeProposal | None:
        """Fait proposer le frame par le LLM, puis le valide localement."""
        if self.composite is None:
            return None
        capture = self.composite.get_capture(int(capture_id))
        if capture is None:
            return None
        if capture.status == "rejected":
            return CompositeProposal(False, "capture rejetée")
        try:
            proposal = self.composite_propose(
                capture.request,
                steps=[step.as_dict() for step in capture.steps],
                answer=capture.answer,
                answer_value=capture.answer_value,
            )
        except Exception as exc:
            proposal = CompositeProposal(
                False, f"préparation impossible: {exc}"
            )
        if proposal.ok and proposal.rule is not None:
            self.composite.mark_capture_prepared(
                capture.id, proposal.rule.id
            )
        else:
            self.composite.mark_capture_failed(
                capture.id, proposal.reason
            )
        return proposal

    def composite_generalize(
        self, rule_id: int, target: str | None = None
    ) -> CompositeProposal:
        """Généralise une règle, ou crée un alias pour une phrase cible.

        Sans ``target``, demande au LLM des variantes de surface du candidat.
        Avec ``target``, crée un candidat distinct pour cette phrase exacte,
        en conservant la réponse et la trajectoire de la règle source. Les
        deux chemins restent inactifs avant validation humaine.
        """
        if self.composite is None:
            return CompositeProposal(False, "mémoire composite indisponible")
        rule = self.composite.get_rule(int(rule_id))
        if rule is None:
            prepared = self.composite_prepare_capture(int(rule_id))
            if prepared is not None and prepared.rule is not None:
                rule = prepared.rule
        if rule is None:
            return CompositeProposal(
                False, f"candidat composite {rule_id} introuvable"
            )
        target_text = str(target or "").strip()
        if target_text:
            if target_text.lower() == str(rule.text or "").strip().lower():
                return CompositeProposal(
                    False, "la phrase cible est identique à la règle source"
                )
            instruction = (
                "Alias de règle : la phrase cible fournie par l'utilisateur "
                "doit produire la même réponse et la même trajectoire que la "
                "règle source. Propose la construction qui couvre exactement "
                "cette phrase cible. Ne change ni la réponse, ni les valeurs "
                "fixes, ni les étapes, et n'élargis pas les valeurs en slots."
            )
            return self.composite_propose(
                target_text,
                steps=[step.as_dict() for step in rule.steps],
                answer=rule.answer,
                answer_value=rule.answer_value,
                max_attempts=2,
                llm_instruction=instruction,
            )
        if rule.status not in {"candidate", "rejected"}:
            return CompositeProposal(
                False,
                "sans phrase cible, la généralisation est possible sur un "
                "candidat ou une règle révoquée; pour associer une phrase "
                "précise, utilise /memory generalize <id> <phrase>; "
                f"statut actuel: {rule.status}",
            )
        instruction = (
            "Généralisation explicite d'une règle candidate existante. "
            "La réponse et la trajectoire observées sont fixes et ne doivent "
            "pas changer. Propose 1 à 3 paraphrases utilisateur équivalentes "
            "et les constructions nécessaires pour les reconnaître. "
            "N'élargis jamais une valeur concrète en slot: une autre entité "
            "ne doit pas produire cette réponse. Les paraphrases sont des "
            "demandes, pas la réponse finale. Réutilise les constructions "
            "actives quand elles conviennent et ne duplique pas inutilement."
        )
        return self.composite_propose(
            rule.text,
            steps=[step.as_dict() for step in rule.steps],
            answer=rule.answer,
            answer_value=rule.answer_value,
            force_llm=True,
            llm_instruction=instruction,
        )

    def _ensure_rule_semantics(self, rule: Any) -> Any:
        if rule is None:
            return None
        if getattr(rule, "steps", ()) or not str(
            getattr(rule, "answer", "") or ""
        ).strip():
            return rule
        if (
            getattr(rule, "semantic_intent", "")
            and getattr(rule, "semantic_topic", "")
            and getattr(rule, "semantic_positives", ())
        ):
            return rule
        if self.composite is None or not getattr(
            self.cfg, "memory_intent_llm", True
        ):
            return rule
        rule_id = int(getattr(rule, "id", 0) or 0)
        if rule_id <= 0:
            return rule
        try:
            result = extract_intent(self.client, str(rule.text or ""))
            positives = result.positives or (str(rule.text or ""),)
            updated = self.composite.set_rule_semantics(
                rule_id,
                result.intent,
                result.topic,
                confidence=result.confidence,
                source="llm",
                positives=positives,
                negatives=result.negatives,
            )
        except (IntentError, LlamaError):
            return rule
        except Exception:
            return rule
        return updated or rule

    def composite_reject_capture(
        self, capture_id: int
    ) -> CompositeCapture | None:
        if self.composite is None:
            return None
        return self.composite.reject_capture(int(capture_id))

    def composite_predicates(
        self, *, status: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        if self.composite is None:
            return []
        return self.composite.list_predicates(
            status=status, limit=limit
        )

    def composite_propose(
        self,
        request: str,
        *,
        steps: Any = None,
        step_bindings: dict[str, str] | None = None,
        answer: str = "",
        answer_value: str = "",
        max_attempts: int = 2,
        force_llm: bool = False,
        llm_instruction: str = "",
    ) -> CompositeProposal:
        """Construit un candidat, puis le revalide localement.

        La surface et la trajectoire suffisent pour construire la plupart des
        règles : la décomposition en clauses, les arguments et les slots sont
        déterministes. Un LLM API ne sert qu'en repli lorsque cette
        construction ne couvre pas le tour. Les
        prédicats et les constructions restent candidats jusqu'à validation
        explicite.
        """
        if self.composite is None:
            return CompositeProposal(
                False, "mémoire composite indisponible"
            )
        captured_steps: list[dict[str, Any]] = []
        if steps is not None:
            captured_steps = [
                step.as_dict() if hasattr(step, "as_dict") else dict(step)
                for step in steps
            ]

        # 1) Construction déterministe à partir de l'analyse de surface et
        #    de la trajectoire abstraite. Aucun appel LLM, aucun état modifié
        #    tant que CompositeMemory.propose n'a pas validé le candidat.
        force_generalization = bool(force_llm)
        builder_reason = ""
        try:
            payload = build_composite_payload(
                request,
                captured_steps,
                answer=answer,
                answer_value=answer_value,
                predicates=self.composite.predicates,
                parser=getattr(self.composite, "_parser", None),
            )
        except CompositeBuildError as exc:
            builder_reason = str(exc)
        except Exception as exc:
            builder_reason = f"construction déterministe impossible: {exc}"
        else:
            try:
                proposal = self.composite.propose(
                    request,
                    payload["constructions"],
                    slot_paths=payload["slot_paths"],
                    predicates=payload.get("predicates", ()),
                    positives=payload.get("positives", ()),
                    negatives=payload.get("negatives", ()),
                    steps=captured_steps,
                    step_bindings=step_bindings,
                    answer=answer,
                    answer_value=answer_value,
                    source="deterministic",
                )
            except Exception as exc:
                builder_reason = f"validation locale impossible: {exc}"
            else:
                if proposal.ok and not force_generalization:
                    return proposal
                if proposal.ok and force_generalization:
                    builder_reason = (
                        "candidat exact existant; généralisation demandée"
                    )
                else:
                    builder_reason = proposal.reason
                    if "déjà validée" in proposal.reason:
                        return proposal

        # 2) Repli LLM API uniquement.
        backend = getattr(self.client, "backend", None)
        if backend != "api":
            reason = builder_reason or "aucune construction déterministe"
            return CompositeProposal(
                False,
                f"{reason}; proposition LLM réservée au backend API",
            )

        observed_turn = {
            "tool_calls": captured_steps,
            "answer": str(answer or ""),
        }
        try:
            analysis = analyze_clauses(
                request, parser=getattr(self.composite, "_parser", None)
            )
        except Exception:
            analysis = []
        prepare = getattr(self.client, "prepare_turn", None)
        if callable(prepare):
            try:
                prepare()
            except Exception as exc:
                reason = f"LLM indisponible: {exc}"
                if builder_reason:
                    reason = f"{builder_reason}; {reason}"
                return CompositeProposal(False, reason)
        max_tokens = min(
            1800,
            max(
                512,
                int(getattr(self.cfg, "max_output_tokens", 256)) * 4,
            ),
        )
        last = CompositeProposal(False, builder_reason or "proposition LLM vide")
        feedback = builder_reason
        for _attempt in range(max(1, int(max_attempts))):
            try:
                payload = request_proposal(
                    self.client,
                    request,
                    self.composite.predicates,
                    self.composite.active_constructions(),
                    analysis=analysis,
                    observed_turn=observed_turn,
                    feedback=feedback,
                    instruction=llm_instruction,
                    max_tokens=max_tokens,
                )
            except ProposalError as exc:
                last = CompositeProposal(False, str(exc))
                feedback = (
                    f"Réponse LLM invalide: {exc}. "
                    "Renvoie uniquement l'objet JSON demandé."
                )
                if builder_reason:
                    feedback = f"{builder_reason}. {feedback}"
                continue
            except Exception as exc:
                last = CompositeProposal(
                    False, f"proposition LLM invalide: {exc}"
                )
                feedback = str(exc)
                if builder_reason:
                    feedback = f"{builder_reason}. {feedback}"
                continue
            try:
                proposal = self.composite.propose(
                    request,
                    payload["constructions"],
                    slot_paths=payload["slot_paths"],
                    predicates=payload.get("predicates", ()),
                    positives=payload["positives"],
                    negatives=payload["negatives"],
                    steps=captured_steps,
                    step_bindings=step_bindings,
                    answer=answer,
                    answer_value=answer_value,
                    source="llm",
                )
            except Exception as exc:
                proposal = CompositeProposal(
                    False, f"validation locale impossible: {exc}"
                )
            if proposal.ok:
                return proposal
            last = proposal
            feedback = proposal.reason
            if "déjà validée" in proposal.reason:
                break
        if builder_reason and builder_reason not in last.reason:
            return CompositeProposal(
                False,
                f"{builder_reason}; proposition LLM: {last.reason}",
            )
        return last

    @staticmethod
    def _substitute_memory_args(
        value: Any,
        bindings: dict[str, str],
        previous: Any | None = None,
    ) -> Any:
        """Remplace les slots et les références d'exécution ``$prev``.

        ``$prev`` n'est jamais un slot du patron : il désigne le résultat du
        segment précédent. La forme ``$prev.champ`` extrait un champ typé de
        ce résultat (``$prev.value``, ``$prev.content``, ``$prev.number``,
        ``$prev.contacts.0.numbers.0.number``). Une référence absente,
        ambiguë ou non scalaire lève une erreur et interrompt la procédure
        plutôt que d'envoyer un texte littéral.
        """
        if isinstance(value, str):
            def replace(match: re.Match[str]) -> str:
                key = match.group(1)
                if key.startswith("prev"):
                    path = key[4:].lstrip(".")
                    return Agent._resolve_prev_reference(previous, path)
                return bindings.get(key, match.group(0))

            return re.sub(
                r"\$(prev(?:\.[A-Za-z0-9_\-\[\]]+)*|\d+)",
                replace,
                value,
            )
        if isinstance(value, list):
            return [
                Agent._substitute_memory_args(item, bindings, previous)
                for item in value
            ]
        if isinstance(value, dict):
            return {
                key: Agent._substitute_memory_args(item, bindings, previous)
                for key, item in value.items()
            }
        return value

    @staticmethod
    def _resolve_prev_reference(previous: Any | None, path: str) -> str:
        """Résout ``$prev`` ou ``$prev.<chemin>`` en texte injectable."""
        if previous is None:
            if path:
                raise MemoryReferenceError(
                    f"référence $prev.{path} sans résultat précédent"
                )
            raise MemoryReferenceError(
                "référence $prev sans résultat précédent"
            )

        if path:
            value = Agent._extract_prev_field(previous, path)
        else:
            value = Agent._previous_text(previous)

        if isinstance(value, str):
            text = value.strip()
        elif isinstance(value, (int, float, bool)):
            text = str(value)
        elif value is None:
            text = ""
        else:
            raise MemoryReferenceError(
                f"référence $prev.{path} non scalaire"
            )
        if not text:
            if path:
                raise MemoryReferenceError(
                    f"référence $prev.{path} absente du résultat précédent"
                )
            raise MemoryReferenceError(
                "référence $prev sans résultat précédent"
            )
        return text

    @staticmethod
    def _previous_text(previous: Any) -> str:
        """Texte de repli du segment précédent, sans extraction typée."""
        if isinstance(previous, str):
            return previous
        if isinstance(previous, dict):
            for key in ("text", "answer", "content"):
                value = previous.get(key)
                if isinstance(value, str) and value.strip():
                    return value
        return ""

    @staticmethod
    def _extract_prev_field(previous: Any, path: str) -> Any:
        """Extrait un champ d'un résultat précédent.

        Le chemin accepte les points et les index de liste :
        ``content``, ``contacts.0.numbers.0.number`` ou
        ``contacts[0].numbers[0].number``. Un nom simple absent à la racine
        est cherché récursivement, mais uniquement s'il est unique : c'est ce
        qui permet ``$prev.number`` sur un résultat de contacts. Une
        ambiguïté échoue volontairement.
        """
        if isinstance(previous, str):
            if path in {"text", "answer"}:
                return previous
            raise MemoryReferenceError(
                f"référence $prev.{path} absente du résultat précédent"
            )
        if not isinstance(previous, dict):
            raise MemoryReferenceError(
                f"référence $prev.{path} absente du résultat précédent"
            )

        tokens = Agent._prev_path_tokens(path)
        if not tokens:
            raise MemoryReferenceError(
                f"référence $prev.{path} absente du résultat précédent"
            )
        value = Agent._walk_prev_path(previous, tokens)
        if value is not _MISSING and value is not None:
            return value

        if len(tokens) == 1 and isinstance(tokens[0], str):
            key = tokens[0]
            if key in {"text", "answer"}:
                text = Agent._previous_text(previous)
                if text:
                    return text
            matches = Agent._find_prev_key(previous, key)
            if len(matches) == 1:
                return matches[0]
            if len(matches) > 1:
                raise MemoryReferenceError(
                    f"référence $prev.{path} ambiguë dans le résultat "
                    "précédent"
                )
        raise MemoryReferenceError(
            f"référence $prev.{path} absente du résultat précédent"
        )

    @staticmethod
    def _prev_path_tokens(path: str) -> list[str | int]:
        tokens: list[str | int] = []
        for match in re.finditer(r"\[(\d+)\]|([^.\[\]]+)", path):
            if match.group(1) is not None:
                tokens.append(int(match.group(1)))
                continue
            piece = match.group(2)
            tokens.append(int(piece) if piece.isdigit() else piece)
        return tokens

    @staticmethod
    def _walk_prev_path(value: Any, tokens: list[str | int]) -> Any:
        current = value
        for token in tokens:
            if isinstance(token, int):
                if not isinstance(current, list) or token >= len(current):
                    return _MISSING
                current = current[token]
            else:
                if not isinstance(current, dict) or token not in current:
                    return _MISSING
                current = current[token]
        return current

    @staticmethod
    def _find_prev_key(value: Any, key: str) -> list[Any]:
        found: list[Any] = []
        if isinstance(value, dict):
            for name, item in value.items():
                if name == key:
                    found.append(item)
                found.extend(Agent._find_prev_key(item, key))
        elif isinstance(value, list):
            for item in value:
                found.extend(Agent._find_prev_key(item, key))
        return found

    @staticmethod
    def _previous_result(
        tool: str,
        result: dict[str, Any],
        args: dict[str, Any],
        rendered: str,
    ) -> dict[str, Any] | None:
        """Construit le résultat structuré du segment pour ``$prev.<champ>``."""
        text = Agent._memory_result_text(tool, result, args, rendered)
        if isinstance(result, dict):
            data = dict(result)
            if text:
                if not (
                    isinstance(data.get("text"), str)
                    and data["text"].strip()
                ):
                    data["text"] = text
                if not (
                    isinstance(data.get("answer"), str)
                    and data["answer"].strip()
                ):
                    data["answer"] = text
            return data or None
        return {"text": text} if text else None

    def _format_memory_step(
        self,
        tool: str,
        result: dict[str, Any],
        args: dict[str, Any],
        user_text: str,
        *,
        index: int,
        total: int,
    ) -> str:
        """Formate une étape mémoire exécutée, sans réinterpréter la demande."""
        if isinstance(result, dict) and result.get("error"):
            return f"Action impossible : {result['error']}"

        if tool in {"news", "knowledge", "search", "weather"}:
            answer = str(result.get("answer") or "").strip()
            if answer:
                return answer

        planner = self.response_planner
        if planner is not None:
            try:
                rendered = planner.render(tool, args, result, user_text)
            except Exception:
                rendered = None
            if rendered:
                return rendered

        if tool == "contacts":
            return self._format_contacts_result(args, result)

        if total == 1:
            return "Action exécutée."
        return f"Étape {index}/{total} exécutée."

    @staticmethod
    def _memory_result_text(
        tool: str,
        result: dict[str, Any],
        args: dict[str, Any],
        rendered: str,
    ) -> str:
        """Texte de repli du résultat précédent pour ``$prev``.

        Le rendu utilisateur peut être une simple confirmation d'étape. Pour
        une lecture de fichier, ``$prev`` doit recevoir le contenu lu, pas
        « Étape 1/2 exécutée. ».
        """
        if isinstance(result, dict):
            for key in ("content", "text", "answer"):
                value = result.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
            if tool == "contacts":
                return Agent._format_contacts_result(args, result)
        return rendered.strip()

    @staticmethod
    def _format_contacts_result(
        args: dict[str, Any], result: dict[str, Any]
    ) -> str:
        query = str(args.get("query") or "").strip()
        contacts = result.get("contacts")
        if not isinstance(contacts, list):
            contacts = []
        if not contacts:
            provider_rows = result.get("provider_rows")
            if provider_rows == 0:
                return "Aucun contact n'est accessible dans l'annuaire Android."
            if query:
                return f"Je ne trouve aucun contact correspondant à « {query} »."
            return "Aucun contact trouvé."

        lines: list[str] = []
        for entry in contacts[:5]:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "(sans nom)").strip()
            numbers: list[str] = []
            for item in entry.get("numbers") or []:
                if not isinstance(item, dict):
                    continue
                number = str(item.get("number") or "").strip()
                if not number:
                    continue
                label = str(item.get("type") or "").strip()
                if label and label != "autre":
                    numbers.append(f"{number} ({label})")
                else:
                    numbers.append(number)
            lines.append(f"{name} : {', '.join(numbers)}" if numbers else name)
        if not lines:
            return "Aucun contact trouvé."
        if len(lines) == 1:
            return f"{lines[0]}."
        suffix = "…" if len(contacts) > len(lines) else ""
        return "Contacts trouvés :\n" + "\n".join(lines) + suffix

    def _run_memory_decision(
        self,
        match: CompositeMatch,
        on_event: EventCallback,
        user_text: str = "",
    ) -> str | None:
        """Exécute une règle composite validée, sans LLM.

        La règle est déjà validée : aucune couche sémantique ne la rejuge. Pour
        une procédure, chaque outil applique lui-même son risque, sa
        confirmation et ses validations d'arguments.
        """
        if self.composite is None or not self.composite.enabled:
            return None
        rule = match.rule
        if rule.status != "validated":
            return None
        kind = "procedure" if rule.steps else "direct"
        bindings = dict(match.bindings)
        memory_meta = {
            "id": rule.id,
            "key": rule.rule_key,
            "kind": kind,
            "backend": "composite",
            "score": 1.0,
            "bindings": dict(bindings),
        }

        def record_hit() -> None:
            self.composite.record_hit(rule.id)

        def memory_failure(answer: str, stage: str) -> str:
            self.messages.append({"role": "assistant", "content": answer})
            self.last_meta = {
                "kind": "memory",
                "route": rule.rule_key,
                "stage": stage,
                "memory": memory_meta,
            }
            return answer

        if kind == "direct":
            answer = str(rule.answer or "").strip()
            if not answer:
                return None
            record_hit()
            self.messages.append({"role": "assistant", "content": answer})
            self.last_prompt_tokens = 0
            self.last_completion = None
            self.last_meta = {
                "kind": "memory",
                "route": rule.rule_key,
                "stage": "memory_direct",
                "score": 1.0,
                "memory": memory_meta,
                "timings": {"tool_ms": 0.0},
            }
            on_event("memory_hit", memory_meta)
            return answer

        if not rule.steps:
            return None

        steps = list(rule.steps)
        available = set(self.registry.names())
        missing = [step.tool for step in steps if step.tool not in available]
        if missing and rule.source == "knowledge_template":
            # Un gabarit de connaissance n'est pas une procédure apprise :
            # si l'outil est absent, le tour doit simplement repartir au LLM.
            return None
        for step in steps:
            if step.tool not in available:
                return memory_failure(
                    "La procédure mémoire est indisponible : l'outil "
                    f"{step.tool} n'est pas installé.",
                    "memory_tool_missing",
                )

        direct_answer = str(rule.answer or "").strip()
        started = time.perf_counter()
        formatted: list[str] = []
        completed = 0
        failure: str | None = None
        previous: dict[str, Any] | None = None
        if direct_answer:
            previous = {
                "text": direct_answer,
                "answer": direct_answer,
            }
            answer_value = str(rule.answer_value or "").strip()
            if answer_value:
                previous["value"] = answer_value
        for index, step in enumerate(steps, start=1):
            try:
                step_args = self._substitute_memory_args(
                    dict(step.args), bindings, previous
                )
            except MemoryReferenceError as exc:
                failure = (
                    f"Procédure mémoire interrompue à l'étape "
                    f"{index}/{len(steps)} : {exc}."
                )
                break
            if not isinstance(step_args, dict):
                step_args = {}
            self._call_counter += 1
            self._turn_tool_calls += 1
            call = {
                "id": f"call_{self._call_counter}",
                "type": "function",
                "function": {
                    "name": step.tool,
                    "arguments": dict(step_args),
                },
            }
            on_event("tool_call", call)
            result = self._execute_tool(step.tool, dict(step_args))
            if isinstance(result, dict) and result.get("defer_to_llm"):
                # Fait absent des sources : ne pas transformer l'absence en
                # échec de procédure. Le LLM reprend la main avec les outils
                # disponibles et peut chercher ou s'abstenir.
                return None
            self._turn_evidence.append(
                {
                    "name": step.tool,
                    "args": dict(step_args),
                    "result": result,
                }
            )
            on_event("tool_result", {"name": step.tool, "result": result})
            if (
                isinstance(result, dict)
                and result.get("error")
                and rule.source == "knowledge_template"
            ):
                # Les gabarits dynamiques (météo, actualités, fait) ne doivent
                # jamais être remplacés par une réponse LLM inventée. On rend
                # une abstention explicite, sans relancer le modèle.
                label = {
                    "weather": "météo",
                    "news": "actualités",
                    "knowledge": "connaissance",
                    "search": "recherche",
                }.get(step.tool, step.tool)
                return memory_failure(
                    f"Je ne sais pas : {label} indisponible "
                    f"({result['error']}).",
                    "memory_source_error",
                )
            rendered = self._format_memory_step(
                step.tool,
                result,
                step_args,
                user_text,
                index=index,
                total=len(steps),
            )
            formatted.append(rendered)
            if isinstance(result, dict) and result.get("error"):
                failure = (
                    f"Procédure mémoire interrompue à l'étape "
                    f"{index}/{len(steps)} : {result['error']}"
                )
                break
            completed += 1
            previous = self._previous_result(
                step.tool, result, step_args, rendered
            )

        tool_ms = (time.perf_counter() - started) * 1000
        answer_parts = ([direct_answer] if direct_answer else []) + formatted
        if failure:
            answer_parts.append(failure)
        answer = "\n".join(answer_parts)
        if not answer:
            answer = "Procédure mémoire exécutée."
        if failure is None:
            record_hit()
        self.messages.append({"role": "assistant", "content": answer})
        self.last_prompt_tokens = 0
        self.last_completion = None
        memory_meta["steps"] = len(steps)
        memory_meta["completed_steps"] = completed
        memory_meta["direct_answer"] = bool(direct_answer)
        self.last_meta = {
            "kind": "memory",
            "route": rule.rule_key,
            "stage": "memory_procedure",
            "composite": True,
            "score": 1.0,
            "memory": memory_meta,
            "timings": {"tool_ms": round(tool_ms, 3)},
        }
        on_event("memory_hit", memory_meta)
        return answer

    # ------------------------------------------------------------------
    # Sélection dynamique des outils
    # ------------------------------------------------------------------
    def _select_llm_toolset(self, user_text: str) -> None:
        previous = self._recent_groups
        groups = select_groups(
            user_text,
            previous=previous,
            max_groups=2,
        )
        available = self.registry.names()
        names = tool_names_for_groups(groups, available)
        # Ne conserver que les groupes réellement enregistrés (desktop sans
        # outils personnels, par exemple).
        valid_groups = tuple(
            group
            for group in groups
            if tool_names_for_groups((group,), available)
        )
        used_previous = not detect_groups(user_text) and bool(valid_groups)
        # Le groupe précédent sert à une seule relance. Si la relance est
        # utilisée, il est oublié après ce tour : on ne présente pas un outil
        # indéfiniment à cause d'une ancienne action.
        self._recent_groups = () if used_previous else valid_groups
        self.active_tools = names

    def _api_backend(self) -> bool:
        return getattr(self.client, "backend", None) == "api"

    def _large_context_backend(self) -> bool:
        return self._api_backend()

    def _schema_profile(self) -> tuple[bool, bool]:
        compact = not self._large_context_backend()
        return compact, False

    def _sync_system_prompt(self, *, force: bool = False) -> None:
        """Reconstruit le prompt si les outils actifs ou le backend changent."""
        context_window = self._active_context_window()
        compact, read_only = self._schema_profile()
        signature = (self.active_tools, context_window, compact, read_only)
        if not force and signature == self._system_signature:
            return
        self.system_prompt = build_system_prompt(
            self.cfg,
            self.env,
            self.registry,
            tool_names=self.active_tools,
            context_window=context_window,
            compact=compact,
            minimal=read_only,
        )
        self._system_signature = signature
        if getattr(self, "messages", None):
            self.messages[0] = {
                "role": "system",
                "content": self.system_prompt,
            }

    def _active_context_window(self) -> int:
        return int(
            getattr(
                self.client,
                "context_window",
                self.cfg.llm_context_window,
            )
        )

    def _prompt_budget(self) -> int:
        return max(
            32,
            min(
                self._active_context_window()
                - self.cfg.max_output_tokens
                - 64,
                self.cfg.max_prompt_tokens,
            ),
        )

    def _backend_meta(self) -> dict[str, Any]:
        backend = getattr(self.client, "backend", None)
        if not backend:
            return {}
        url = getattr(self.client, "base_url", None)
        meta: dict[str, Any] = {"backend": backend}
        if url:
            meta["backend_url"] = url
        return meta

    # ------------------------------------------------------------------
    # Outils
    # ------------------------------------------------------------------
    def _execute_tool(
        self,
        name: str,
        args: dict[str, Any],
        *,
        allowed: set[str] | None = None,
    ) -> dict[str, Any]:
        if allowed is not None and name not in allowed:
            try:
                denied_args = sanitize_for_template(args)
            except Exception:
                denied_args = args
            if not isinstance(denied_args, dict):
                denied_args = {}
            reason = f"outil non présenté pour ce tour: {name}"
            self.safety.audit(
                name,
                denied_args,
                DENIED,
                "not_active",
                result=reason,
            )
            return {
                "error": f"outil non disponible pour ce tour: {name}",
                "outcome": "not_active",
            }

        tool = self.registry.get(name)
        if tool is None:
            return {"error": f"outil inconnu: {name}", "outcome": "unknown"}

        try:
            sanitized_args = sanitize_for_template(args)
            if not isinstance(sanitized_args, dict):
                return {"error": "arguments invalides", "outcome": "invalid"}
            risk, reason = tool.risk(sanitized_args)
        except Exception as exc:
            return {
                "error": f"arguments invalides: {exc}",
                "outcome": "invalid",
            }

        if risk == DENIED:
            self.safety.audit(name, sanitized_args, risk, "denied", result=reason)
            return {
                "error": f"action refusée: {reason}",
                "outcome": "denied",
                "denied": True,
            }

        if not self.safety.authorize(name, sanitized_args, risk, reason):
            return {
                "error": "action refusée par l'utilisateur",
                "outcome": "cancelled",
                "cancelled": True,
            }

        started = time.monotonic()
        try:
            result = tool.execute(sanitized_args)
            if not isinstance(result, dict):
                result = {"result": result}
        except Exception as exc:
            result = {
                "error": f"{type(exc).__name__}: {exc}",
                "outcome": "error",
            }

        result = sanitize_result(result, self.cfg.max_tool_output)
        if isinstance(result, dict) and result.get("error"):
            result.setdefault("outcome", "error")
        duration_ms = int((time.monotonic() - started) * 1000)
        self.safety.audit(
            name,
            sanitized_args,
            risk,
            "result",
            result=result,
            duration_ms=duration_ms,
        )
        return result

    # ------------------------------------------------------------------
    # Contexte / template
    # ------------------------------------------------------------------
    def _render_prompt(self) -> tuple[str, int]:
        self._sync_system_prompt()
        budget = self._prompt_budget()
        last_error: Exception | None = None

        compact, read_only = self._schema_profile()
        for _ in range(30):
            try:
                prompt = self.client.apply_template(
                    self.messages,
                    self.registry.schemas_for(
                        self.active_tools,
                        compact=compact,
                        read_only=read_only,
                    ),
                    enable_thinking=False,
                )
            except LlamaError as exc:
                raise ContextError(f"template impossible: {exc}") from exc

            try:
                tokens = self.client.tokenize(prompt)
            except LlamaError:
                tokens = _estimate_tokens(prompt)
                last_error = None

            self.last_prompt_tokens = tokens
            if tokens <= budget:
                return prompt, tokens

            if self._drop_oldest_turn():
                continue

            raise ContextError(
                f"prompt trop long ({tokens} tokens pour un budget de {budget}). "
                "Réduis ta demande ou utilise /reset."
            )

        raise ContextError(
            f"impossible de réduire le prompt suffisamment"
            + (f" ({last_error})" if last_error else "")
        )

    def _drop_oldest_turn(self) -> bool:
        user_indices = [
            index
            for index, message in enumerate(self.messages)
            if message.get("role") == "user"
        ]
        if len(user_indices) < 2:
            return False

        second_user = user_indices[1]
        del self.messages[1:second_user]
        if not self._trimmed:
            print(ui.dim("(historique tronqué pour tenir dans le contexte)"))
            self._trimmed = True
        return True

    def reset(self) -> None:
        self.active_tools = ()
        self._recent_groups = ()
        self._system_signature = None
        self._sync_system_prompt(force=True)
        self.messages = [{"role": "system", "content": self.system_prompt}]
        self.last_prompt_tokens = 0
        self.last_completion = None
        self.last_meta = {}
        self.last_route = {}
        self.last_verification = None
        self._turn_evidence = []
        self._turn_capture_steps = []
        self._turn_direct_texts = []
        self._turn_capture_incomplete = False
        self._last_abstract_steps = ()
        self._last_capture_answer = ""
        self._last_capture_answer_value = ""
        self._turn_llm_rounds = 0
        self._turn_llm_calls = 0
        self._turn_tool_calls = 0
        self._turn_tool_retry_done = False
        self._trimmed = False

    def context_info(self) -> dict[str, Any]:
        active_context = self._active_context_window()
        budget = self._prompt_budget()
        info = {
            "messages": len(self.messages),
            "prompt_tokens": self.last_prompt_tokens,
            "context_window": active_context,
            "api_context_window": self.cfg.llm_context_window,
            "max_prompt_tokens": self.cfg.max_prompt_tokens,
            "prompt_budget": budget,
            "headroom": budget - self.last_prompt_tokens,
            "max_output_tokens": self.cfg.max_output_tokens,
            "slot_cache": self.slot_save_file(),
            "tools": list(self.active_tools),
            "all_tools": self.registry.names(),
            "tool_groups": list(self._recent_groups),
            "verification": self.last_verification,
            "turn": self._turn_invariants(),
        }
        info.update(self._backend_meta())
        return info

    # ------------------------------------------------------------------
    # Cache de prompt persistant
    # ------------------------------------------------------------------
    def slot_save_file(self) -> str:
        return self.cfg.slot_save_file

    def slot_meta_file(self) -> str:
        return self.cfg.slot_meta_file

    def _slot_meta_path(self) -> Path:
        return Path(self.cfg.slot_dir) / self.slot_meta_file()

    def _slot_meta(self) -> dict[str, Any]:
        props: dict[str, Any] = {}
        try:
            props = self.client.props()
        except LlamaError:
            pass
        compact, read_only = self._schema_profile()
        tools_json = json.dumps(
            self.registry.schemas_for(
                self.active_tools,
                compact=compact,
                read_only=read_only,
            ),
            sort_keys=True,
            ensure_ascii=False,
        )
        return {
            "model_alias": props.get("model_alias"),
            "model_path": props.get("model_path"),
            "build_info": props.get("build_info"),
            "context_window": self._active_context_window(),
            "toolset": list(self.active_tools),
            "system_prompt_sha256": hashlib.sha256(
                self.system_prompt.encode("utf-8")
            ).hexdigest(),
            "tools_sha256": hashlib.sha256(tools_json.encode("utf-8")).hexdigest(),
            "slot_file": self.slot_save_file(),
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }

    def _write_slot_meta(self) -> None:
        path = self._slot_meta_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self._slot_meta(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    def restore_cache(self) -> dict[str, Any] | None:
        """Restaure le préfixe système+outils si le cache est compatible."""
        if not self.cfg.auto_restore or self._api_backend():
            return None
        meta_path = self._slot_meta_path()
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except Exception as exc:
            return {"error": f"métadonnées de cache illisibles: {exc}"}
        if not isinstance(meta, dict):
            return {"error": "métadonnées de cache invalides"}

        current = self._slot_meta()
        for key in (
            "model_alias",
            "model_path",
            "build_info",
            "context_window",
            "toolset",
            "system_prompt_sha256",
            "tools_sha256",
        ):
            if meta.get(key) != current.get(key):
                return {"skipped": f"cache incompatible ({key})"}

        try:
            result = self.client.restore_slot(self.slot_save_file())
        except LlamaError as exc:
            return {"error": str(exc)}
        result = dict(result)
        result["restored"] = True
        return result

    # ------------------------------------------------------------------
    # Warmup du cache de prompt
    # ------------------------------------------------------------------
    def warmup(self) -> dict[str, Any]:
        if self._api_backend():
            return {
                "skipped": (
                    "le cache de prompt est géré par le fournisseur API, "
                    "pas par Jarvis"
                )
            }
        if not self.messages:
            return {}
        self._sync_system_prompt()
        # Le template exige au moins un message user pour être appliqué.
        # On ne garde que le préfixe commun jusqu'au rôle user inclus :
        # le vrai prompt (system + outils + rôle user + contenu) étend
        # exactement ce préfixe. Sauvegarder un faux contenu "warmup"
        # casserait la réutilisation pour les modèles hybrides/recurrents.
        warmup_messages = [
            self.messages[0],
            {"role": "user", "content": "warmup"},
        ]
        compact, read_only = self._schema_profile()
        prompt = self.client.apply_template(
            warmup_messages,
            self.registry.schemas_for(
                self.active_tools,
                compact=compact,
                read_only=read_only,
            ),
            enable_thinking=False,
            add_generation_prompt=False,
        )
        prefix = _warmup_prefix(prompt)

        tokens = self.client.tokenize(prefix)
        if tokens >= self._active_context_window() - 8:
            raise ContextError(
                f"prompt système trop long pour le warmup ({tokens} tokens)"
            )
        started = time.monotonic()
        # n_predict=0 traite le prompt sans ajouter de token généré au slot :
        # le KV reste exactement au préfixe commun.
        completion = self.client.complete(
            prefix,
            max_tokens=0,
            temperature=0.0,
            top_p=1.0,
            top_k=1,
            repeat_penalty=1.0,
        )
        result: dict[str, Any] = {
            "tokens": tokens,
            "duration_s": round(time.monotonic() - started, 1),
            "timings": completion.get("timings", {}),
        }
        try:
            result["saved"] = self.client.save_slot(self.slot_save_file())
        except LlamaError as exc:
            result["save_error"] = str(exc)
        else:
            try:
                self._write_slot_meta()
            except OSError as exc:
                result["meta_error"] = str(exc)
        return result

def _warmup_prefix(prompt: str) -> str:
    """Garde le préfixe commun jusqu'au rôle user inclus."""
    prefix = prompt.rstrip("\n")
    for marker in ("<|im_start|>user\n", "<|turn>user\n"):
        index = prompt.rfind(marker)
        if index != -1:
            prefix = prompt[: index + len(marker)]
            break
    return prefix


def _estimate_tokens(text: str) -> int:
    return max(1, int(len(text) / 3.5) + 8)
