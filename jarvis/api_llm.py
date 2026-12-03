from __future__ import annotations

import copy
import json
import time
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlparse

from .config import Config
from .llm import LlamaError
from .net import urlopen
from .parsing import sanitize_for_template


class OpenAICompatClient:
    """Backend Chat Completions compatible OpenAI (OpenRouter, etc.).

    L'agent construit ses messages dans le format OpenAI. ``apply_template``
    les mémorise, puis ``complete`` envoie la requête native avec les outils.
    Les tool calls natifs sont renvoyés séparément ; l'agent les normalise
    avant exécution. Aucun prompt texte spécifique à un modèle n'est fabriqué
    ici, contrairement aux runtimes locaux.
    """

    backend = "api"
    supports_prompt_cache = False

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.provider = str(cfg.llm_provider).strip().lower()
        self.base_url = str(cfg.llm_base_url).rstrip("/")
        self.model = str(cfg.llm_model).strip()
        self.api_key = str(cfg.llm_api_key).strip()
        self.timeout = max(1, int(cfg.llm_timeout))
        self.context_window = max(512, int(cfg.llm_context_window))
        self._messages: list[dict[str, Any]] = []
        self._tools: list[dict[str, Any]] = []
        self._last_prompt = ""
        self.last_error: str | None = None
        if self.base_url.endswith("/chat/completions"):
            self.chat_url = self.base_url
            self.models_url = self.base_url[: -len("/chat/completions")] + "/models"
        else:
            self.chat_url = self.base_url + "/chat/completions"
            self.models_url = self.base_url + "/models"
        host = urlparse(self.base_url).netloc.lower()
        self.key_url = (
            self.models_url[: -len("/models")] + "/key"
            if host == "openrouter.ai" or host.endswith(".openrouter.ai")
            else ""
        )

    # ------------------------------------------------------------------
    # Diagnostic
    # ------------------------------------------------------------------
    @property
    def model_hint(self) -> str:
        return self.model

    def describe(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "provider": self.provider,
            "active_url": self.chat_url,
            "model": self.model,
            "key_configured": bool(self.api_key),
        }

    def health(self) -> bool:
        if not self.api_key:
            self.last_error = "Clé API absente."
            return False
        try:
            if self.key_url:
                # OpenRouter expose /models publiquement : interroger /key
                # vérifie réellement la clé et évite un faux « ok ».
                self._request(
                    "GET",
                    self.key_url,
                    timeout=min(30, self.timeout),
                )
            else:
                self.list_models()
            self.last_error = None
            return True
        except LlamaError as exc:
            self.last_error = str(exc)
            return False

    def props(self) -> dict[str, Any]:
        return {
            "model_alias": self.model,
            "model_path": self.model,
            "context_window": self.context_window,
            "provider": self.provider,
            "api_url": self.base_url,
        }

    def list_models(self) -> list[str]:
        data = self._request("GET", self.models_url, timeout=min(30, self.timeout))
        entries = data.get("data") if isinstance(data, dict) else None
        if not isinstance(entries, list):
            return []
        models: list[str] = []
        for entry in entries:
            if isinstance(entry, dict) and entry.get("id"):
                models.append(str(entry["id"]))
        return models

    # ------------------------------------------------------------------
    # HTTP
    # ------------------------------------------------------------------
    @staticmethod
    def _error_message(body: str) -> str:
        try:
            parsed = json.loads(body)
        except Exception:
            return body.strip()[:500]
        if isinstance(parsed, dict):
            error = parsed.get("error", parsed)
            if isinstance(error, dict):
                return str(error.get("message") or error)
            return str(error)
        return str(parsed)

    def _redact(self, text: str) -> str:
        text = str(text or "")
        if self.api_key:
            text = text.replace(self.api_key, "[clé masquée]")
        return text

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": self.cfg.llm_user_agent,
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if self.cfg.llm_http_referer:
            headers["HTTP-Referer"] = self.cfg.llm_http_referer
        if self.cfg.llm_app_title:
            headers["X-Title"] = self.cfg.llm_app_title
        return headers

    def _request_once(
        self,
        method: str,
        url: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: int | None = None,
    ) -> Any:
        data = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=data,
            headers=self._headers(),
            method=method,
        )
        try:
            with urlopen(request, timeout=timeout or self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", "replace")
            finally:
                try:
                    exc.close()
                except Exception:
                    pass
            message = self._error_message(body)
            error = LlamaError(
                f"API HTTP {exc.code}: {self._redact(message)}",
                status=exc.code,
            )
            setattr(error, "retryable", exc.code == 429 or 500 <= exc.code <= 504)
            raise error from exc
        except urllib.error.URLError as exc:
            error = LlamaError(
                f"API injoignable sur {self.base_url} "
                f"({self._redact(str(exc.reason))})"
            )
            setattr(error, "retryable", True)
            raise error from exc
        except (TimeoutError, ConnectionError) as exc:
            error = LlamaError(
                f"Connexion API interrompue ({self._redact(str(exc))})"
            )
            setattr(error, "retryable", True)
            raise error from exc

        try:
            decoded = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise LlamaError(
                "Réponse non JSON de l'API: "
                f"{self._redact(repr(raw[:300]))}"
            ) from exc
        if not isinstance(decoded, dict):
            raise LlamaError("Réponse JSON invalide de l'API")
        return decoded

    def _request(
        self,
        method: str,
        url: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: int | None = None,
        retries: int = 2,
    ) -> Any:
        last_error: LlamaError | None = None
        for attempt in range(retries + 1):
            try:
                return self._request_once(
                    method, url, payload, timeout=timeout
                )
            except LlamaError as exc:
                last_error = exc
                if not getattr(exc, "retryable", False) or attempt >= retries:
                    raise
                time.sleep(0.5 * (attempt + 1))
        raise last_error or LlamaError("échec de la requête API")

    # ------------------------------------------------------------------
    # Compatibilité avec l'agent
    # ------------------------------------------------------------------
    def complete_raw(
        self,
        prompt: str,
        *,
        max_tokens: int = 1200,
        temperature: float = 0.0,
        top_p: float = 1.0,
    ) -> dict[str, Any]:
        """Complétion one-shot sans historique ni outils.

        Utilisée pour les tâches structurées hors conversation (propositions
        mémoire). Elle ne réutilise jamais ``_messages``, qui contient le
        dernier tour de l'agent.
        """
        if not self.api_key:
            raise LlamaError(
                "Clé API absente. Utilise /model ou la configuration privée."
            )
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "user", "content": str(prompt or "")}
            ],
            "max_tokens": max(1, int(max_tokens)),
            "temperature": float(temperature),
            "top_p": float(top_p),
            "stream": False,
        }
        data = self._request(
            "POST", self.chat_url, payload, timeout=self.timeout
        )
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LlamaError("Réponse API sans choix de complétion")
        choice = choices[0] if isinstance(choices[0], dict) else {}
        message = choice.get("message")
        if not isinstance(message, dict):
            message = {}
        content = message.get("content")
        if isinstance(content, list):
            content = "".join(
                str(part.get("text") or "")
                if isinstance(part, dict)
                else str(part)
                for part in content
            )
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        return {
            "content": str(content or ""),
            "finish_reason": choice.get("finish_reason"),
            "timings": {
                "prompt_n": prompt_tokens,
                "predicted_n": completion_tokens,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
            },
        }

    @staticmethod
    def _normalise_tool_calls(
        calls: Any,
    ) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for raw in calls or []:
            if not isinstance(raw, dict):
                continue
            function = raw.get("function") or {}
            name = str(function.get("name") or "").strip()
            if not name:
                continue
            arguments = function.get("arguments", {})
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except Exception:
                    arguments = {}
            if not isinstance(arguments, dict):
                arguments = {}
            try:
                safe_arguments = sanitize_for_template(arguments)
            except Exception as exc:
                raise LlamaError(
                    f"appel d'outil invalide pour {name}: {exc}"
                ) from exc
            call = {
                "id": str(raw.get("id") or f"call_{len(result)}"),
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": json.loads(
                        json.dumps(safe_arguments, ensure_ascii=False)
                    ),
                },
            }
            result.append(call)
        return result

    def _normalise_messages(
        self, messages: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        normalised: list[dict[str, Any]] = []
        for message in messages:
            if not isinstance(message, dict):
                continue
            role = str(message.get("role") or "").strip()
            if role not in {"system", "user", "assistant", "tool"}:
                continue
            content = message.get("content")
            if isinstance(content, list):
                parts = []
                for item in content:
                    if isinstance(item, dict):
                        parts.append(str(item.get("text") or ""))
                    else:
                        parts.append(str(item))
                content = "".join(parts)
            if content is None:
                content = ""
            item: dict[str, Any] = {
                "role": role,
                "content": str(content),
            }
            if role == "assistant":
                calls = self._normalise_tool_calls(
                    message.get("tool_calls") or []
                )
                if calls:
                    item["tool_calls"] = [
                        {
                            "id": call["id"],
                            "type": "function",
                            "function": {
                                "name": call["function"]["name"],
                                "arguments": json.dumps(
                                    call["function"]["arguments"],
                                    ensure_ascii=False,
                                ),
                            },
                        }
                        for call in calls
                    ]
                    if not item["content"]:
                        item["content"] = None
            elif role == "tool":
                tool_call_id = message.get("tool_call_id")
                if tool_call_id:
                    item["tool_call_id"] = str(tool_call_id)
                name = message.get("name")
                if name:
                    item["name"] = str(name)
            normalised.append(item)
        return normalised

    def apply_template(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        *,
        enable_thinking: bool = False,
        add_generation_prompt: bool = True,
    ) -> str:
        del enable_thinking, add_generation_prompt
        self._messages = self._normalise_messages(messages)
        self._tools = copy.deepcopy(list(tools or []))
        self._last_prompt = json.dumps(
            {"messages": self._messages, "tools": self._tools},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return self._last_prompt

    def tokenize(self, text: str) -> int:
        # Aucun endpoint de tokenisation standard n'existe dans Chat
        # Completions. On garde une estimation stable, uniquement destinée
        # au budget de contexte ; le serveur applique sa vraie tokenisation.
        value = str(text or "")
        if not value:
            return 0
        return max(1, (len(value) + 3) // 4)

    def prepare_turn(self) -> dict[str, Any]:
        if not self.api_key:
            raise LlamaError(
                "Clé API absente. Utilise /model ou la configuration privée."
            )
        return self.describe()

    def complete(
        self,
        prompt: str,
        *,
        max_tokens: int = 320,
        temperature: float = 0.2,
        top_p: float = 0.95,
        top_k: int = 64,
        repeat_penalty: float = 1.05,
    ) -> dict[str, Any]:
        del top_k, repeat_penalty
        if not self.api_key:
            raise LlamaError(
                "Clé API absente. Utilise /model ou la configuration privée."
            )
        messages = self._messages
        if not messages:
            messages = [{"role": "user", "content": str(prompt or "")}]
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max(1, int(max_tokens)),
            "temperature": float(temperature),
            "top_p": float(top_p),
            "stream": False,
        }
        if self._tools:
            payload["tools"] = self._tools
            payload["tool_choice"] = "auto"
        data = self._request(
            "POST", self.chat_url, payload, timeout=self.timeout
        )
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LlamaError("Réponse API sans choix de complétion")
        choice = choices[0] if isinstance(choices[0], dict) else {}
        message = choice.get("message") or {}
        content = message.get("content")
        if isinstance(content, list):
            content = "".join(
                str(part.get("text") or "")
                if isinstance(part, dict)
                else str(part)
                for part in content
            )
        calls = self._normalise_tool_calls(message.get("tool_calls") or [])
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        timings = {
            "prompt_n": prompt_tokens,
            "predicted_n": completion_tokens,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
        }
        result: dict[str, Any] = {
            "content": str(content or ""),
            "timings": timings,
            "finish_reason": choice.get("finish_reason"),
        }
        if calls:
            result["tool_calls"] = calls
        return result

    # ------------------------------------------------------------------
    # Compatibilité avec les commandes LLM
    # ------------------------------------------------------------------
    def slots(self) -> list[dict[str, Any]]:
        return []

    def save_slot(
        self, filename: str, slot: int | None = None
    ) -> dict[str, Any]:
        del filename, slot
        raise LlamaError("cache de prompt non disponible pour ce backend API")

    def restore_slot(
        self, filename: str, slot: int | None = None
    ) -> dict[str, Any]:
        del filename, slot
        raise LlamaError("cache de prompt non disponible pour ce backend API")

    def close(self) -> None:
        return None
