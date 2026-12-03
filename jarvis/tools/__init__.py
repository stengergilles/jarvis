from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from ..config import Config
from ..knowledge import KnowledgeTool
from .files import FileTool
from .news import NewsTool
from .phone import PhoneTool
from .search import SearchTool
from .weather import WeatherTool


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    risk: Callable[[dict[str, Any]], tuple[str, str]]
    execute: Callable[[dict[str, Any]], dict[str, Any]]
    # Variantes facultatives pour les petits modèles locaux. Un outil qui ne
    # les définit pas conserve son schéma complet.
    compact_description: str = ""
    compact_parameters: dict[str, Any] | None = None
    read_description: str = ""
    read_parameters: dict[str, Any] | None = None

    def schema(
        self,
        *,
        compact: bool = False,
        read_only: bool = False,
    ) -> dict[str, Any]:
        description = self.description
        parameters = self.parameters
        if read_only and self.read_parameters is not None:
            description = self.read_description or self.compact_description or description
            parameters = self.read_parameters
        elif compact and self.compact_parameters is not None:
            description = self.compact_description or description
            parameters = self.compact_parameters
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": description,
                "parameters": parameters,
            },
        }


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"outil déjà enregistré: {tool.name}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._tools.keys())

    def schemas(
        self,
        *,
        compact: bool = False,
        read_only: bool = False,
    ) -> list[dict[str, Any]]:
        return [
            tool.schema(compact=compact, read_only=read_only)
            for tool in self._tools.values()
        ]

    def schemas_for(
        self,
        names: list[str] | tuple[str, ...],
        *,
        compact: bool = False,
        read_only: bool = False,
    ) -> list[dict[str, Any]]:
        """Schémas des seuls outils demandés, dans l'ordre fourni."""
        return [
            self._tools[name].schema(compact=compact, read_only=read_only)
            for name in names
            if name in self._tools
        ]

    def subset(self, names: list[str] | tuple[str, ...]) -> "ToolRegistry":
        """Nouveau registre ne contenant que les outils nommés."""
        selected = ToolRegistry()
        for name in names:
            tool = self._tools.get(name)
            if tool is not None:
                selected.register(tool)
        return selected

    def __iter__(self):
        return iter(self._tools.values())

    def __len__(self) -> int:
        return len(self._tools)


def _wrap_files(
    cfg: Config,
    saf: Any | None = None,
    cwd: str | None = None,
) -> Tool:
    impl = FileTool(cfg, saf=saf, cwd=cwd)
    return Tool(
        name=impl.name,
        description=impl.description,
        parameters=impl.parameters,
        risk=impl.risk,
        execute=impl.execute,
    )


def _wrap_personal_data(impl: Any) -> Tool:
    return Tool(
        name=impl.name,
        description=impl.description,
        parameters=impl.parameters,
        risk=impl.risk,
        execute=impl.execute,
    )


def _wrap_weather(cfg: Config, impl: Any | None = None) -> Tool:
    tool = impl or WeatherTool(cfg)
    return Tool(
        name=tool.name,
        description=tool.description,
        parameters=tool.parameters,
        risk=tool.risk,
        execute=tool.execute,
        compact_description=tool.description,
        compact_parameters=tool.parameters,
        read_description=tool.description,
        read_parameters=getattr(tool, "read_parameters", tool.parameters),
    )


def _wrap_knowledge(cfg: Config, impl: Any | None = None) -> Tool:
    tool = impl or KnowledgeTool(cfg)
    return Tool(
        name=tool.name,
        description=tool.description,
        parameters=tool.parameters,
        risk=tool.risk,
        execute=tool.execute,
        compact_description=tool.description,
        compact_parameters=tool.parameters,
        read_description=tool.description,
        read_parameters=getattr(tool, "read_parameters", tool.parameters),
    )


def _wrap_search(cfg: Config, impl: Any | None = None) -> Tool:
    tool = impl or SearchTool(cfg)
    return Tool(
        name=tool.name,
        description=tool.description,
        parameters=tool.parameters,
        risk=tool.risk,
        execute=tool.execute,
        compact_description=tool.description,
        compact_parameters=tool.parameters,
        read_description=tool.description,
        read_parameters=getattr(tool, "read_parameters", tool.parameters),
    )


def _wrap_news(cfg: Config) -> Tool:
    impl = NewsTool(cfg)
    return Tool(
        name=impl.name,
        description=impl.description,
        parameters=impl.parameters,
        risk=impl.risk,
        execute=impl.execute,
        compact_description=impl.description,
        compact_parameters=impl.parameters,
        read_description=impl.description,
        read_parameters=impl.read_parameters,
    )


def _wrap_phone(cfg: Config, env: Any) -> Tool | None:
    impl = PhoneTool(cfg, env)
    if not impl.actions:
        return None
    schema = impl.schema()
    if not schema:
        return None
    compact = impl.compact_schema() or schema
    read = impl.read_schema() or compact
    return Tool(
        name=impl.name,
        description=schema["function"]["description"],
        parameters=schema["function"]["parameters"],
        risk=impl.risk,
        execute=impl.execute,
        compact_description=compact["function"]["description"],
        compact_parameters=compact["function"]["parameters"],
        read_description=read["function"]["description"],
        read_parameters=read["function"]["parameters"],
    )


def build_registry(
    cfg: Config,
    env: Any,
    *,
    phone_tool: Tool | None = None,
    personal_data_tools: list[Tool] | None = None,
    news_tool: Tool | None = None,
    knowledge_tool: Tool | None = None,
    search_tool: Tool | None = None,
    weather_tool: Tool | None = None,
    saf: Any | None = None,
) -> ToolRegistry:
    """Construit les outils communs.

    `phone_tool` permet à l'application Android autonome d'injecter son pont
    natif sans passer par Termux. Le TUI conserve le comportement historique
    quand cet argument est absent.
    """
    registry = ToolRegistry()
    file_cwd = str(getattr(cfg, "file_cwd", "") or "").strip()
    if not file_cwd and getattr(env, "platform", "") == "android_app":
        file_cwd = str(getattr(env, "app_data_dir", "") or "").strip()
    registry.register(_wrap_files(cfg, saf=saf, cwd=file_cwd or None))
    phone = phone_tool if phone_tool is not None else _wrap_phone(cfg, env)
    if phone is not None:
        registry.register(phone)
    if getattr(cfg, "weather_enabled", True):
        registry.register(weather_tool or _wrap_weather(cfg))
    if getattr(cfg, "news_enabled", False):
        registry.register(news_tool or _wrap_news(cfg))
    if getattr(cfg, "knowledge_enabled", True):
        registry.register(knowledge_tool or _wrap_knowledge(cfg))
    if getattr(cfg, "search_enabled", True):
        registry.register(search_tool or _wrap_search(cfg))
    for impl in personal_data_tools or []:
        registry.register(_wrap_personal_data(impl))
    return registry
