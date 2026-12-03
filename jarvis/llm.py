from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any


class LlamaError(RuntimeError):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class LlamaClient:
    """Client minimal pour llama-server (API /completion + template Jinja).

    On n'utilise volontairement pas /v1/chat/completions : sur ce build,
    le tool-calling natif du serveur a produit des erreurs
    "Tool execution interrupted". On applique donc le template du modèle
    nous-mêmes via /apply-template, puis l'agent parse les appels d'outils.
    """

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8080",
        timeout: int = 900,
        id_slot: int = 0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = int(timeout)
        self.id_slot = int(id_slot)
        self._slot_supported = True

    # ------------------------------------------------------------------
    # HTTP
    # ------------------------------------------------------------------
    @staticmethod
    def _error_message(body: str) -> str:
        """Extrait le message utile d'une erreur HTTP llama.cpp."""
        message = body
        try:
            parsed = json.loads(body)
            err = parsed.get("error", parsed)
            if isinstance(err, dict):
                message = str(err.get("message") or err)
            else:
                message = str(err)
        except Exception:
            pass
        return message

    def _request_once(
        self,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: int | None = None,
        method: str | None = None,
    ) -> Any:
        url = self.base_url + path
        data = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        req = urllib.request.Request(
            url,
            data=data,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method=method or ("POST" if data is not None else "GET"),
        )

        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                raw = resp.read()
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
            # 502/503/504 sont généralement transitoires pendant qu'un moteur
            # local termine son chargement. Ils sont réessayés par _request.
            error = LlamaError(f"HTTP {exc.code}: {message}", status=exc.code)
            setattr(error, "retryable", exc.code in {502, 503, 504})
            raise error from exc
        except urllib.error.URLError as exc:
            error = LlamaError(
                f"Serveur llama.cpp injoignable sur {self.base_url} ({exc.reason})"
            )
            setattr(error, "retryable", True)
            raise error from exc
        except ConnectionError as exc:
            error = LlamaError(
                f"Connexion au serveur llama.cpp interrompue sur "
                f"{self.base_url} ({exc})"
            )
            setattr(error, "retryable", True)
            raise error from exc
        except TimeoutError as exc:
            raise LlamaError(
                f"Délai dépassé après {timeout or self.timeout}s"
            ) from exc

        try:
            decoded = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise LlamaError(f"Réponse non JSON du serveur: {raw[:300]!r}") from exc
        if not isinstance(decoded, (dict, list)):
            raise LlamaError("Réponse JSON invalide du serveur")
        return decoded

    def _request(
        self,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: int | None = None,
        method: str | None = None,
        retries: int = 2,
    ) -> Any:
        """Requête HTTP avec reprise sur les coupures transitoires.

        La première requête après le démarrage de llama-server peut être
        réinitialisée pendant que le serveur termine son initialisation
        interne. On réessaie uniquement les erreurs de transport et les
        réponses 502/503/504, jamais une erreur fonctionnelle (400, etc.).
        """
        attempts = max(0, int(retries))
        last_error: LlamaError | None = None
        for attempt in range(attempts + 1):
            try:
                return self._request_once(
                    path, payload, timeout=timeout, method=method
                )
            except LlamaError as exc:
                last_error = exc
                if not getattr(exc, "retryable", False) or attempt >= attempts:
                    raise
                # Backoff court : le serveur local termine souvent son
                # initialisation en moins d'une seconde.
                time.sleep(0.4 * (attempt + 1))
        raise last_error or LlamaError("échec de la requête llama.cpp")

    def health(self) -> bool:
        try:
            data = self._request("/health", timeout=3, retries=0)
            return data.get("status") == "ok"
        except LlamaError:
            return False

    def props(self) -> dict[str, Any]:
        return self._request("/props", timeout=5)

    def slots(self) -> list[dict[str, Any]]:
        data = self._request("/slots", timeout=5)
        if isinstance(data, dict):
            data = data.get("slots", [])
        if not isinstance(data, list):
            return []
        return [slot for slot in data if isinstance(slot, dict)]

    def save_slot(
        self, filename: str, slot: int | None = None
    ) -> dict[str, Any]:
        """Sauvegarde le KV cache d'un slot côté serveur.

        Le serveur doit être lancé avec --slot-save-path.
        """
        slot_id = self.id_slot if slot is None else int(slot)
        data = self._request(
            f"/slots/{slot_id}?action=save",
            {"filename": filename},
            timeout=120,
        )
        if not isinstance(data, dict):
            raise LlamaError("Réponse inattendue pour la sauvegarde du slot")
        return data

    def restore_slot(
        self, filename: str, slot: int | None = None
    ) -> dict[str, Any]:
        """Restaure un KV cache de slot sauvegardé côté serveur."""
        slot_id = self.id_slot if slot is None else int(slot)
        data = self._request(
            f"/slots/{slot_id}?action=restore",
            {"filename": filename},
            timeout=120,
        )
        if not isinstance(data, dict):
            raise LlamaError("Réponse inattendue pour la restauration du slot")
        return data

    # ------------------------------------------------------------------
    # Template / tokens
    # ------------------------------------------------------------------
    def apply_template(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        *,
        enable_thinking: bool = False,
        add_generation_prompt: bool = True,
    ) -> str:
        payload: dict[str, Any] = {
            "messages": messages,
            "add_generation_prompt": bool(add_generation_prompt),
            "chat_template_kwargs": {"enable_thinking": bool(enable_thinking)},
        }
        if tools:
            payload["tools"] = tools

        data = self._request("/apply-template", payload, timeout=20)
        prompt = data.get("prompt")
        if not isinstance(prompt, str) or not prompt:
            raise LlamaError(f"/apply-template n'a pas renvoyé de prompt: {data}")
        return prompt

    def tokenize(self, text: str) -> int:
        if not text:
            return 0
        data = self._request("/tokenize", {"content": text}, timeout=20)
        tokens = data.get("tokens")
        if not isinstance(tokens, list):
            raise LlamaError(f"/tokenize réponse invalide: {data}")
        return len(tokens)

    # ------------------------------------------------------------------
    # Génération
    # ------------------------------------------------------------------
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
        payload: dict[str, Any] = {
            "prompt": prompt,
            "n_predict": int(max_tokens),
            "temperature": float(temperature),
            "top_p": float(top_p),
            "top_k": int(top_k),
            "repeat_penalty": float(repeat_penalty),
            "stop": ["<|im_end|>", "<|endoftext|>", "<turn|>"],
            "cache_prompt": True,
            "stream": False,
            "n_probs": 0,
        }
        if self._slot_supported and self.id_slot >= 0:
            payload["id_slot"] = self.id_slot

        try:
            return self._request("/completion", payload, timeout=self.timeout)
        except LlamaError as exc:
            # Certains builds n'acceptent pas id_slot dans /completion.
            if self._slot_supported and self.id_slot >= 0 and exc.status == 400:
                self._slot_supported = False
                payload.pop("id_slot", None)
                return self._request("/completion", payload, timeout=self.timeout)
            raise
