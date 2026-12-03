from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from .intent_llm import ALLOWED_INTENTS
from .llm import LlamaError
from .llm_settings import PROVIDERS, apply_model_settings, status_lines

if TYPE_CHECKING:
    from .session import JarvisSession


@dataclass(frozen=True)
class CommandSpec:
    name: str
    summary: str
    usage: str
    needs_arg: bool = False
    choices: tuple[str, ...] = ()
    group: str = "général"


@dataclass
class CommandResult:
    status: str = "ok"  # ok | error | quit | clear
    message: str = ""
    data: Any = None
    events: list[dict[str, Any]] = field(default_factory=list)


class CommandService:
    """Commandes `/` indépendantes du terminal, partagées par le TUI et le GUI.

    La logique d'exécution ne doit jamais imprimer directement : le terminal
    affiche `CommandResult.message`, le GUI peut le rendre autrement.
    """

    def __init__(self, session: "JarvisSession") -> None:
        self.session = session
        self._specs = [
            CommandSpec("/help", "affiche les commandes", "/help"),
            CommandSpec("/reset", "efface l'historique de conversation", "/reset"),
            CommandSpec("/tools", "liste les outils disponibles", "/tools"),
            CommandSpec("/context", "tokens et budget du contexte", "/context"),
            CommandSpec("/health", "état du LLM", "/health"),
            CommandSpec("/props", "informations du moteur", "/props"),
            CommandSpec(
                "/model",
                "configure le LLM des tours non mémoire",
                "/model [status|test|list|provider|model|base-url|timeout|context]",
                choices=(
                    "status",
                    "test",
                    "list",
                    "provider",
                    "model",
                    "base-url",
                    "timeout",
                    "context",
                ),
                group="LLM",
            ),
            CommandSpec("/warmup", "préchauffe le cache du prompt", "/warmup"),
            CommandSpec("/audit", "dernières entrées du journal", "/audit [n]"),
            CommandSpec("/system", "affiche le prompt système", "/system"),
            CommandSpec("/config", "configuration active", "/config"),
            CommandSpec("/platform", "informations sur la plateforme", "/platform"),
            CommandSpec(
                "/poc",
                "POC de diagnostic par le LLM",
                "/poc [intent|tools]",
                choices=("intent", "tools"),
                group="diagnostic",
            ),
            CommandSpec(
                "/memory",
                "mémoire composite validée",
                "/memory [status|list [n]|review [n]|show <id>|"
                "generalize <id> [texte]|intent <id> [intent topic]|"
                "example <id> positive|negative <texte>|"
                "validate <id>|reject <id>|revoke <id>|"
                "predicates [base|active|candidate]|match <texte>|"
                "clear confirm]",
                choices=(
                    "status",
                    "list",
                    "review",
                    "show",
                    "generalize",
                    "intent",
                    "example",
                    "validate",
                    "reject",
                    "revoke",
                    "predicates",
                    "match",
                    "clear",
                ),
                group="connaissances",
            ),
            CommandSpec(
                "/news",
                "actualités récentes (lecture seule)",
                "/news [sujet]",
                group="connaissances",
            ),
            CommandSpec(
                "/facts",
                "faits atomiques et provenance",
                "/facts [status|list [n]|show <id>|verify <id>|"
                "delete <id>|clear confirm]",
                choices=("status", "list", "show", "verify", "delete", "clear"),
                group="connaissances",
            ),
            CommandSpec(
                "/sync",
                "synchronise le cache contacts/agenda/SMS",
                "/sync [status|run]",
                choices=("status", "run"),
                group="données",
            ),
            CommandSpec(
                "/saf",
                "dossier partagé Android via SAF",
                "/saf [status|grant|revoke]",
                choices=("status", "grant", "revoke"),
                group="fichiers",
            ),
            CommandSpec("/clear", "efface l'écran ou la conversation", "/clear"),
            CommandSpec("/quit", "quitte Jarvis", "/quit"),
        ]
        self._handlers: dict[str, Callable[[str], CommandResult]] = {
            "/help": self._help,
            "/reset": self._reset,
            "/tools": self._tools,
            "/context": self._context,
            "/health": self._health,
            "/props": self._props,
            "/model": self._model,
            "/warmup": self._warmup,
            "/audit": self._audit,
            "/system": self._system,
            "/config": self._config,
            "/platform": self._platform,
            "/poc": self._poc,
            "/memory": self._memory,
            "/news": self._news,
            "/facts": self._facts,
            "/sync": self._sync,
            "/saf": self._saf,
            "/clear": self._clear,
            "/quit": self._quit,
        }

    def specs(self) -> list[CommandSpec]:
        return list(self._specs)

    def execute(self, line: str) -> CommandResult:
        raw = (line or "").strip()
        if not raw.startswith("/"):
            return CommandResult(status="error", message="Commande attendue: /help.")
        parts = raw.split(maxsplit=1)
        name = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""
        handler = self._handlers.get(name)
        if handler is None:
            return CommandResult(
                status="error",
                message=f"Commande inconnue: {name}. Tape /help.",
            )
        try:
            return handler(arg)
        except Exception as exc:
            return CommandResult(
                status="error",
                message=f"{type(exc).__name__}: {exc}",
            )

    # ------------------------------------------------------------------
    # Commandes de base
    # ------------------------------------------------------------------
    def _help(self, arg: str) -> CommandResult:
        lines = ["Commandes disponibles:"]
        groups: dict[str, list[CommandSpec]] = {}
        for spec in self._specs:
            groups.setdefault(spec.group, []).append(spec)
        for group, specs in groups.items():
            lines.append(f"\n{group}:")
            for spec in specs:
                lines.append(f"  {spec.usage:42s} {spec.summary}")
        lines.append(
            "\nAstuce: dans le GUI, les commandes sans argument ont un bouton "
            "dédié; les autres ouvrent un champ de saisie."
        )
        return CommandResult(message="\n".join(lines))

    def _reset(self, arg: str) -> CommandResult:
        self.session.agent.reset()
        return CommandResult(message="Historique de conversation effacé.")

    def _tools(self, arg: str) -> CommandResult:
        lines = ["Outils disponibles:"]
        for tool in self.session.registry:
            lines.append(f"  - {tool.name}: {tool.description}")
        lines.append(f"\nPlateforme: {self.session.env.summary()}")
        return CommandResult(message="\n".join(lines))

    def _context(self, arg: str) -> CommandResult:
        info = self.session.agent.context_info()
        lines = [f"  {key}: {value}" for key, value in info.items()]
        return CommandResult(message="\n".join(lines), data=info)

    def _health(self, arg: str) -> CommandResult:
        ok = self.session.client.health()
        return CommandResult(
            status="ok" if ok else "error",
            message="Moteur OK." if ok else "Moteur injoignable.",
            data={"healthy": ok},
        )

    def _poc(self, arg: str) -> CommandResult:
        action = (arg or "intent").strip().lower()
        if action == "intent":
            from .intent_poc import format_intent_poc, run_intent_poc

            report = run_intent_poc(self.session.client)
            return CommandResult(
                status="ok" if not report.error else "error",
                message=format_intent_poc(report),
                data=report,
            )
        if action == "tools":
            from .tool_intent_poc import (
                format_tool_intent_poc,
                run_tool_intent_poc,
            )

            report = run_tool_intent_poc(self.session.client)
            return CommandResult(
                status="ok" if not report.error else "error",
                message=format_tool_intent_poc(report),
                data=report,
            )
        return CommandResult(
            status="error",
            message="Usage: /poc intent|tools.",
        )

    def _props(self, arg: str) -> CommandResult:
        try:
            props = self.session.client.props()
        except LlamaError as exc:
            return CommandResult(status="error", message=str(exc))
        keys = (
            "model_alias",
            "model_path",
            "context_window",
            "provider",
            "api_url",
            "total_slots",
            "build_info",
            "bos_token",
            "eos_token",
        )
        lines = [f"  {key}: {props[key]}" for key in keys if key in props]
        return CommandResult(
            message="\n".join(lines) or "(aucune propriété retournée)",
            data=props,
        )

    def _model(self, arg: str) -> CommandResult:
        cfg = self.session.cfg
        parts = (arg or "").strip().split(maxsplit=1)
        action = parts[0].lower() if parts else ""
        value = parts[1].strip() if len(parts) > 1 else ""
        if not action or action in {"status", "état", "etat"}:
            return CommandResult(
                message="\n".join(status_lines(cfg)),
                data=status_lines(cfg),
            )
        if action == "test":
            client = self.session.client
            healthy = client.health()
            lines = [
                f"  backend : {getattr(client, 'backend', '?')}",
                f"  health  : {'ok' if healthy else 'KO'}",
            ]
            list_models = getattr(client, "list_models", None)
            if callable(list_models) and healthy:
                try:
                    models = list_models()
                except Exception as exc:
                    lines.append(f"  modèles : erreur ({exc})")
                else:
                    available = cfg.llm_model in models
                    if cfg.llm_model.endswith("/auto"):
                        available = True
                    lines.append(f"  modèles : {len(models)}")
                    lines.append(
                        f"  modèle  : {'disponible' if available else 'absent de la liste'}"
                    )
            return CommandResult(
                status="ok" if healthy else "error",
                message="\n".join(lines),
                data={"healthy": healthy},
            )
        if action == "list":
            list_models = getattr(self.session.client, "list_models", None)
            if not callable(list_models):
                return CommandResult(
                    status="error",
                    message="Ce backend ne fournit pas de liste de modèles.",
                )
            try:
                models = list_models()
            except LlamaError as exc:
                return CommandResult(status="error", message=str(exc))
            if not models:
                return CommandResult(status="error", message="Aucun modèle retourné.")
            lines = [f"  {index + 1:3d}. {name}" for index, name in enumerate(models[:80])]
            if len(models) > 80:
                lines.append(f"  … {len(models) - 80} autres")
            return CommandResult(message="\n".join(lines), data=models)
        if action == "provider":
            if value not in PROVIDERS:
                return CommandResult(
                    status="error",
                    message="Fournisseur attendu: " + ", ".join(PROVIDERS),
                )
            apply_model_settings(cfg, provider=value)
            return CommandResult(
                message=(
                    f"Fournisseur enregistré: {value}.\n"
                    "Redémarre Jarvis pour recréer la session LLM."
                )
            )
        if action in {"model", "base-url", "timeout", "context"}:
            if not value:
                return CommandResult(
                    status="error",
                    message=f"Valeur attendue pour /model {action}.",
                )
            if action == "model":
                apply_model_settings(cfg, model=value)
            elif action == "base-url":
                apply_model_settings(cfg, base_url=value)
            elif action == "timeout":
                apply_model_settings(cfg, timeout=int(value))
            else:
                apply_model_settings(cfg, context_window=int(value))
            return CommandResult(
                message=(
                    f"/model {action} enregistré.\n"
                    "Redémarre Jarvis pour appliquer la nouvelle configuration."
                )
            )
        if action in {"key", "api-key"}:
            return CommandResult(
                status="error",
                message=(
                    "La clé API ne se saisit pas dans une commande "
                    "(historique). Utilise `/model` sans argument dans le CLI "
                    "ou le panneau de réglages Android."
                ),
            )
        return CommandResult(
            status="error",
            message=(
                "Usage: /model [status|test|list|provider|model|"
                "base-url|timeout|context]"
            ),
        )

    def _warmup(self, arg: str) -> CommandResult:
        try:
            info = self.session.agent.warmup()
        except Exception as exc:
            return CommandResult(status="error", message=f"Warmup impossible: {exc}")
        message = (
            f"Cache préchauffé: {info.get('tokens')} tokens en "
            f"{info.get('duration_s')}s."
        )
        if info.get("saved"):
            message += f"\nCache sauvegardé: {self.session.agent.slot_save_file()}"
        elif info.get("save_error"):
            message += f"\nCache non sauvegardé: {info['save_error']}"
        return CommandResult(message=message, data=info)

    def _audit(self, arg: str) -> CommandResult:
        try:
            count = int(arg) if arg else 20
        except ValueError:
            count = 20
        entries = self.session.safety.tail_audit(count)
        if not entries:
            return CommandResult(message="Journal vide.")
        text = "\n".join(json.dumps(entry, ensure_ascii=False) for entry in entries)
        return CommandResult(message=text, data=entries)

    def _system(self, arg: str) -> CommandResult:
        return CommandResult(message=self.session.agent.system_prompt)

    def _config(self, arg: str) -> CommandResult:
        cfg = self.session.cfg
        keys = (
            "llm_provider",
            "llm_base_url",
            "llm_model",
            "llm_timeout",
            "llm_context_window",
            "server_url",
            "context_window",
            "max_prompt_tokens",
            "max_output_tokens",
            "id_slot",
            "slot_dir",
            "slot_save_file",
            "auto_restore",
            "file_roots",
            "file_cwd",
            "personal_cache_enabled",
            "personal_cache_file",
            "personal_cache_ttl_seconds",
            "personal_data_sync_minutes",
            "personal_cache_retention_days",
            "news_enabled",
            "news_limit",
            "news_timelimit",
            "news_ttl_hours",
            "news_max_age_hours",
            "news_max_per_source",
            "news_timeout",
            "news_user_agent",
            "weather_enabled",
            "weather_timeout",
            "weather_ttl_seconds",
            "weather_forecast_days",
            "knowledge_enabled",
            "facts_file",
            "knowledge_timeout",
            "search_enabled",
            "search_max_results",
            "search_timeout",
            "search_region",
            "search_safesearch",
            "search_ttl_seconds",
            "memory_enabled",
            "memory_file",
            "memory_capture_answers",
            "memory_capture_composite",
            "memory_intent_llm",
            "audit_log",
            "local_response_planner",
            "response_verification",
        )
        lines = [f"  config: {cfg.config_path or 'valeurs par défaut'}"]
        for key in keys:
            value = getattr(cfg, key)
            if key == "file_cwd" and not value:
                value = f"(cwd du processus: {Path.cwd()})"
            lines.append(f"  {key}: {value}")
        lines.append(
            "  llm_api_key: "
            + ("configurée" if cfg.llm_api_key else "absente")
        )
        return CommandResult(message="\n".join(lines))

    def _platform(self, arg: str) -> CommandResult:
        env = self.session.env
        info = {
            "platform": env.platform,
            "summary": env.summary(),
            "home": env.home,
            "app_data_dir": env.app_data_dir,
            "native_library_dir": env.native_library_dir,
            "has_gui": env.has_gui,
        }
        return CommandResult(
            message="\n".join(f"  {key}: {value}" for key, value in info.items()),
            data=info,
        )


    def _memory(self, arg: str) -> CommandResult:
        raw = (arg or "status").strip()
        action, _, rest = raw.partition(" ")
        if action.lower() in {"composite", "composites"}:
            return self._memory_composite(rest)
        return self._memory_composite(raw)

    def _memory_composite(self, arg: str) -> CommandResult:
        agent = self.session.agent
        raw = (arg or "status").strip()
        action, _, rest = raw.partition(" ")
        action = action.lower()
        rest = rest.strip()
        status_getter = getattr(agent, "composite_status", None)
        status = (
            status_getter()
            if callable(status_getter)
            else {"enabled": False}
        )
        if action in {"status", "etat", "état"}:
            lines = [
                "Mémoire composite: "
                + ("active" if status.get("enabled") else "inactive"),
                f"Fichier: {status.get('path') or 'aucun'}",
                "Constructions: "
                f"actives={status.get('active', 0)} "
                f"(base={status.get('base_constructions', 0)}, "
                f"locales={status.get('local_constructions', 0)}, "
                f"candidates={status.get('candidate_constructions', 0)}, "
                f"désactivées={status.get('deprecated_constructions', 0)})",
                f"Prédicats: {status.get('predicates', 0)} "
                f"(base={status.get('predicates_base', 0)}, "
                f"locaux={status.get('predicates_local', 0)}, "
                f"candidats={status.get('predicates_candidates', 0)})",
                f"Captures en attente: {status.get('captures_pending', 0)}",
                f"Règles: {status.get('rules', 0)} "
                f"(validées={status.get('validated', 0)}, "
                f"exécutables={status.get('executable', 0)}, "
                f"candidates={status.get('candidates', 0)}, "
                f"rejetées={status.get('rejected', 0)})",
                "Moteur de décision: composite"
                + (
                    ""
                    if status.get("executable", 0)
                    else " (aucune règle exécutable; les tours vont au LLM)"
                ),
                "Usage: /memory status | list [n] | review [n] | "
                "show <id> | generalize <id> [texte] | intent <id> [intent topic] | "
                "example <id> positive|negative <texte> | "
                "validate <id> | reject <id> | revoke <id> | "
                "predicates [base|active|candidate] | match <texte> | "
                "clear confirm",
            ]
            return CommandResult(message="\n".join(lines), data=status)

        if action in {"list", "liste"}:
            limit = 50
            if rest:
                try:
                    limit = max(1, min(200, int(rest)))
                except ValueError:
                    return CommandResult(
                        status="error",
                        message="Usage: /memory list [n].",
                    )
            entries = getattr(agent, "composite_entries", None)
            rules = (
                entries(status="validated", limit=limit)
                if callable(entries)
                else []
            )
            if not rules:
                return CommandResult(
                    message="Aucune règle composite validée."
                )
            return CommandResult(
                message=self._composite_rules_text(rules, "validated"),
                data=rules,
            )

        if action in {"review", "revue", "candidates", "candidats"}:
            limit = 20
            if rest:
                try:
                    limit = max(1, min(100, int(rest)))
                except ValueError:
                    return CommandResult(
                        status="error",
                        message="Usage: /memory review [n].",
                    )
            captures_getter = getattr(agent, "composite_captures", None)
            captures = (
                captures_getter(status="pending", limit=limit)
                if callable(captures_getter)
                else []
            )
            failed = (
                captures_getter(status="failed", limit=limit)
                if callable(captures_getter)
                else []
            )
            pending = list(captures) + [
                item
                for item in failed
                if getattr(item, "id", 0)
                not in {getattr(capture, "id", 0) for capture in captures}
            ]
            preparer = getattr(agent, "composite_prepare_capture", None)
            lines: list[str] = []
            if pending:
                lines.append(
                    f"{len(pending)} capture(s) de tour LLM à préparer:"
                )
                for capture in pending[:limit]:
                    proposal = (
                        preparer(capture.id)
                        if callable(preparer)
                        else None
                    )
                    if proposal is not None and proposal.ok:
                        rule = proposal.rule
                        lines.append(
                            f"- capture #{capture.id} → candidat "
                            f"#{getattr(rule, 'id', '?')} prêt "
                            "à valider"
                        )
                    else:
                        reason = (
                            proposal.reason
                            if proposal is not None
                            else "préparation indisponible"
                        )
                        lines.append(
                            f"- capture #{capture.id} → refusée: {reason}"
                        )
            entries = getattr(agent, "composite_entries", None)
            rules = (
                entries(status="candidate", limit=limit)
                if callable(entries)
                else []
            )
            if rules:
                lines.append(self._composite_rules_text(rules, "candidate"))
            if not lines:
                return CommandResult(
                    message="Aucun candidat composite en attente."
                )
            return CommandResult(message="\n".join(lines), data=rules)

        if action in {"show", "voir", "detail", "détail"}:
            rule_id = self._rule_id(
                rest, "/memory show <id>."
            )
            if rule_id is None:
                return CommandResult(
                    status="error",
                    message="Usage: /memory show <id>.",
                )
            getter = getattr(agent, "composite_get", None)
            rule = getter(rule_id) if callable(getter) else None
            if rule is not None:
                return CommandResult(
                    message=self._composite_rule_detail(rule),
                    data=rule,
                )
            capture_getter = getattr(
                agent, "composite_get_capture", None
            )
            capture = (
                capture_getter(rule_id)
                if callable(capture_getter)
                else None
            )
            if capture is not None:
                return CommandResult(
                    message=self._composite_capture_detail(capture),
                    data=capture,
                )
            return CommandResult(
                status="error",
                message=(
                    f"Règle ou capture composite {rule_id} introuvable."
                ),
            )

        if action in {"generalize", "généralise", "generaliser", "généraliser"}:
            parts = rest.split(maxsplit=1)
            rule_id = self._rule_id(
                parts[0] if parts else "", "/memory generalize <id> [texte]."
            )
            target = parts[1].strip() if len(parts) > 1 else ""
            if rule_id is None:
                return CommandResult(
                    status="error",
                    message="Usage: /memory generalize <id> [texte].",
                )
            generalizer = getattr(agent, "composite_generalize", None)
            proposal = (
                generalizer(rule_id, target=target or None)
                if callable(generalizer)
                else None
            )
            if proposal is None:
                return CommandResult(
                    status="error",
                    message="Généralisation composite indisponible.",
                )
            if not proposal.ok:
                message = (
                    f"Généralisation refusée pour {rule_id}: "
                    f"{proposal.reason or 'tests déterministes en échec'}"
                )
                if not target:
                    message += (
                        "\nPour associer une phrase précise à cette réponse, "
                        "utilise /memory generalize <id> <phrase>."
                    )
                return CommandResult(
                    status="error",
                    message=message,
                    data=proposal,
                )
            rule = proposal.rule
            count = len(getattr(rule, "constructions", ()) or ())
            label = f"pour {target!r} " if target else ""
            return CommandResult(
                message=(
                    f"Candidat composite {getattr(rule, 'id', rule_id)} "
                    f"préparé {label}({count} construction(s)).\n"
                    "Il reste candidat : utilise /memory show <id> puis "
                    "/memory validate <id>."
                ),
                data=proposal,
            )

        if action in {"intent", "intention"}:
            parts = rest.split(maxsplit=2)
            rule_id = self._rule_id(
                parts[0] if parts else "",
                "/memory intent <id> [intent topic].",
            )
            if rule_id is None:
                return CommandResult(
                    status="error",
                    message="Usage: /memory intent <id> [intent topic].",
                )
            if len(parts) >= 3:
                intent = parts[1].strip().lower()
                topic = parts[2].strip()
                if intent not in ALLOWED_INTENTS or not topic:
                    return CommandResult(
                        status="error",
                        message=(
                            "Intention attendue: "
                            + ", ".join(sorted(ALLOWED_INTENTS))
                            + " et un thème non vide."
                        ),
                    )
                setter = getattr(agent, "composite_set_semantics", None)
                rule = (
                    setter(rule_id, intent, topic)
                    if callable(setter)
                    else None
                )
                if rule is None:
                    return CommandResult(
                        status="error",
                        message=f"Règle composite {rule_id} introuvable.",
                    )
                return CommandResult(
                    message=(
                        f"Règle composite {rule.id} : intention "
                        f"{rule.semantic_intent}:{rule.semantic_topic} "
                        "enregistrée."
                    ),
                    data=rule,
                )
            extractor = getattr(
                agent, "composite_extract_semantics", None
            )
            rule, error = (
                extractor(rule_id)
                if callable(extractor)
                else (None, "extraction indisponible")
            )
            if rule is None:
                return CommandResult(
                    status="error",
                    message=error or f"Règle composite {rule_id} introuvable.",
                )
            if error:
                return CommandResult(
                    status="error",
                    message=(
                        f"Intention non extraite pour {rule_id}: {error}"
                    ),
                    data=rule,
                )
            return CommandResult(
                message=(
                    f"Règle composite {rule.id} : intention "
                    f"{rule.semantic_intent}:{rule.semantic_topic} "
                    f"(confiance {rule.semantic_confidence:.2f}, "
                    f"source {rule.semantic_source}, "
                    f"exemples {len(rule.semantic_positives)}/"
                    f"{len(rule.semantic_negatives)})."
                ),
                data=rule,
            )

        if action in {"example", "exemple", "examples", "exemples"}:
            parts = rest.split(maxsplit=2)
            rule_id = self._rule_id(
                parts[0] if parts else "",
                "/memory example <id> positive|negative <texte>.",
            )
            if rule_id is None or len(parts) < 3:
                return CommandResult(
                    status="error",
                    message=(
                        "Usage: /memory example <id> positive|negative "
                        "<texte>."
                    ),
                )
            polarity = parts[1].strip().lower()
            example_text = parts[2].strip()
            if polarity not in {"positive", "negative", "positif", "négatif", "negatif"}:
                return CommandResult(
                    status="error",
                    message="Polarité attendue: positive ou negative.",
                )
            negative = polarity in {"negative", "négatif", "negatif"}
            adder = getattr(
                agent, "composite_add_semantic_example", None
            )
            rule = (
                adder(rule_id, example_text, negative=negative)
                if callable(adder)
                else None
            )
            if rule is None:
                return CommandResult(
                    status="error",
                    message=(
                        "Exemple refusé : règle introuvable ou intention "
                        "non encore extraite. Lance /memory intent <id>."
                    ),
                )
            return CommandResult(
                message=(
                    f"Exemple {'négatif' if negative else 'positif'} ajouté "
                    f"à la règle {rule.id} "
                    f"(positifs={len(rule.semantic_positives)}, "
                    f"négatifs={len(rule.semantic_negatives)})."
                ),
                data=rule,
            )

        if action in {"validate", "valide", "valider"}:
            rule_id = self._rule_id(
                rest, "/memory validate <id>."
            )
            if rule_id is None:
                return CommandResult(
                    status="error",
                    message="Usage: /memory validate <id>.",
                )
            getter = getattr(agent, "composite_get", None)
            rule = getter(rule_id) if callable(getter) else None
            if rule is None:
                preparer = getattr(
                    agent, "composite_prepare_capture", None
                )
                proposal = (
                    preparer(rule_id) if callable(preparer) else None
                )
                if proposal is not None and not proposal.ok:
                    return CommandResult(
                        status="error",
                        message=(
                            f"Capture composite {rule_id} non préparée: "
                            + (
                                proposal.reason
                                or "tests déterministes en échec"
                            )
                        ),
                        data=proposal,
                    )
                if proposal is not None and proposal.rule is not None:
                    rule = proposal.rule
            validator = getattr(agent, "composite_validate", None)
            if callable(validator):
                rule = validator(
                    rule.id if rule is not None else rule_id
                )
            else:
                rule = None
            if rule is None:
                return CommandResult(
                    status="error",
                    message=(
                        f"Candidat composite {rule_id} introuvable, "
                        "incomplet ou déjà traité."
                    ),
                )
            executable = bool(rule.steps or rule.answer)
            note = (
                "Cette règle peut désormais décider un tour."
                if executable
                else "Règle de lexique non exécutable: elle ne décidera "
                "aucun tour; le LLM reste utilisé."
            )
            return CommandResult(
                message=(
                    f"Règle composite {rule.id} validée : {rule.text}.\n"
                    f"{note}"
                ),
                data=rule,
            )

        if action in {"reject", "rejette", "rejeter"}:
            rule_id = self._rule_id(
                rest, "/memory reject <id>."
            )
            if rule_id is None:
                return CommandResult(
                    status="error",
                    message="Usage: /memory reject <id>.",
                )
            rejecter = getattr(agent, "composite_reject", None)
            rule = rejecter(rule_id) if callable(rejecter) else None
            if rule is not None:
                return CommandResult(
                    message=f"Candidat composite {rule.id} rejeté.",
                    data=rule,
                )
            capture_rejecter = getattr(
                agent, "composite_reject_capture", None
            )
            capture = (
                capture_rejecter(rule_id)
                if callable(capture_rejecter)
                else None
            )
            if capture is not None:
                return CommandResult(
                    message=f"Capture composite {capture.id} rejetée.",
                    data=capture,
                )
            return CommandResult(
                status="error",
                message=(
                    f"Candidat ou capture composite {rule_id} "
                    "introuvable ou déjà traité."
                ),
            )

        if action in {"revoke", "revoque", "révoque", "revoquer", "révoquer"}:
            rule_id = self._rule_id(
                rest, "/memory revoke <id>."
            )
            if rule_id is None:
                return CommandResult(
                    status="error",
                    message="Usage: /memory revoke <id>.",
                )
            revoker = getattr(agent, "composite_revoke", None)
            rule = revoker(rule_id) if callable(revoker) else None
            if rule is None:
                return CommandResult(
                    status="error",
                    message=(
                        f"Règle composite validée {rule_id} introuvable "
                        "ou déjà révoquée."
                    ),
                )
            return CommandResult(
                message=(
                    f"Règle composite {rule.id} révoquée. "
                    "Sans autre règle composite exécutable, les tours "
                    "iront au LLM."
                ),
                data=rule,
            )

        if action in {"predicates", "prédicats", "predicats"}:
            predicate_status = rest.strip().lower() or None
            if predicate_status in {"tous", "all", ""}:
                predicate_status = None
            if predicate_status in {
                "base",
                "active",
                "actif",
                "locaux",
                "local",
                "candidate",
                "candidat",
                "candidats",
            }:
                predicate_status = {
                    "actif": "active",
                    "locaux": "active",
                    "local": "active",
                    "candidat": "candidate",
                    "candidats": "candidate",
                }.get(predicate_status, predicate_status)
            elif predicate_status is not None:
                return CommandResult(
                    status="error",
                    message=(
                        "Usage: /memory predicates "
                        "[base|active|candidate]."
                    ),
                )
            getter = getattr(agent, "composite_predicates", None)
            entries = (
                getter(status=predicate_status, limit=200)
                if callable(getter)
                else []
            )
            return CommandResult(
                message=self._composite_predicates_text(entries),
                data=entries,
            )

        if action in {"match", "cherche", "recherche"}:
            if not rest:
                return CommandResult(
                    status="error",
                    message="Usage: /memory match <texte>.",
                )
            matcher = getattr(agent, "composite_match", None)
            match = matcher(rest) if callable(matcher) else None
            if match is None:
                return CommandResult(
                    message="Aucun match composite unique.",
                    data=None,
                )
            return CommandResult(
                message=(
                    f"Match composite #{match.rule.id} · "
                    f"{match.rule.text}\n"
                    "Bindings: "
                    + (
                        ", ".join(
                            f"${key}={value}"
                            for key, value in match.bindings.items()
                        )
                        or "(aucun)"
                    )
                ),
                data=match,
            )

        if action in {"clear", "vide", "vider"}:
            if rest.strip().lower() not in {"confirm", "confirme", "oui"}:
                return CommandResult(
                    status="error",
                    message=(
                        "Cette commande efface toute la mémoire. "
                        "Utilise /memory clear confirm."
                    ),
                )
            removed = agent.composite_clear()
            return CommandResult(
                message=f"Mémoire composite effacée : {removed} règle(s).",
                data={"removed": removed},
            )

        return CommandResult(
            status="error",
            message=(
                "Usage: /memory status | list [n] | review [n] | "
                "show <id> | generalize <id> [texte] | intent <id> [intent topic] | "
                "example <id> positive|negative <texte> | "
                "validate <id> | reject <id> | revoke <id> | "
                "predicates [base|active|candidate] | match <texte> | "
                "clear confirm."
            ),
        )

    @staticmethod
    def _composite_capture_detail(capture: Any) -> str:
        lines = [
            f"Capture composite #{capture.id} · statut: {capture.status}",
            f"Requête: {capture.request}",
        ]
        if capture.steps:
            lines.append(f"Trajectoire capturée: {len(capture.steps)} étape(s)")
            for index, step in enumerate(capture.steps, start=1):
                args = ", ".join(
                    f"{name}={value}"
                    for name, value in step.args.items()
                )
                lines.append(
                    f"- {index}. {step.tool}"
                    + (f" · {args}" if args else "")
                )
        else:
            lines.append("Trajectoire capturée: aucune")
        if capture.answer:
            lines.append(f"Réponse directe: {capture.answer}")
        if capture.rule_id:
            lines.append(f"Candidat préparé: #{capture.rule_id}")
        if capture.error:
            lines.append(f"Dernière erreur: {capture.error}")
        return "\n".join(lines)

    @staticmethod
    def _composite_predicates_text(entries: list[dict[str, Any]]) -> str:
        if not entries:
            return "Aucun prédicat."
        lines = [f"{len(entries)} prédicat(s) :"]
        for entry in entries:
            roles = entry.get("roles") or {}
            role_bits = ", ".join(
                f"{name}:{spec.get('type', 'text')}"
                for name, spec in roles.items()
                if isinstance(spec, dict)
            )
            lines.append(
                f"- {entry.get('name')} · {entry.get('status')} · "
                f"{entry.get('kind')}"
                + (f" · rôles: {role_bits}" if role_bits else "")
            )
        return "\n".join(lines)

    @staticmethod
    def _composite_rules_text(rules: list[Any], status: str) -> str:
        label = (
            "candidat(s) composite(s)"
            if status == "candidate"
            else "règle(s) composite(s) validée(s)"
        )
        lines = [f"{len(rules)} {label} :"]
        for rule in rules:
            segments = " → ".join(
                segment.predicate for segment in rule.frame.segments
            )
            trajectory = (
                f" · {len(rule.steps)} étape(s)"
                if getattr(rule, "steps", ())
                else (
                    " · réponse directe"
                    if getattr(rule, "answer", "")
                    else " · sans trajectoire"
                )
            )
            lines.append(
                f"- #{rule.id} · {rule.text}\n"
                f"  {segments or '(sans segment)'}{trajectory}"
            )
        return "\n".join(lines)

    @staticmethod
    def _composite_rule_detail(rule: Any) -> str:
        lines = [
            f"Règle composite #{rule.id} · statut: {rule.status}",
            f"Requête: {rule.text}",
            f"Clé: {rule.rule_key}",
            f"Hits: {rule.hit_count} · dernier: "
            f"{rule.last_hit_at or 'jamais'}",
        ]
        if rule.source:
            lines.append(f"Source: {rule.source}")
        if getattr(rule, "semantic_intent", "") and getattr(
            rule, "semantic_topic", ""
        ):
            lines.append(
                f"Intention validée: {rule.semantic_intent}:"
                f"{rule.semantic_topic} "
                f"(confiance {rule.semantic_confidence:.2f}, "
                f"source {rule.semantic_source or '?'})"
            )
            positives = tuple(
                getattr(rule, "semantic_positives", ()) or ()
            )
            negatives = tuple(
                getattr(rule, "semantic_negatives", ()) or ()
            )
            if positives:
                shown = "; ".join(positives[:3])
                suffix = " …" if len(positives) > 3 else ""
                lines.append(
                    f"Exemples positifs ({len(positives)}): {shown}{suffix}"
                )
            if negatives:
                shown = "; ".join(negatives[:3])
                suffix = " …" if len(negatives) > 3 else ""
                lines.append(
                    f"Exemples négatifs ({len(negatives)}): {shown}{suffix}"
                )
        lines.append("Segments:")
        for index, segment in enumerate(rule.frame.segments):
            args = ", ".join(
                f"{name}={value}"
                for name, value in segment.args.items()
            )
            lines.append(
                f"- {index}. {segment.kind}/{segment.predicate}"
                + (f" · {args}" if args else "")
            )
        if rule.frame.relations:
            lines.append("Relations:")
            for relation in rule.frame.relations:
                lines.append(
                    "- "
                    + ", ".join(
                        f"{key}={value}"
                        for key, value in relation.items()
                    )
                )
        if rule.slot_map:
            lines.append(
                "Slots: "
                + ", ".join(
                    f"{path}=${slot}"
                    for path, slot in rule.slot_map.items()
                )
            )
        if rule.constructions:
            lines.append(
                "Constructions: " + ", ".join(rule.constructions)
            )
        if rule.steps:
            lines.append(f"Trajectoire: {len(rule.steps)} étape(s)")
            for index, step in enumerate(rule.steps, start=1):
                args = ", ".join(
                    f"{name}={value}"
                    for name, value in step.args.items()
                )
                lines.append(
                    f"- {index}. {step.tool}"
                    + (f" · {args}" if args else "")
                    + (
                        f" · statut={step.result_status}"
                        if step.result_status
                        else ""
                    )
                )
        else:
            lines.append("Trajectoire: aucune")
            if not rule.answer:
                lines.append(
                    "Attention: règle non exécutable sans étapes."
                )
        if rule.answer:
            lines.append(f"Réponse directe: {rule.answer}")
        return "\n".join(lines)

    @staticmethod
    def _rule_id(raw: str, usage: str) -> int | None:
        try:
            value = int(str(raw or "").strip())
        except ValueError:
            return None
        return value if value > 0 else None

    @staticmethod
    def _parse_id(raw: str) -> int | None:
        return CommandService._rule_id(raw, "")

    def _news(self, arg: str) -> CommandResult:
        tool = self.session.registry.get("news")
        if tool is None:
            return CommandResult(
                status="error",
                message="Actualités indisponibles sur cette plateforme.",
            )
        result = tool.execute({"subject": (arg or "").strip()})
        if result.get("error"):
            return CommandResult(
                status="error",
                message=str(result["error"]),
                data=result,
            )
        return CommandResult(
            message=str(result.get("answer") or "Aucune actualité récente."),
            data=result,
        )

    def _facts(self, arg: str) -> CommandResult:
        from .facts import FactStore

        cfg = self.session.cfg
        store = FactStore(
            getattr(cfg, "facts_file", "~/.jarvis/facts.sqlite3"),
            enabled=bool(getattr(cfg, "knowledge_enabled", True)),
        )
        raw = (arg or "status").strip()
        action, _, rest = raw.partition(" ")
        action = action.lower()
        rest = rest.strip()
        try:
            if action in {"status", "etat", "état"}:
                status = store.status()
                lines = [
                    "Faits: " + ("actifs" if status.get("enabled") else "inactifs"),
                    f"Fichier: {status.get('path') or 'aucun'}",
                    f"Total: {status.get('facts', 0)} "
                    f"(vérifiés={status.get('verified', 0)}, "
                    f"sourcés={status.get('sourced', 0)}, "
                    f"non vérifiés={status.get('unverified', 0)}, "
                    f"contestés={status.get('disputed', 0)}, "
                    f"périmés={status.get('stale', 0)})",
                    "Usage: /facts status | list [n] | show <id> | "
                    "verify <id> | delete <id> | clear confirm",
                ]
                return CommandResult(message="\n".join(lines), data=status)

            if action in {"list", "liste"}:
                limit = 50
                if rest:
                    try:
                        limit = max(1, min(200, int(rest)))
                    except ValueError:
                        return CommandResult(
                            status="error",
                            message="Usage: /facts list [n].",
                        )
                facts = store.list(limit=limit)
                if not facts:
                    return CommandResult(message="Aucun fait enregistré.")
                lines = [f"{len(facts)} fait(s):"]
                for fact in facts:
                    fresh = "frais" if fact.get("fresh") else "périmé"
                    lines.append(
                        f"  #{fact.get('id')} {fact.get('predicate')}"
                        f"({fact.get('subject')}) = {fact.get('value')}"
                        f" [{fact.get('status')}, {fresh}]"
                    )
                return CommandResult(message="\n".join(lines), data=facts)

            if action in {"show", "affiche"}:
                fact_id = self._parse_id(rest)
                if fact_id is None:
                    return CommandResult(
                        status="error",
                        message="Usage: /facts show <id>.",
                    )
                fact = store.get_by_id(fact_id)
                if fact is None:
                    return CommandResult(
                        status="error",
                        message=f"Fait #{fact_id} introuvable.",
                    )
                lines = [
                    f"Fait #{fact.get('id')}",
                    f"Prédicat: {fact.get('predicate')}",
                    f"Sujet: {fact.get('subject')}",
                    f"Valeur: {fact.get('value')}",
                    f"Réponse: {fact.get('answer')}",
                    f"Statut: {fact.get('status')} "
                    f"({'frais' if fact.get('fresh') else 'périmé'})",
                    f"Source: {fact.get('source') or 'inconnue'}",
                    f"URL: {fact.get('source_url') or 'aucune'}",
                    f"Confiance: {fact.get('confidence')}",
                    f"Expire: {fact.get('expires_at') or 'jamais'}",
                    f"Vérifié: {fact.get('verified_at') or 'jamais'}",
                ]
                return CommandResult(message="\n".join(lines), data=fact)

            if action in {"verify", "valide", "valider"}:
                fact_id = self._parse_id(rest)
                if fact_id is None:
                    return CommandResult(
                        status="error",
                        message="Usage: /facts verify <id>.",
                    )
                fact = store.verify(fact_id)
                if fact is None:
                    return CommandResult(
                        status="error",
                        message=f"Fait #{fact_id} introuvable.",
                    )
                return CommandResult(
                    message=f"Fait #{fact_id} vérifié.",
                    data=fact,
                )

            if action in {"delete", "supprime", "supprimer"}:
                fact_id = self._parse_id(rest)
                if fact_id is None:
                    return CommandResult(
                        status="error",
                        message="Usage: /facts delete <id>.",
                    )
                if not store.delete(fact_id):
                    return CommandResult(
                        status="error",
                        message=f"Fait #{fact_id} introuvable.",
                    )
                return CommandResult(message=f"Fait #{fact_id} supprimé.")

            if action in {"clear", "efface", "vider"}:
                if rest.lower() not in {"confirm", "confirme"}:
                    return CommandResult(
                        status="error",
                        message="Usage: /facts clear confirm.",
                    )
                count = store.clear()
                return CommandResult(
                    message=f"{count} fait(s) supprimé(s).",
                    data={"deleted": count},
                )

            return CommandResult(
                status="error",
                message=(
                    "Usage: /facts [status|list [n]|show <id>|verify <id>|"
                    "delete <id>|clear confirm]."
                ),
            )
        finally:
            store.close()

    def _sync(self, arg: str) -> CommandResult:
        sync = self.session.personal_sync
        if sync is None:
            return CommandResult(
                status="error",
                message=(
                    "Cache personnel indisponible sur cette plateforme "
                    "(Android uniquement)."
                ),
            )
        action = (arg or "status").strip().lower()
        if action in {"status", "etat", "état"}:
            status = sync.status()
            lines = [
                f"Cache: {'actif' if status.get('enabled') else 'inactif'}",
                f"Fichier: {status.get('path')}",
            ]
            sources = status.get("sources") or {}
            if sources:
                for source, state in sources.items():
                    lines.append(
                        f"  {source}: {state.get('last_sync_ms')} "
                        f"({state.get('last_cursor') or 'instantané'})"
                    )
            else:
                lines.append("Aucune synchronisation enregistrée.")
            last = status.get("last_result") or {}
            if last:
                suffix = ""
                synced_at = last.get("synced_at_ms")
                if synced_at:
                    try:
                        suffix = " à " + datetime.fromtimestamp(
                            int(synced_at) / 1000
                        ).strftime("%H:%M:%S")
                    except (TypeError, ValueError, OSError):
                        suffix = ""
                lines.append(
                    f"Dernier passage: "
                    f"{'ok' if last.get('ok') else 'partiel'}{suffix}"
                )
                for source, state in (last.get("sources") or {}).items():
                    if state.get("ok"):
                        lines.append(
                            f"  {source}: {state.get('rows', 0)} lignes"
                        )
                    else:
                        lines.append(
                            f"  {source}: erreur — {state.get('error')}"
                        )
            lines.append("Usage: /sync status | /sync run")
            return CommandResult(message="\n".join(lines), data=status)
        if action not in {"run", "sync", "force"}:
            return CommandResult(
                status="error",
                message="Usage: /sync [status|run].",
            )
        result = sync.sync_all()
        lines = [
            "Synchronisation terminée." if result.get("ok") else
            "Synchronisation partielle."
        ]
        for source, state in (result.get("sources") or {}).items():
            if source == "retention":
                continue
            if state.get("ok"):
                lines.append(f"  {source}: {state.get('rows', 0)} lignes")
            else:
                lines.append(f"  {source}: erreur — {state.get('error')}")
        retention = (result.get("sources") or {}).get("retention") or {}
        if retention.get("sms_removed"):
            lines.append(f"  SMS purgés: {retention['sms_removed']}")
        return CommandResult(
            status="ok" if result.get("ok") else "error",
            message="\n".join(lines),
            data=result,
        )

    def _saf(self, arg: str) -> CommandResult:
        saf = self.session.saf
        if saf is None:
            return CommandResult(
                status="error",
                message="Interface SAF indisponible sur cette plateforme.",
            )
        action = (arg or "status").strip().lower()
        if action in {"status", "etat", "état"}:
            status = saf.status()
            lines = [
                f"SAF: {'disponible' if status.get('available') else 'indisponible'}",
                f"Dossier autorisé: {status.get('tree_uri') or 'aucun'}",
                f"État: {'configuré' if status.get('configured') else 'non configuré'}",
            ]
            if status.get("error"):
                lines.append(f"Erreur: {status['error']}")
            lines.append("Usage: /saf status | /saf grant | /saf revoke")
            return CommandResult(message="\n".join(lines), data=status)
        if action in {"grant", "autoriser", "choisir"}:
            try:
                result = saf.request_tree()
            except Exception as exc:
                return CommandResult(
                    status="error",
                    message=f"Sélection SAF impossible: {exc}",
                )
            return CommandResult(
                message=str(result.get("message") or "Sélecteur SAF ouvert."),
                data=result,
            )
        if action in {"revoke", "retirer", "annuler"}:
            try:
                status = saf.revoke()
            except Exception as exc:
                return CommandResult(
                    status="error",
                    message=f"Révocation SAF impossible: {exc}",
                )
            return CommandResult(
                message="Autorisation SAF retirée.",
                data=status,
            )
        return CommandResult(
            status="error",
            message="Usage: /saf [status|grant|revoke].",
        )

    def _clear(self, arg: str) -> CommandResult:
        return CommandResult(status="clear", message="")

    def _quit(self, arg: str) -> CommandResult:
        return CommandResult(status="quit", message="À bientôt.")


def _format_counts(counts: dict[str, Any]) -> str:
    return ", ".join(f"{key}={value}" for key, value in sorted(counts.items()))
