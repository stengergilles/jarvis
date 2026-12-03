from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, field, asdict, fields
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_FILE = PROJECT_ROOT / "config.json"
DEFAULT_USER_CONFIG_FILE = Path.home() / ".jarvis" / "config.json"
DEFAULT_TARGET_CONFIG_FILE = PROJECT_ROOT / "jarvis" / "data" / "config.target.json"


def _expand_path(value: str) -> str:
    return os.path.expanduser(os.path.expandvars(str(value)))


@dataclass
class Config:
    """Configuration de l'agent.

    Le backend des tours non mémoire est une API compatible OpenAI
    (OpenRouter, OpenCode Console, etc.). Aucun modèle local n'est chargé.
    """

    server_url: str = "http://127.0.0.1:18080"
    model: str = "Ternary-Bonsai-2-4B-PQ2_0.gguf"
    context_window: int = 4096
    max_output_tokens: int = 512
    # Plafond global, appliqué après le budget calculé pour le backend actif.
    max_prompt_tokens: int = 3000
    temperature: float = 0.0
    top_p: float = 0.95
    top_k: int = 64
    repeat_penalty: float = 1.05
    request_timeout: int = 300
    max_tool_rounds: int = 4
    # Backend des tours non mémoire : API Chat Completions compatible OpenAI.
    # La clé n'est jamais dans l'APK : elle est lue depuis le fichier de
    # configuration privé (0600).
    llm_provider: str = "openrouter"
    llm_base_url: str = "https://openrouter.ai/api/v1"
    llm_model: str = "openrouter/auto"
    llm_api_key: str = ""
    llm_timeout: int = 300
    llm_context_window: int = 128000
    llm_user_agent: str = "Jarvis/0.2.75"
    # En-têtes facultatifs recommandés par OpenRouter.
    llm_http_referer: str = ""
    llm_app_title: str = "Jarvis"
    file_roots: list[str] = field(default_factory=lambda: ["~", "/sdcard"])
    # Répertoire de base des chemins relatifs de l'outil fichiers. Vide =
    # répertoire courant du processus (dossier privé de l'app sur Android).
    file_cwd: str = ""
    # Numéro toujours autorisé pour un SMS ou un appel, en plus des contacts
    # connus du répertoire Android. La normalisation accepte les formes +33…,
    # 0… et les séparateurs usuels.
    trusted_phone_number: str = "+33622562247"
    audit_log: str = "~/.jarvis/audit.log"
    history_file: str = "~/.jarvis/history"
    max_tool_output: int = 800
    system_prompt_extra: str = ""
    warmup: bool = False
    id_slot: int = 0
    slot_dir: str = "~/.jarvis/slots"
    slot_save_file: str = "jarvis-slot0.bin"
    slot_meta_file: str = "jarvis-slot0.json"
    auto_restore: bool = True
    # Météo réelle Open-Meteo, sans clé. Le lieu doit être explicite : aucun
    # repli silencieux sur Paris. Cache court pour éviter les appels répétés.
    weather_enabled: bool = True
    weather_timeout: float = 8.0
    weather_ttl_seconds: int = 600
    weather_forecast_days: int = 5
    # Qualification déterministe de la réponse finale contre les preuves
    # d'outils du tour. Activée par défaut ; le flag permet un rollback.
    response_verification: bool = True
    # Index SQLite local des contacts, événements et SMS Android. Le provider
    # reste la source de vérité ; le cache sert aux lectures rapides/hors ligne.
    # Le fichier est placé dans le stockage privé de l'application sur Android.
    personal_cache_enabled: bool = True
    personal_cache_file: str = "jarvis-personal.sqlite3"
    personal_cache_ttl_seconds: int = 900
    personal_data_sync_minutes: int = 15
    # 0 conserve tout l'historique SMS.
    personal_cache_retention_days: int = 0
    # Actualités : interrogation DDGS news + flux RSS de secours.
    news_enabled: bool = True
    news_limit: int = 5
    news_timelimit: str = "w"
    # Cache interne de l'outil news. 0 désactive le cache.
    news_ttl_hours: int = 24
    news_max_age_hours: int = 72
    news_max_per_source: int = 2
    news_timeout: float = 8.0
    news_user_agent: str = "Jarvis/0.2.75 (actualités; usage personnel)"
    news_rss_feeds: tuple[str, ...] = (
        "https://www.francetvinfo.fr/titres.rss",
        "https://www.lemonde.fr/rss/une.xml",
    )
    # Mémoire composite validée. Elle est consultée avant le LLM. Les tours
    # observés ne créent que des captures en attente ; rien n'est actif sans
    # `/memory review` puis `/memory validate`.
    memory_enabled: bool = True
    memory_file: str = "~/.jarvis/memory.sqlite3"
    # Capture des réponses purement conversationnelles. Activée par défaut
    # dans la cible : une réponse LLM n'est jamais active sans validation
    # humaine.
    memory_capture_answers: bool = True
    # Capture automatique des tours LLM comme captures composites en attente.
    # Aucun LLM n'est rappelé pendant le tour : la proposition de
    # constructions/prédicats est faite à la revue ou à la validation.
    memory_capture_composite: bool = False
    # Utilise le backend API à la validation (ou via /memory intent) pour
    # proposer intention, thème et exemples de surface. Le matching runtime
    # utilise ensuite spaCy localement, sans appel LLM.
    memory_intent_llm: bool = True
    # Rendu déterministe des résultats d'outils simples (météo, batterie,
    # Wi-Fi, position) pour éviter un appel LLM final inutile. Les outils
    # restent responsables des données ; le planner possède les tournures.
    local_response_planner: bool = True
    # Faits atomiques vérifiés/sourcés et résolution structurée.
    knowledge_enabled: bool = True
    facts_file: str = "~/.jarvis/facts.sqlite3"
    knowledge_timeout: float = 8.0
    # Recherche web de secours, en lecture seule. Résultats non persistants.
    search_enabled: bool = True
    search_max_results: int = 5
    search_timeout: float = 8.0
    search_region: str = "fr-fr"
    search_safesearch: str = "moderate"
    search_ttl_seconds: int = 3600
    config_path: str = ""

    def __post_init__(self) -> None:
        self.server_url = str(self.server_url).rstrip("/")
        self.file_roots = [_expand_path(str(p)) for p in self.file_roots]
        self.file_cwd = _expand_path(str(self.file_cwd)).strip()
        self.trusted_phone_number = str(self.trusted_phone_number).strip()
        self.audit_log = _expand_path(self.audit_log)
        self.history_file = _expand_path(self.history_file)
        self.slot_dir = _expand_path(self.slot_dir)
        if self.context_window < 512:
            raise ValueError("context_window doit être >= 512")
        if self.max_output_tokens < 32:
            raise ValueError("max_output_tokens doit être >= 32")
        if self.max_output_tokens >= self.context_window:
            raise ValueError("max_output_tokens doit être < context_window")
        if self.max_prompt_tokens < 256:
            raise ValueError("max_prompt_tokens doit être >= 256")
        if Path(self.slot_save_file).name != self.slot_save_file:
            raise ValueError("slot_save_file doit être un simple nom de fichier")
        if Path(self.slot_meta_file).name != self.slot_meta_file:
            raise ValueError("slot_meta_file doit être un simple nom de fichier")
        if self.max_tool_rounds < 1:
            raise ValueError("max_tool_rounds doit être >= 1")
        if self.max_tool_output < 200:
            raise ValueError("max_tool_output doit être >= 200")
        self.llm_provider = str(self.llm_provider).strip().lower()
        if self.llm_provider not in {"openrouter", "openai_compatible"}:
            raise ValueError(
                "llm_provider doit valoir openrouter ou openai_compatible"
            )
        self.llm_base_url = str(self.llm_base_url).strip().rstrip("/")
        self.llm_model = str(self.llm_model).strip()
        self.llm_api_key = str(self.llm_api_key).strip()
        self.llm_user_agent = str(self.llm_user_agent).strip()
        self.llm_http_referer = str(self.llm_http_referer).strip()
        self.llm_app_title = str(self.llm_app_title).strip() or "Jarvis"
        self.llm_timeout = int(self.llm_timeout)
        if self.llm_timeout < 1:
            raise ValueError("llm_timeout doit être > 0")
        self.llm_context_window = int(self.llm_context_window)
        if self.llm_context_window < 512:
            raise ValueError("llm_context_window doit être >= 512")
        if self.max_output_tokens >= self.llm_context_window:
            raise ValueError(
                "max_output_tokens doit être < llm_context_window"
            )
        if not re.match(r"^https?://", self.llm_base_url, re.IGNORECASE):
            raise ValueError("llm_base_url doit commencer par http:// ou https://")
        if not self.llm_model:
            raise ValueError("llm_model ne peut pas être vide")
        if not self.llm_user_agent:
            raise ValueError("llm_user_agent ne peut pas être vide")
        if not isinstance(self.weather_enabled, bool):
            raise ValueError("weather_enabled doit être un booléen")
        self.weather_timeout = float(self.weather_timeout)
        if self.weather_timeout <= 0:
            raise ValueError("weather_timeout doit être > 0")
        self.weather_ttl_seconds = int(self.weather_ttl_seconds)
        if self.weather_ttl_seconds < 0:
            raise ValueError("weather_ttl_seconds doit être >= 0")
        self.weather_forecast_days = int(self.weather_forecast_days)
        if not 1 <= self.weather_forecast_days <= 7:
            raise ValueError("weather_forecast_days doit être entre 1 et 7")
        if not isinstance(self.response_verification, bool):
            raise ValueError("response_verification doit être un booléen")
        if not isinstance(self.personal_cache_enabled, bool):
            raise ValueError("personal_cache_enabled doit être un booléen")
        self.personal_cache_file = _expand_path(
            str(self.personal_cache_file)
        ).strip()
        if not self.personal_cache_file:
            raise ValueError("personal_cache_file ne peut pas être vide")
        if (
            not isinstance(self.personal_cache_ttl_seconds, int)
            or self.personal_cache_ttl_seconds < 0
        ):
            raise ValueError("personal_cache_ttl_seconds doit être un entier >= 0")
        if (
            not isinstance(self.personal_data_sync_minutes, int)
            or self.personal_data_sync_minutes < 1
        ):
            raise ValueError("personal_data_sync_minutes doit être un entier >= 1")
        if (
            not isinstance(self.personal_cache_retention_days, int)
            or self.personal_cache_retention_days < 0
        ):
            raise ValueError(
                "personal_cache_retention_days doit être un entier >= 0"
            )
        for name in (
            "memory_enabled",
            "memory_capture_answers",
            "memory_capture_composite",
            "memory_intent_llm",
        ):
            if not isinstance(getattr(self, name), bool):
                raise ValueError(f"{name} doit être un booléen")
        self.memory_file = _expand_path(str(self.memory_file)).strip()
        if self.memory_enabled and not self.memory_file:
            raise ValueError("memory_file ne peut pas être vide")
        if not isinstance(self.news_enabled, bool):
            raise ValueError("news_enabled doit être un booléen")
        self.news_limit = int(self.news_limit)
        if not 1 <= self.news_limit <= 20:
            raise ValueError("news_limit doit être entre 1 et 20")
        self.news_timelimit = str(self.news_timelimit).strip().lower() or "w"
        if self.news_timelimit not in {"d", "w", "m"}:
            raise ValueError("news_timelimit doit valoir d, w ou m")
        self.news_ttl_hours = int(self.news_ttl_hours)
        if self.news_ttl_hours < 0:
            raise ValueError("news_ttl_hours doit être >= 0")
        self.news_max_age_hours = int(self.news_max_age_hours)
        if self.news_max_age_hours < 0:
            raise ValueError("news_max_age_hours doit être >= 0")
        self.news_max_per_source = int(self.news_max_per_source)
        if self.news_max_per_source < 1:
            raise ValueError("news_max_per_source doit être >= 1")
        self.news_timeout = float(self.news_timeout)
        if self.news_timeout <= 0:
            raise ValueError("news_timeout doit être > 0")
        self.news_user_agent = str(self.news_user_agent).strip()
        if not self.news_user_agent:
            raise ValueError("news_user_agent ne peut pas être vide")
        if isinstance(self.news_rss_feeds, str):
            feeds = [self.news_rss_feeds]
        else:
            feeds = list(self.news_rss_feeds or [])
        self.news_rss_feeds = tuple(
            str(feed).strip() for feed in feeds if str(feed).strip()
        )
        if not isinstance(self.local_response_planner, bool):
            raise ValueError("local_response_planner doit être un booléen")
        for name in ("knowledge_enabled", "search_enabled"):
            if not isinstance(getattr(self, name), bool):
                raise ValueError(f"{name} doit être un booléen")
        self.facts_file = _expand_path(str(self.facts_file)).strip()
        if self.knowledge_enabled and not self.facts_file:
            raise ValueError("facts_file ne peut pas être vide")
        self.knowledge_timeout = float(self.knowledge_timeout)
        if self.knowledge_timeout <= 0:
            raise ValueError("knowledge_timeout doit être > 0")
        self.search_max_results = int(self.search_max_results)
        if not 1 <= self.search_max_results <= 10:
            raise ValueError("search_max_results doit être entre 1 et 10")
        self.search_timeout = float(self.search_timeout)
        if self.search_timeout <= 0:
            raise ValueError("search_timeout doit être > 0")
        self.search_region = str(self.search_region).strip() or "fr-fr"
        self.search_safesearch = (
            str(self.search_safesearch).strip().lower() or "moderate"
        )
        if self.search_safesearch not in {"off", "moderate", "strict"}:
            raise ValueError("search_safesearch doit valoir off, moderate ou strict")
        self.search_ttl_seconds = int(self.search_ttl_seconds)
        if self.search_ttl_seconds < 0:
            raise ValueError("search_ttl_seconds doit être >= 0")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise
    except Exception as exc:
        raise ValueError(f"Impossible de lire {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path} doit contenir un objet JSON")
    return data


