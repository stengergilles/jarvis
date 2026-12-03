from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from ..config import Config
from ..safety import CONFIRM, DANGER, SAFE, DENIED
from .common import read_text_file, sanitize_result
from .saf import SafError, SafStorage, normalize_saf_path

_SENSITIVE_PARTS = {".ssh", ".gnupg", ".pki", ".aws", ".azure"}
_SENSITIVE_NAMES = {
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    ".env",
    ".netrc",
    "credentials",
    "credentials.json",
    "token",
    "tokens.json",
    "passwd",
    "shadow",
}
_SENSITIVE_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".kdbx"}
# Sur POSIX, `Path("C:\\...")` est relatif : on refuse explicitement ces
# chemins Windows au lieu de les préfixer avec le répertoire courant.
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")


class FileToolError(RuntimeError):
    pass


class FileTool:
    name = "files"
    description = (
        "Lit, liste, écrit, crée ou supprime un fichier. Les chemins relatifs "
        "partent du répertoire courant (dossier privé de l'app sur Android) ; "
        "les chemins absolus restent limités par les racines autorisées. "
        "Sur Android, un chemin saf:/… utilise le dossier choisi via /saf grant."
    )
    parameters = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["list", "read", "write", "delete", "mkdir"],
                "description": "Opération.",
            },
            "path": {
                "type": "string",
                "description": (
                    "Chemin absolu, relatif au répertoire courant, ou saf:/…"
                ),
            },
            "content": {
                "type": "string",
                "description": "Contenu (write).",
            },
        },
        "required": ["action", "path"],
    }

    def __init__(
        self,
        cfg: Config,
        saf: Any | None = None,
        cwd: str | Path | None = None,
    ) -> None:
        self.cfg = cfg
        self.saf = saf
        self.roots = [Path(os.path.expanduser(r)).resolve(strict=False) for r in cfg.file_roots]
        self._cwd_override = (
            self._normalize_cwd(cwd)
            if cwd is not None and str(cwd).strip()
            else None
        )

    @staticmethod
    def _normalize_cwd(value: str | Path) -> Path:
        return Path(os.path.expanduser(str(value))).resolve(strict=False)

    @property
    def cwd(self) -> Path:
        """Répertoire de base des chemins relatifs.

        Sur Android, la session fixe `file_cwd` sur le dossier privé de
        l'application. Ailleurs, une valeur vide suit le répertoire courant
        du processus, y compris s'il change après la construction de l'outil.
        """
        if self._cwd_override is not None:
            return self._cwd_override
        configured = str(getattr(self.cfg, "file_cwd", "") or "").strip()
        if configured:
            return self._normalize_cwd(configured)
        return Path.cwd().resolve(strict=False)

    # ------------------------------------------------------------------
    # Sécurité
    # ------------------------------------------------------------------
    def _resolve(self, raw: str) -> Path:
        raw_path = str(raw).strip()
        if not raw_path:
            raise FileToolError("chemin vide")
        if SafStorage.is_saf_path(raw_path):
            raise FileToolError("un chemin SAF doit passer par l'interface SAF")
        expanded = os.path.expanduser(raw_path)
        has_drive = bool(_WINDOWS_DRIVE_RE.match(expanded))
        if os.name != "nt" and has_drive:
            raise FileToolError(
                "chemin Windows absolu non supporté sur cette plateforme"
            )
        path = Path(expanded)
        if not path.is_absolute() and not has_drive:
            path = self.cwd / path
        resolved = path.resolve(strict=False)

        for root in self.roots:
            if resolved == root or root in resolved.parents:
                return resolved
        allowed = ", ".join(str(r) for r in self.roots)
        raise FileToolError(f"chemin hors des racines autorisées ({allowed}): {resolved}")

    def _is_sensitive(self, path: Path) -> bool:
        if any(part in _SENSITIVE_PARTS for part in path.parts):
            return True
        if path.name in _SENSITIVE_NAMES:
            return True
        if path.suffix.lower() in _SENSITIVE_SUFFIXES:
            return True
        return False

    @staticmethod
    def _is_sensitive_saf(parts: list[str]) -> bool:
        if any(part in _SENSITIVE_PARTS for part in parts):
            return True
        if parts and parts[-1] in _SENSITIVE_NAMES:
            return True
        if parts and Path(parts[-1]).suffix.lower() in _SENSITIVE_SUFFIXES:
            return True
        return False

    def _saf_parts(self, raw: str) -> list[str]:
        try:
            return normalize_saf_path(raw)
        except SafError as exc:
            raise FileToolError(str(exc)) from exc

    def _saf_configured(self) -> bool:
        return bool(self.saf is not None and getattr(self.saf, "configured", False))

    def risk(self, args: dict[str, Any]) -> tuple[str, str]:
        action = str(args.get("action", "")).strip()
        raw_path = str(args.get("path", "")).strip()

        if action not in {"list", "read", "write", "delete", "mkdir"}:
            return DENIED, f"action inconnue: {action}"
        if not raw_path:
            return DENIED, "chemin vide"

        if SafStorage.is_saf_path(raw_path):
            if self.saf is None:
                return DENIED, "interface SAF indisponible"
            try:
                parts = self._saf_parts(raw_path)
            except FileToolError as exc:
                return DENIED, str(exc)
            if not self._saf_configured():
                return DENIED, "aucun dossier SAF autorisé; utilise /saf grant"
            sensitive = self._is_sensitive_saf(parts)
            if action in {"list", "read"}:
                if sensitive:
                    return CONFIRM, "fichier ou dossier SAF sensible"
                return SAFE, f"{action} en lecture seule via SAF"
            if action == "write":
                if sensitive:
                    return DANGER, "écriture dans un fichier SAF sensible"
                return CONFIRM, "écriture de fichier via SAF"
            if action == "delete":
                if sensitive:
                    return DANGER, "suppression d'un fichier SAF sensible"
                return DANGER, "suppression de fichier via SAF"
            if action == "mkdir":
                return CONFIRM, "création de dossier via SAF"
            return CONFIRM, "opération fichier SAF"

        try:
            path = self._resolve(raw_path)
        except FileToolError as exc:
            return DENIED, str(exc)

        sensitive = self._is_sensitive(path)

        if action in {"list", "read"}:
            if sensitive:
                return CONFIRM, "fichier ou dossier sensible"
            return SAFE, f"{action} en lecture seule"

        if action == "write":
            if sensitive:
                return DANGER, "écriture dans un fichier sensible"
            return CONFIRM, "écriture de fichier"

        if action == "delete":
            if sensitive:
                return DANGER, "suppression d'un fichier sensible"
            return DANGER, "suppression de fichier"

        if action == "mkdir":
            return CONFIRM, "création de dossier"

        return CONFIRM, "opération fichier"

    # ------------------------------------------------------------------
    # Exécution
    # ------------------------------------------------------------------
    def execute(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action", "")).strip()
        raw_path = str(args.get("path", "")).strip()
        if SafStorage.is_saf_path(raw_path):
            return self._execute_saf(action, raw_path, args)
        path = self._resolve(raw_path)

        if action == "list":
            return self._list(path)
        if action == "read":
            return self._read(path)
        if action == "write":
            return self._write(path, str(args.get("content", "")))
        if action == "delete":
            return self._delete(path)
        if action == "mkdir":
            path.mkdir(parents=True, exist_ok=True)
            return {"path": str(path), "created": True}
        return {"error": f"action inconnue: {action}"}

    def _execute_saf(
        self, action: str, raw_path: str, args: dict[str, Any]
    ) -> dict[str, Any]:
        if self.saf is None:
            return {"error": "interface SAF indisponible"}
        if not self._saf_configured():
            return {"error": "aucun dossier SAF autorisé; utilise /saf grant"}
        try:
            if action == "list":
                return self.saf.list(raw_path)
            if action == "read":
                return self.saf.read(raw_path)
            if action == "write":
                return self.saf.write(raw_path, str(args.get("content", "")))
            if action == "delete":
                return self.saf.delete(raw_path)
            if action == "mkdir":
                return self.saf.mkdir(raw_path)
        except SafError as exc:
            return {"error": str(exc)}
        except Exception as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}
        return {"error": f"action inconnue: {action}"}

    def _list(self, path: Path) -> dict[str, Any]:
        if not path.exists():
            return {"error": f"chemin introuvable: {path}"}
        if not path.is_dir():
            return {"error": f"pas un dossier: {path}"}

        entries: list[dict[str, Any]] = []
        try:
            children = sorted(path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except PermissionError as exc:
            return {"error": f"permission refusée: {exc}"}

        for child in children[:200]:
            try:
                is_dir = child.is_dir()
                size = None if is_dir else child.stat().st_size
            except OSError:
                is_dir = False
                size = None
            entries.append(
                {
                    "name": child.name + ("/" if is_dir else ""),
                    "type": "dir" if is_dir else "file",
                    "size": size,
                }
            )

        result: dict[str, Any] = {
            "path": str(path),
            "count": len(entries),
            "entries": entries,
        }
        if len(children) > 200:
            result["truncated"] = True
            result["total"] = len(children)
        return result

    def _read(self, path: Path) -> dict[str, Any]:
        if not path.exists():
            return {"error": f"fichier introuvable: {path}"}
        if not path.is_file():
            return {"error": f"pas un fichier: {path}"}
        try:
            text, truncated = read_text_file(path, max_bytes=131072)
        except Exception as exc:
            return {"error": f"lecture impossible: {exc}"}

        result: dict[str, Any] = {
            "path": str(path),
            "content": sanitize_result(text, self.cfg.max_tool_output),
            "size": path.stat().st_size,
        }
        if truncated:
            result["truncated"] = True
        return result

    def _write(self, path: Path, content: str) -> dict[str, Any]:
        if len(content.encode("utf-8")) > 512 * 1024:
            return {"error": "contenu trop volumineux (max 512 Ko)"}
        if path.exists() and path.is_dir():
            return {"error": f"un dossier existe à ce chemin: {path}"}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return {
            "path": str(path),
            "bytes": len(content.encode("utf-8")),
            "written": True,
        }

    def _delete(self, path: Path) -> dict[str, Any]:
        if not path.exists() and not path.is_symlink():
            return {"error": f"fichier introuvable: {path}"}
        if path.is_dir() and not path.is_symlink():
            return {
                "error": "suppression de dossier non autorisée par cet outil"
            }
        path.unlink()
        return {"path": str(path), "deleted": True}
