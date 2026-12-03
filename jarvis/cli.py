from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from pathlib import Path
from typing import Any

from . import __version__, ui
from .agent import Agent, ContextError
from .api_llm import OpenAICompatClient
from .config import (
    Config,
    config_write_path,
    load_config,
    save_config,
)
from .env import EnvInfo

from .llm import LlamaError
from .llm_settings import (
    DEFAULT_API_MODEL,
    DEFAULT_OPENROUTER_BASE,
    apply_model_settings,
    status_lines,
)
from .session import JarvisSession
from .tools import ToolRegistry, build_registry

LLMClient = OpenAICompatClient

def setup_readline(history_file: str) -> None:
    try:
        import readline  # type: ignore
    except Exception:
        return

    path = Path(history_file).expanduser()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        readline.set_history_length(300)
        readline.parse_and_bind("set enable-bracketed-paste on")
        if path.exists():
            readline.read_history_file(str(path))
    except Exception:
        pass


def save_readline(history_file: str) -> None:
    try:
        import readline  # type: ignore

        path = Path(history_file).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        readline.write_history_file(str(path))
    except Exception:
        pass


def _model_label(model: str) -> str:
    return Path(str(model or "modèle")).stem


def _read_value(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        value = input(f"{prompt}{suffix} : ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return default
    return value or default


def run_model_wizard(cfg: Config) -> bool:
    """Assistant interactif /model. Ne saisit jamais la clé en argument."""
    print(ui.bold("Configuration du LLM"))
    for line in status_lines(cfg):
        print(ui.dim(line))
    print()
    print("  1. OpenRouter")
    print("  2. API compatible OpenAI")
    current = cfg.llm_provider
    default_choice = "1" if current == "openrouter" else "2"
    choice = _read_value("Fournisseur", default_choice).lower()
    providers = {
        "1": "openrouter",
        "2": "openai_compatible",
        "openrouter": "openrouter",
        "openai_compatible": "openai_compatible",
    }
    provider = providers.get(choice)
    if provider is None:
        ui.error("Fournisseur invalide.")
        return False

    default_base = (
        cfg.llm_base_url
        if cfg.llm_base_url
        else DEFAULT_OPENROUTER_BASE
    )
    base_url = _read_value("URL de base", default_base)
    if not base_url:
        ui.error("URL de base obligatoire pour une API.")
        return False
    default_model = cfg.llm_model or DEFAULT_API_MODEL
    model = _read_value("Modèle", default_model)
    if not model:
        ui.error("Modèle obligatoire.")
        return False
    try:
        key = getpass.getpass(
            "Clé API (Entrée pour conserver l'actuelle) : "
        ).strip()
    except (EOFError, KeyboardInterrupt):
        key = ""
        print()
    timeout = _read_value("Timeout (secondes)", str(cfg.llm_timeout))
    context = _read_value(
        "Fenêtre de contexte (tokens)", str(cfg.llm_context_window)
    )
    try:
        timeout_value = int(timeout)
        context_value = int(context)
    except ValueError:
        ui.error("Timeout et contexte doivent être des entiers.")
        return False
    updates: dict[str, Any] = {
        "provider": provider,
        "base_url": base_url,
        "model": model,
        "timeout": timeout_value,
        "context_window": context_value,
    }
    if key:
        updates["api_key"] = key

    try:
        _, written = apply_model_settings(cfg, **updates)
    except Exception as exc:
        ui.error(f"Configuration refusée: {exc}")
        return False
    print(ui.ok(f"Configuration enregistrée: {written}"))
    print(
        ui.dim(
            "La session actuelle garde le client déjà chargé. "
            "Quitte puis relance Jarvis pour appliquer."
        )
    )
    return True


def print_banner(
    cfg: Config,
    env: EnvInfo,
    registry: ToolRegistry,
    client: LLMClient,
    healthy: bool,
) -> None:
    describe = getattr(client, "describe", None)
    info = describe() if callable(describe) else {}
    active_url = info.get("active_url", cfg.llm_base_url)
    model_hint = getattr(client, "model_hint", cfg.llm_model)
    print()
    print(
        ui.bold(ui.green("Jarvis"))
        + ui.dim(
            f" · {env.device_model} · {_model_label(model_hint)} · "
            f"{cfg.llm_context_window} ctx"
        )
    )
    status = ui.green("ok") if healthy else ui.red("hors ligne")
    print(ui.dim(f"LLM actif : {active_url} (API {cfg.llm_provider}) ") + status)
    print(
        ui.dim(
            f"Modèle    : {cfg.llm_model} · clé "
            f"{'configurée' if cfg.llm_api_key else 'absente'}"
        )
    )
    api = "installé" if env.termux_api_app else "absent"
    print(ui.dim(f"Termux:API: {api}"))
    print(ui.dim(f"Outils    : {', '.join(registry.names())}"))
    if not healthy:
        print(
            ui.yellow(
                "API indisponible. Vérifie /model, la clé et l'URL. "
                "Aucun repli local n'est utilisé."
            )
        )
    print(ui.dim("Tape /help pour les commandes, /quit pour sortir."))
    print()


def _print_tool_call(call: dict[str, Any]) -> None:
    name = call.get("function", {}).get("name", "?")
    args = call.get("function", {}).get("arguments", {})
    pretty = json.dumps(args, ensure_ascii=False)
    print(ui.cyan(f"→ {name} ") + ui.dim(ui.clean_display(pretty, 500)))


def _print_tool_result(name: str, result: dict[str, Any]) -> None:
    pretty = json.dumps(result, ensure_ascii=False)
    print(ui.blue(f"← {name} ") + ui.dim(ui.clean_display(pretty, 700)))


def _print_metrics(agent: Agent) -> None:
    timings = (agent.last_meta or {}).get("timings", {})
    prompt_new = timings.get("prompt_n", 0)
    cache_n = timings.get("cache_n", 0)
    total_prompt = (prompt_new + cache_n) if timings else agent.last_prompt_tokens
    prompt_tps = timings.get("prompt_per_second")
    predicted_n = timings.get("predicted_n", 0)
    tps = timings.get("predicted_per_second")

    parts = [
        "LLM API",
        f"prompt {total_prompt} tok",
    ]
    if cache_n:
        parts.append(f"cache {cache_n}")
    if prompt_new:
        label = f"new {prompt_new}"
        if prompt_tps:
            label += f" @ {prompt_tps:.1f} t/s"
        parts.append(label)
    if predicted_n:
        label = f"gen {predicted_n} tok"
        if tps:
            label += f" @ {tps:.1f} t/s"
        parts.append(label)
    print(ui.dim("[" + " · ".join(parts) + "]"))

    if total_prompt and not cache_n and total_prompt > 160:
        print(
            ui.dim(
                "  (premier appel à froid : traitement du prompt par l'API ; "
                "les suivants utilisent le cache)"
            )
        )


def run_repl(session: JarvisSession) -> int:
    """Boucle TUI : la logique métier passe par Session et CommandService."""
    cfg = session.cfg
    env = session.env
    client = session.client
    registry = session.registry
    agent = session.agent

    setup_readline(cfg.history_file)
    healthy = client.health()
    print_banner(cfg, env, registry, client, healthy)

    if healthy and cfg.auto_restore:
        restored = agent.restore_cache()
        if restored and restored.get("restored"):
            print(ui.dim(f"Cache de prompt restauré ({agent.slot_save_file()})."))
        elif restored and restored.get("skipped"):
            print(ui.dim(f"Cache ignoré: {restored['skipped']}."))
        elif restored and restored.get("error"):
            print(ui.dim(f"Cache non restauré: {restored['error']}"))

    def clear_screen() -> None:
        if sys.stdout.isatty():
            sys.stdout.write("\x1b[2J\x1b[H")
            sys.stdout.flush()

    try:
        while True:
            try:
                line = input(ui.bold(ui.green("vous")) + " › ")
            except EOFError:
                print()
                break
            except KeyboardInterrupt:
                print()
                continue

            line = line.strip()
            if not line:
                continue

            if line.startswith("/"):
                # Alias historiques du TUI.
                if line.lower() in {"/exit", "/q"}:
                    line = "/quit"
                if line.strip().lower() in {"/model", "/model wizard"}:
                    run_model_wizard(cfg)
                    continue
                try:
                    result = session.command(line)
                except Exception as exc:
                    ui.error(str(exc))
                    continue
                if result.status == "quit":
                    break
                if result.status == "clear":
                    clear_screen()
                    continue
                for event in result.events:
                    if event.get("type") == "progress" and event.get("message"):
                        print(ui.dim(str(event["message"])))
                if result.message:
                    if result.status == "error":
                        ui.error(result.message)
                    else:
                        print(result.message)
                continue

            spinner = ui.Spinner("Jarvis réfléchit")

            def on_event(kind: str, payload: dict[str, Any]) -> None:
                nonlocal spinner
                if kind == "llm_start":
                    spinner.label = f"Jarvis réfléchit ({payload.get('tokens', 0)} tok)"
                    spinner.start()
                elif kind == "llm_end":
                    spinner.stop()
                elif kind == "resolution":
                    if payload.get("kind") == "memory":
                        spinner.stop()
                        print(
                            ui.dim(
                                "mémoire composite · "
                                f"{payload.get('key', payload.get('route', '?'))}"
                            )
                        )
                elif kind == "memory_hit":
                    spinner.stop()
                    score = payload.get("score")
                    suffix = f" (score={score})" if score is not None else ""
                    print(ui.dim("mémoire · " + str(payload.get("key") or "règle") + suffix))
                elif kind == "assistant_text":
                    spinner.stop()
                    text = (payload.get("text") or "").strip()
                    if text:
                        print(ui.dim("jarvis ⋯ " + ui.clean_display(text, 700)))
                elif kind == "tool_call":
                    spinner.stop()
                    _print_tool_call(payload)
                elif kind == "tool_result":
                    spinner.stop()
                    _print_tool_result(payload.get("name", "?"), payload.get("result", {}))

            try:
                answer = session.ask(line, on_event)
                spinner.stop()
                print(ui.bold(ui.green("jarvis")) + " › " + ui.clean_display(answer, 8000))
                _print_metrics(agent)
            except KeyboardInterrupt:
                spinner.stop()
                print()
                ui.warn("Requête annulée.")
            except ContextError as exc:
                spinner.stop()
                ui.error(f"Contexte: {exc}")
            except LlamaError as exc:
                spinner.stop()
                ui.error(f"LLM: {exc}")
                print(
                    ui.dim(
                        "Vérifie la configuration avec /model. "
                        "Aucun repli local n'est utilisé."
                    )
                )
            except Exception as exc:
                spinner.stop()
                ui.error(f"{type(exc).__name__}: {exc}")
    finally:
        save_readline(cfg.history_file)
        session.close()

    print(ui.dim("À bientôt."))
    return 0

def selftest(
    cfg: Config,
    env: EnvInfo,
    registry: ToolRegistry,
    client: LLMClient,
    agent: Agent,
) -> int:
    print(ui.bold("Jarvis — selftest"))
    print(f"  version       : {__version__}")
    print(f"  python        : {sys.version.split()[0]}")
    print(f"  config        : {cfg.config_path or 'valeurs par défaut'}")
    print(f"  appareil      : {env.summary()}")
    print(f"  fournisseur   : {cfg.llm_provider}")
    print(f"  modèle        : {cfg.llm_model}")
    print("  clé API       : " + ("configurée" if cfg.llm_api_key else "absente"))
    desc = getattr(client, "describe", None)
    if callable(desc):
        print(f"  LLM actif     : {desc().get('active_url')}")
    else:
        print(f"  LLM actif     : {cfg.llm_base_url}")
    print(
        f"  contexte      : {cfg.llm_context_window} "
        f"(prompt max {cfg.max_prompt_tokens}, sortie max {cfg.max_output_tokens})"
    )
    print(f"  outils        : {', '.join(registry.names())}")
    print(
        f"  outils actifs : "
        f"{', '.join(agent.active_tools) if agent.active_tools else 'aucun'}"
    )
    print(f"  Termux:API    : {'installé' if env.termux_api_app else 'absent'}")
    print("  cache slot 0  : non applicable au backend API")

    healthy = client.health()
    print(f"  health        : {'ok' if healthy else 'KO'}")
    if not healthy:
        print(
            ui.red(
                "\nAPI injoignable. Vérifie /model, la clé et l'URL. "
                "Aucun repli local n'est utilisé."
            )
        )
        return 1

    try:
        props = client.props()
        print(f"  modèle        : {props.get('model_alias')}")
    except LlamaError as exc:
        print(ui.yellow(f"  props         : {exc}"))

    try:
        prompt = client.apply_template(
            [
                {"role": "system", "content": agent.system_prompt},
                {"role": "user", "content": "Bonjour"},
            ],
            registry.schemas_for(agent.active_tools),
            enable_thinking=False,
        )
        tokens = client.tokenize(prompt)
        budget = agent._prompt_budget()
        print(f"  prompt test   : {tokens} tokens (budget {budget})")
        if tokens > budget:
            print(
                ui.red(
                    "  Le prompt système + les outils actifs dépassent le budget."
                )
            )
            return 1
        print(
            ui.dim(
                "  premier tour  : envoi direct à l'API, "
                "sans cache de slot local"
            )
        )
    except LlamaError as exc:
        print(ui.red(f"  template      : {exc}"))
        return 1

    print(ui.green("\nSelftest OK."))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="jarvis",
        description="Agent Jarvis pour Termux / Android, backend API compatible OpenAI.",
    )
    parser.add_argument("--config", help="Chemin du fichier config.json")
    parser.add_argument("--selftest", action="store_true", help="Diagnostic sans requête LLM")
    parser.add_argument("--warmup", action="store_true", help="Préchauffe le cache du prompt")
    parser.add_argument("--no-color", action="store_true", help="Désactive les couleurs")
    parser.add_argument("--version", action="version", version=f"jarvis {__version__}")
    args = parser.parse_args(argv)

    if args.no_color:
        os.environ["NO_COLOR"] = "1"

    try:
        cfg = load_config(args.config)
    except Exception as exc:
        ui.error(f"Configuration: {exc}")
        return 2

    try:
        env = EnvInfo.detect()
        registry = build_registry(cfg, env)
        client: LLMClient = OpenAICompatClient(cfg)
        label = f"API {cfg.llm_provider} · {cfg.llm_model}"
        if cfg.llm_api_key:
            ui.ok(label)
        else:
            ui.warn(label + " · clé absente (/model)")
        session = JarvisSession.create_with_client(
            cfg,
            env,
            client,
            registry=registry,
        )
        agent = session.agent
    except Exception as exc:
        ui.error(f"Initialisation: {exc}")
        return 2

    if args.selftest:
        try:
            return selftest(cfg, env, registry, client, agent)
        finally:
            session.close()

    if args.warmup or cfg.warmup:
        print(ui.dim("Warmup du prompt système (peut prendre 1-3 min)..."))
        spinner = ui.Spinner("warmup")
        spinner.start()
        try:
            info = agent.warmup()
            spinner.stop()
            if info.get("skipped"):
                ui.warn(f"Warmup ignoré: {info['skipped']}")
            else:
                ui.ok(
                    f"Cache préchauffé: {info.get('tokens')} tokens en "
                    f"{info.get('duration_s')}s"
                )
            if info.get("saved"):
                ui.ok(f"Cache sauvegardé: {agent.slot_save_file()}")
            elif info.get("save_error"):
                ui.warn(f"Cache non sauvegardé: {info['save_error']}")
            if info.get("meta_error"):
                ui.warn(f"Métadonnées non écrites: {info['meta_error']}")
        except Exception as exc:
            spinner.stop()
            ui.warn(f"Warmup ignoré: {exc}")

    return run_repl(session)
