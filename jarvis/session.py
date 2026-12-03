from __future__ import annotations

import copy
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from . import ui
from .agent import Agent, EventCallback
from .api_llm import OpenAICompatClient
from .commands import CommandResult, CommandService
from .composite_memory import CompositeMemory
from .config import Config
from .dispatcher import TurnDispatcher
from .env import EnvInfo
from .personal_cache import PersonalCache, PersonalDataSync
from .safety import ApprovalProvider, Safety
from .tools import Tool, ToolRegistry, build_registry

StatusCallback = Callable[[str], None]


def _build_composite(
    cfg: Config,
    env: EnvInfo,
    app_dir: Path | None = None,
) -> CompositeMemory | None:
    """Construit l'unique moteur mémoire, sans bloquer le démarrage."""
    if not getattr(cfg, "memory_enabled", False):
        return None
    path = Path(str(cfg.memory_file)).expanduser()
    if app_dir is not None and getattr(env, "platform", "") == "android_app":
        # La base mémoire reste dans le stockage privé de l'APK.
        path = Path(app_dir) / path.name
    try:
        composite = CompositeMemory(path, enabled=True)
    except Exception as exc:
        ui.warn(f"Mémoire composite indisponible: {exc}")
        cfg.memory_enabled = False
        return None
    cfg.memory_file = str(path)
    return composite