def load_config(path: str | None = None) -> Config:
    """Charge la configuration.

    Priorité : --config, puis ./config.json, puis le profil embarqué, puis
    les valeurs par défaut. Les clés inconnues sont ignorées avec un
    avertissement.
    """

    config_path: Path | None = None
    if path:
        config_path = Path(path).expanduser()
        if not config_path.exists():
            raise FileNotFoundError(f"Fichier de configuration introuvable: {config_path}")
    elif (Path.cwd() / "config.json").exists():
        # Important pour une wheel installée : le fichier de configuration
        # doit être cherché dans le répertoire courant, pas dans
        # site-packages.
        config_path = Path.cwd() / "config.json"
    elif DEFAULT_CONFIG_FILE.exists():
        config_path = DEFAULT_CONFIG_FILE
    elif DEFAULT_USER_CONFIG_FILE.exists():
        # Configuration utilisateur créée par /model ou le panneau Android.
        # Elle contient éventuellement la clé API et reste en 0600.
        config_path = DEFAULT_USER_CONFIG_FILE
    elif DEFAULT_TARGET_CONFIG_FILE.exists():
        # Profil cible embarqué dans l'APK : le fichier config.json local
        # reste exclu du build pour ne jamais embarquer de secrets.
        config_path = DEFAULT_TARGET_CONFIG_FILE

    data: dict[str, Any] = {}
    if config_path is not None:
        data = _read_json(config_path)

    known = {f.name for f in fields(Config)}
    unknown = sorted(set(data) - known)
    if unknown:
        print(
            f"Avertissement: clés de configuration inconnues ignorées: {', '.join(unknown)}",
            file=sys.stderr,
        )
    data = {k: v for k, v in data.items() if k in known}
    if data.get("llm_provider") not in {None, "openrouter", "openai_compatible"}:
        # Anciennes configurations : tout fournisseur retiré retombe sur une
        # API compatible OpenAI.
        data["llm_provider"] = "openrouter"

    cfg = Config(**data)
    cfg.config_path = str(config_path) if config_path is not None else ""
    return cfg


def default_user_config_path() -> Path:
    """Chemin en écriture pour la configuration utilisateur."""
    return Path(DEFAULT_USER_CONFIG_FILE).expanduser()


def config_write_path(cfg: Config) -> Path:
    """Chemin où persister la configuration sans écraser le profil embarqué."""
    if cfg.config_path:
        path = Path(cfg.config_path).expanduser()
        if path.name != DEFAULT_TARGET_CONFIG_FILE.name:
            return path
    return default_user_config_path()


def save_config(cfg: Config, path: str | Path | None = None) -> Path:
    """Écrit la configuration en JSON, atomiquement et en 0600.

    Le profil embarqué dans l'APK n'est jamais modifié. La clé API peut donc
    être stockée dans le répertoire privé de l'application, jamais dans le
    dépôt ni dans l'APK.
    """
    target = (
        Path(path).expanduser()
        if path is not None
        else config_write_path(cfg)
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    data = cfg.to_dict()
    data.pop("config_path", None)
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    tmp = target.with_name(target.name + ".tmp")
    fd = os.open(
        str(tmp),
        os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
        0o600,
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
    return target
