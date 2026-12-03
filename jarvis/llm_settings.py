from __future__ import annotations

from pathlib import Path
from typing import Any

from .config import Config, config_write_path, save_config

PROVIDERS = ("openrouter", "openai_compatible")
PROVIDER_LABELS = {
    "openrouter": "OpenRouter",
    "openai_compatible": "API compatible OpenAI",
}
DEFAULT_OPENROUTER_BASE = "https://openrouter.ai/api/v1"
DEFAULT_API_MODEL = "openrouter/auto"


def provider_label(provider: str) -> str:
    return PROVIDER_LABELS.get(
        str(provider or "").strip().lower(),
        str(provider or "?"),
    )


def masked_key(value: str) -> str:
    value = str(value or "").strip()
    if not value:
        return "(absente)"
    if len(value) <= 8:
        return "***"
    return value[:4] + "…" + value[-4:]


def model_status(cfg: Config) -> dict[str, Any]:
    return {
        "provider": cfg.llm_provider,
        "provider_label": provider_label(cfg.llm_provider),
        "model": cfg.llm_model,
        "base_url": cfg.llm_base_url,
        "key": masked_key(cfg.llm_api_key),
        "key_configured": bool(cfg.llm_api_key),
        "context_window": cfg.llm_context_window,
        "timeout": cfg.llm_timeout,
        "config_path": cfg.config_path,
        "write_path": str(config_write_path(cfg)),
    }


def status_lines(cfg: Config) -> list[str]:
    status = model_status(cfg)
    return [
        f"  fournisseur : {status['provider_label']} ({status['provider']})",
        f"  modèle      : {status['model']}",
        f"  URL         : {status['base_url']}",
        f"  clé API     : {status['key']}",
        f"  contexte    : {status['context_window']} tokens",
        f"  timeout     : {status['timeout']}s",
        f"  config      : {status['config_path'] or '(valeurs par défaut)'}",
        f"  écriture    : {status['write_path']}",
    ]


def apply_model_settings(
    cfg: Config,
    *,
    provider: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
    timeout: int | None = None,
    context_window: int | None = None,
    save: bool = True,
    path: str | Path | None = None,
) -> tuple[Config, Path | None]:
    """Valide puis persiste une modification de configuration LLM.

    ``api_key=None`` conserve la clé existante ; une chaîne vide l'efface.
    Le profil embarqué de l'APK n'est jamais écrasé : ``config_write_path``
    choisit le fichier utilisateur privé.
    """
    data = cfg.to_dict()
    if provider is not None:
        data["llm_provider"] = provider
    if base_url is not None:
        data["llm_base_url"] = base_url
    if model is not None:
        data["llm_model"] = model
    if api_key is not None:
        data["llm_api_key"] = api_key
    if timeout is not None:
        data["llm_timeout"] = timeout
    if context_window is not None:
        data["llm_context_window"] = context_window
    data.pop("config_path", None)
    validated = Config(**data)
    validated.config_path = cfg.config_path
    written = save_config(validated, path) if save else None
    for field_name in (
        "llm_provider",
        "llm_base_url",
        "llm_model",
        "llm_api_key",
        "llm_timeout",
        "llm_context_window",
    ):
        setattr(cfg, field_name, getattr(validated, field_name))
    return cfg, written