@dataclass
class JarvisSession:
    """Façade commune au TUI, au GUI et aux tests.

    Elle possède le client LLM, le registre d'outils, la sécurité et l'agent.
    Le GUI ne manipule jamais directement ces objets pour exécuter une
    conversation ou une commande.
    """

    cfg: Config
    env: EnvInfo
    client: OpenAICompatClient
    registry: ToolRegistry
    safety: Safety
    agent: Agent
    composite: CompositeMemory | None = None
    personal_sync: PersonalDataSync | None = None
    saf: Any | None = None
    _commands: CommandService | None = None

    @property
    def commands(self) -> CommandService:
        if self._commands is None:
            self._commands = CommandService(self)
        return self._commands

    def ask(
        self,
        text: str,
        on_event: EventCallback | None = None,
    ) -> str:
        return self.agent.run_turn(text, on_event=on_event)

    def command(self, line: str) -> CommandResult:
        return self.commands.execute(line)

    def sync_personal_data(
        self,
        *,
        background: bool = True,
        on_done: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """Synchronise le cache local Android, si disponible.

        La synchronisation est une lecture des ContentProviders : elle ne
        modifie jamais les contacts, l'agenda ou les SMS.
        """
        sync = self.personal_sync
        if sync is None:
            return {
                "started": False,
                "status": {
                    "enabled": False,
                    "error": "cache personnel non disponible sur cette plateforme",
                },
            }
        status = sync.status()
        if not status.get("enabled"):
            return {"started": False, "status": status}

        def work() -> None:
            result = sync.sync_all()
            if on_done is not None:
                on_done(result)

        if background:
            threading.Thread(target=work, daemon=True).start()
            return {"started": True, "status": status}
        result = sync.sync_all()
        if on_done is not None:
            on_done(result)
        return {"started": True, "result": result}

    def info(self) -> dict[str, Any]:
        describe = getattr(self.client, "describe", None)
        backend = describe() if callable(describe) else {}
        return {
            "backend": backend,
            "environment": self.env.summary(),
            "model": getattr(self.client, "model_hint", self.cfg.model),
            "commands": [spec.name for spec in self.commands.specs()],
        }

    def close(self) -> None:
        composite = self.composite or getattr(self.agent, "composite", None)
        if composite is not None:
            try:
                composite.close()
            except Exception:
                pass
        close = getattr(self.client, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass

    @classmethod
    def create(
        cls,
        cfg: Config,
        env: EnvInfo,
        *,
        data_dir: str | Path | None = None,
        approval_provider: ApprovalProvider | None = None,
        phone_tool: Tool | None = None,
        personal_data_tools: list[Tool] | None = None,
        on_status: StatusCallback | None = None,
    ) -> "JarvisSession":
        """Prépare une session avec un backend API compatible OpenAI."""
        app_dir = Path(
            data_dir
            or env.app_data_dir
            or Path(
                getattr(cfg, "history_file", "~/.jarvis/history")
            ).expanduser().parent
        )
        app_dir.mkdir(parents=True, exist_ok=True)

        session_cfg = copy.copy(cfg)
        session_cfg.config_path = cfg.config_path
        session_cfg.audit_log = str(app_dir / "audit.log")
        session_cfg.history_file = str(app_dir / "history")
        session_cfg.slot_dir = str(app_dir / "slots")
        if env.platform == "android_app":
            session_cfg.file_roots = [str(app_dir)]
            session_cfg.file_cwd = str(app_dir)
            session_cfg.facts_file = str(
                app_dir / Path(session_cfg.facts_file).name
            )

        client = OpenAICompatClient(session_cfg)

        try:
            personal_sync: PersonalDataSync | None = None
            saf: Any | None = None
            if env.platform == "android_app":
                session_cfg.personal_cache_file = str(
                    app_dir / Path(session_cfg.personal_cache_file).name
                )
                try:
                    cache = PersonalCache(
                        session_cfg.personal_cache_file,
                        enabled=bool(session_cfg.personal_cache_enabled),
                    )
                    cache.initialize()
                    from .tools.personal_data import AndroidContentBackend

                    personal_sync = PersonalDataSync(
                        session_cfg,
                        cache,
                        AndroidContentBackend(),
                    )
                except Exception as exc:
                    ui.warn(f"Cache personnel indisponible: {exc}")
                try:
                    from .tools.saf import SafStorage

                    saf = SafStorage(session_cfg, app_dir)
                except Exception as exc:
                    ui.warn(f"SAF indisponible: {exc}")
            registry = build_registry(
                session_cfg,
                env,
                phone_tool=phone_tool,
                personal_data_tools=personal_data_tools,
                saf=saf,
            )
            safety = Safety(
                session_cfg, approval_provider=approval_provider
            )
            composite = _build_composite(session_cfg, env, app_dir)
            dispatcher = TurnDispatcher(
                session_cfg, composite=composite
            )
            agent = Agent(
                session_cfg,
                client,
                registry,
                safety,
                env,
                composite=composite,
                dispatcher=dispatcher,
            )
            return cls(
                cfg=session_cfg,
                env=env,
                client=client,
                registry=registry,
                safety=safety,
                agent=agent,
                composite=composite,
                personal_sync=personal_sync,
                saf=saf,
            )
        except Exception:
            raise

    @classmethod
    def create_with_client(
        cls,
        cfg: Config,
        env: EnvInfo,
        client: OpenAICompatClient,
        *,
        registry: ToolRegistry | None = None,
        safety: Safety | None = None,
        phone_tool: Tool | None = None,
        approval_provider: ApprovalProvider | None = None,
        saf: Any | None = None,
        personal_sync: PersonalDataSync | None = None,
    ) -> "JarvisSession":
        """Construit une session sur un client existant (TUI, GUI, tests)."""
        registry = registry or build_registry(
            cfg, env, phone_tool=phone_tool, saf=saf
        )
        safety = safety or Safety(cfg, approval_provider=approval_provider)
        composite = _build_composite(cfg, env)
        dispatcher = TurnDispatcher(cfg, composite=composite)
        agent = Agent(
            cfg,
            client,
            registry,
            safety,
            env,
            composite=composite,
            dispatcher=dispatcher,
        )
        return cls(
            cfg=cfg,
            env=env,
            client=client,
            registry=registry,
            safety=safety,
            agent=agent,
            composite=composite,
            personal_sync=personal_sync,
            saf=saf,
        )
