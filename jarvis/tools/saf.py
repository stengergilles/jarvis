from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from urllib.parse import unquote


class SafError(RuntimeError):
    """Erreur de l'interface Storage Access Framework."""


def _as_int(value: Any) -> int:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return 0


def normalize_saf_path(raw: str) -> list[str]:
    """Convertit ``saf:/Documents/note.txt`` en composants sûrs.

    Les composants vides, ``.`` et ``..`` sont interdits : un chemin SAF ne
    doit jamais permettre de remonter hors de l'arborescence autorisée.
    """
    text = str(raw or "").strip()
    if text.lower().startswith("saf:"):
        text = text[4:]
    text = unquote(text).replace("\\", "/")
    if text.startswith("/"):
        text = text[1:]
    if text.endswith("/"):
        text = text.rstrip("/")
    if not text:
        return []
    parts = text.split("/")
    for part in parts:
        if not part or part in {".", ".."} or "\x00" in part:
            raise SafError(f"chemin SAF invalide: {raw}")
    return parts


class SafStorage:
    """Accès aux fichiers partagés Android via SAF.

    L'utilisateur autorise une arborescence avec ``/saf grant``. Jarvis ne
    manipule ensuite que des chemins logiques ``saf:/...`` à l'intérieur de
    cette arborescence ; aucune permission de stockage globale n'est demandée.
    """

    REQUEST_CODE = 0x4A41
    _STATE_FILE = "saf.json"

    def __init__(self, cfg: Any, data_dir: str | Path | None = None) -> None:
        self.cfg = cfg
        base = Path(data_dir or getattr(cfg, "data_dir", "") or "~/.jarvis")
        self.data_dir = base.expanduser()
        self.state_path = self.data_dir / self._STATE_FILE
        self._uri: str | None = None
        self._last_error: str | None = None
        self._result_pending = False
        self._load_state()

    # ------------------------------------------------------------------
    # État et disponibilité
    # ------------------------------------------------------------------
    def _load_state(self) -> None:
        try:
            import json

            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            uri = str(data.get("tree_uri") or "").strip()
            self._uri = uri or None
        except Exception:
            self._uri = None

    def _save_state(self, uri: str) -> None:
        import json

        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(
            json.dumps({"tree_uri": uri}, ensure_ascii=False),
            encoding="utf-8",
        )

    @staticmethod
    def available() -> bool:
        try:
            from android import mActivity  # type: ignore  # noqa: F401
            from jnius import autoclass  # type: ignore  # noqa: F401
        except Exception:
            return False
        return True

    @staticmethod
    def preload_android_bindings() -> None:
        """Charge tôt les classes Java propres à l'application.

        JNI ``FindClass`` lancé depuis un thread Python attaché utilise le
        classloader système et ne voit pas les classes de l'APK. Les charger
        depuis le thread Kivy principal évite un ``ClassNotFoundException``
        quand ``android.activity.bind`` est appelé plus tard depuis un worker.
        """
        try:
            from jnius import autoclass  # type: ignore

            autoclass("org.kivy.android.PythonActivity")
            autoclass("org.kivy.android.PythonActivity$ActivityResultListener")
            autoclass("org.kivy.android.PythonActivity$NewIntentListener")
        except Exception:
            pass

    @staticmethod
    def is_saf_path(raw: str) -> bool:
        return str(raw or "").strip().lower().startswith("saf:")

    @property
    def configured(self) -> bool:
        return bool(self._uri)

    def status(self) -> dict[str, Any]:
        return {
            "available": self.available(),
            "configured": self.configured,
            "tree_uri": self._uri,
            "state_file": str(self.state_path),
            "error": self._last_error,
        }

    # ------------------------------------------------------------------
    # Autorisation d'une arborescence
    # ------------------------------------------------------------------
    def request_tree(self) -> dict[str, Any]:
        """Ouvre le sélecteur Android ACTION_OPEN_DOCUMENT_TREE."""
        if not self.available():
            raise SafError("SAF disponible uniquement dans l'application Android")
        try:
            import android.activity as activity  # type: ignore
            from android import mActivity  # type: ignore
            from android.runnable import run_on_ui_thread  # type: ignore
            from jnius import autoclass  # type: ignore
        except Exception as exc:
            raise SafError(f"pont Android indisponible: {exc}") from exc

        self._result_pending = True
        self._last_error = None

        def launch() -> None:
            # L'enregistrement du listener doit se faire sur le thread UI.
            # Depuis un worker Python, JNI FindClass utilise le classloader
            # système et échoue sur les classes de l'APK (ActivityResultListener).
            try:
                activity.unbind(on_activity_result=self._on_activity_result)
            except Exception:
                pass
            try:
                activity.bind(on_activity_result=self._on_activity_result)
            except Exception as exc:
                self._last_error = f"écoute du résultat impossible: {exc}"
                self._result_pending = False
                return
            try:
                Intent = autoclass("android.content.Intent")
                intent = Intent(Intent.ACTION_OPEN_DOCUMENT_TREE)
                intent.addFlags(
                    Intent.FLAG_GRANT_READ_URI_PERMISSION
                    | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
                    | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION
                    | Intent.FLAG_GRANT_PREFIX_URI_PERMISSION
                )
                mActivity.startActivityForResult(intent, self.REQUEST_CODE)
            except Exception as exc:
                self._last_error = str(exc)
                self._result_pending = False
                try:
                    activity.unbind(on_activity_result=self._on_activity_result)
                except Exception:
                    pass

        try:
            run_on_ui_thread(launch)()
        except Exception:
            launch()
        return {
            "started": True,
            "message": (
                "Choisis un dossier dans le sélecteur Android. "
                "Ensuite utilise des chemins saf:/… dans l'outil fichiers."
            ),
        }

    def _on_activity_result(self, request_code, result_code, intent) -> None:
        if _as_int(request_code) != self.REQUEST_CODE:
            return
        try:
            import android.activity as activity  # type: ignore
            from android import mActivity  # type: ignore
            from jnius import autoclass  # type: ignore
        except Exception as exc:
            self._last_error = str(exc)
            self._result_pending = False
            return
        try:
            activity.unbind(on_activity_result=self._on_activity_result)
        except Exception:
            pass
        self._result_pending = False
        if _as_int(result_code) != -1:
            self._last_error = "sélection annulée"
            return
        try:
            data = intent.getData()
            if data is None:
                raise SafError("aucune arborescence retournée")
            uri = str(data.toString())
            Intent = autoclass("android.content.Intent")
            flags = (
                Intent.FLAG_GRANT_READ_URI_PERMISSION
                | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
            )
            resolver = mActivity.getContentResolver()
            resolver.takePersistableUriPermission(data, flags)
            self._uri = uri
            self._save_state(uri)
            self._last_error = None
        except Exception as exc:
            self._last_error = f"autorisation SAF impossible: {exc}"

    def revoke(self) -> dict[str, Any]:
        if self._uri:
            try:
                from android import mActivity  # type: ignore
                from jnius import autoclass  # type: ignore

                uri = autoclass("android.net.Uri").parse(self._uri)
                Intent = autoclass("android.content.Intent")
                mActivity.getContentResolver().releasePersistableUriPermission(
                    uri,
                    Intent.FLAG_GRANT_READ_URI_PERMISSION
                    | Intent.FLAG_GRANT_WRITE_URI_PERMISSION,
                )
            except Exception as exc:
                self._last_error = str(exc)
        self._uri = None
        try:
            self.state_path.unlink()
        except FileNotFoundError:
            pass
        return self.status()

    # ------------------------------------------------------------------
    # Primitives Android
    # ------------------------------------------------------------------
    def _require_uri(self) -> str:
        if not self._uri:
            raise SafError(
                "aucun dossier SAF autorisé; lance /saf grant puis choisis "
                "un dossier"
            )
        return self._uri

    @staticmethod
    def _android():
        try:
            from android import mActivity  # type: ignore
            from jnius import autoclass  # type: ignore
        except Exception as exc:
            raise SafError(f"pont Android indisponible: {exc}") from exc
        return mActivity, autoclass

    @staticmethod
    def _uri_object(uri: str):
        _, autoclass = SafStorage._android()
        return autoclass("android.net.Uri").parse(uri)

    def _tree_uri(self):
        return self._uri_object(self._require_uri())

    def _resolver(self):
        mActivity, _ = self._android()
        return mActivity.getContentResolver()

    def _root_doc_id(self) -> str:
        _, autoclass = self._android()
        DocumentsContract = autoclass("android.provider.DocumentsContract")
        return str(DocumentsContract.getTreeDocumentId(self._tree_uri()))

    def _document_uri(self, doc_id: str):
        _, autoclass = self._android()
        DocumentsContract = autoclass("android.provider.DocumentsContract")
        return DocumentsContract.buildDocumentUriUsingTree(
            self._tree_uri(), doc_id
        )

    def _children(self, doc_id: str) -> list[dict[str, Any]]:
        _, autoclass = self._android()
        DocumentsContract = autoclass("android.provider.DocumentsContract")
        Document = autoclass("android.provider.DocumentsContract$Document")
        resolver = self._resolver()
        child_uri = DocumentsContract.buildChildDocumentsUriUsingTree(
            self._tree_uri(), doc_id
        )
        projection = [
            Document.COLUMN_DOCUMENT_ID,
            Document.COLUMN_DISPLAY_NAME,
            Document.COLUMN_MIME_TYPE,
            Document.COLUMN_SIZE,
            Document.COLUMN_LAST_MODIFIED,
        ]
        try:
            cursor = resolver.query(
                child_uri,
                projection,
                None,
                None,
                Document.COLUMN_DISPLAY_NAME + " COLLATE NOCASE ASC",
            )
        except Exception as exc:
            raise SafError(f"liste SAF impossible: {exc}") from exc
        if cursor is None:
            return []
        entries: list[dict[str, Any]] = []
        try:
            while cursor.moveToNext():
                row: dict[str, Any] = {}
                for key, column in zip(
                    ("id", "name", "mime", "size", "modified"), projection
                ):
                    index = int(cursor.getColumnIndex(column))
                    if index < 0 or bool(cursor.isNull(index)):
                        row[key] = None
                    elif key == "size":
                        try:
                            row[key] = int(cursor.getLong(index))
                        except Exception:
                            row[key] = None
                    else:
                        row[key] = str(cursor.getString(index))
                if row.get("id") and row.get("name"):
                    entries.append(row)
        finally:
            try:
                cursor.close()
            except Exception:
                pass
        return entries

    def _find_child(self, parent_id: str, name: str) -> dict[str, Any] | None:
        needle = str(name).casefold()
        for entry in self._children(parent_id):
            if str(entry.get("name") or "").casefold() == needle:
                return entry
        return None

    def _resolve_parent(
        self, parts: list[str], *, create_parent: bool = False
    ) -> tuple[str, str | None, dict[str, Any] | None]:
        parent_id = self._root_doc_id()
        for part in parts[:-1]:
            child = self._find_child(parent_id, part)
            if child is None:
                if not create_parent:
                    raise SafError(f"dossier SAF introuvable: {part}")
                child = self._create_dir(parent_id, part)
            if child.get("mime") != "vnd.android.document/directory":
                raise SafError(f"ce n'est pas un dossier SAF: {part}")
            parent_id = str(child["id"])
        name = parts[-1] if parts else None
        existing = self._find_child(parent_id, name) if name else None
        return parent_id, name, existing

    def _create_dir(self, parent_id: str, name: str) -> dict[str, Any]:
        _, autoclass = self._android()
        DocumentsContract = autoclass("android.provider.DocumentsContract")
        Document = autoclass("android.provider.DocumentsContract$Document")
        resolver = self._resolver()
        parent_uri = self._document_uri(parent_id)
        try:
            created = DocumentsContract.createDocument(
                resolver, parent_uri, Document.MIME_TYPE_DIR, name
            )
        except Exception as exc:
            raise SafError(f"création du dossier SAF impossible: {exc}") from exc
        if created is None:
            raise SafError("création du dossier SAF refusée")
        return {
            "id": str(DocumentsContract.getDocumentId(created)),
            "name": name,
            "mime": Document.MIME_TYPE_DIR,
            "size": None,
            "modified": None,
        }

    # ------------------------------------------------------------------
    # Opérations fichiers
    # ------------------------------------------------------------------
    def list(self, raw: str) -> dict[str, Any]:
        parts = normalize_saf_path(raw)
        if parts:
            parent_id, name, existing = self._resolve_parent(parts)
            if existing is None:
                raise SafError(f"dossier SAF introuvable: {'/'.join(parts)}")
            if existing.get("mime") != "vnd.android.document/directory":
                raise SafError(f"pas un dossier SAF: {'/'.join(parts)}")
            doc_id = str(existing["id"])
        else:
            doc_id = self._root_doc_id()
        entries = []
        for entry in self._children(doc_id):
            is_dir = entry.get("mime") == "vnd.android.document/directory"
            entries.append(
                {
                    "name": str(entry.get("name") or "")
                    + ("/" if is_dir else ""),
                    "type": "dir" if is_dir else "file",
                    "size": None if is_dir else entry.get("size"),
                }
            )
        return {
            "path": "saf:/" + "/".join(parts),
            "count": len(entries),
            "entries": entries[:200],
            "source": "android-saf",
        }

    def read(self, raw: str, *, max_bytes: int = 131072) -> dict[str, Any]:
        parts = normalize_saf_path(raw)
        if not parts:
            raise SafError("lecture SAF: fichier attendu")
        _, _, existing = self._resolve_parent(parts)
        if existing is None:
            raise SafError(f"fichier SAF introuvable: {'/'.join(parts)}")
        if existing.get("mime") == "vnd.android.document/directory":
            raise SafError(f"pas un fichier SAF: {'/'.join(parts)}")
        uri = self._document_uri(str(existing["id"]))
        fd = self._open_fd(uri, "r")
        try:
            chunks: list[bytes] = []
            remaining = max_bytes + 1
            while remaining > 0:
                chunk = os.read(fd, min(65536, remaining))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            raw_bytes = b"".join(chunks)
        finally:
            try:
                os.close(fd)
            except OSError:
                pass
        truncated = len(raw_bytes) > max_bytes
        text = raw_bytes[:max_bytes].decode("utf-8", "replace")
        return {
            "path": "saf:/" + "/".join(parts),
            "content": text,
            "size": existing.get("size"),
            "truncated": truncated,
            "source": "android-saf",
        }

    def write(self, raw: str, content: str) -> dict[str, Any]:
        parts = normalize_saf_path(raw)
        if not parts:
            raise SafError("écriture SAF: fichier attendu")
        data = str(content).encode("utf-8")
        if len(data) > 512 * 1024:
            raise SafError("contenu trop volumineux (max 512 Ko)")
        parent_id, name, existing = self._resolve_parent(parts)
        if existing is not None and existing.get("mime") == "vnd.android.document/directory":
            raise SafError(f"un dossier existe à ce chemin: {'/'.join(parts)}")
        if existing is None:
            _, autoclass = self._android()
            DocumentsContract = autoclass("android.provider.DocumentsContract")
            try:
                created = DocumentsContract.createDocument(
                    self._resolver(),
                    self._document_uri(parent_id),
                    "text/plain",
                    str(name),
                )
            except Exception as exc:
                raise SafError(f"création du fichier SAF impossible: {exc}") from exc
            if created is None:
                raise SafError("création du fichier SAF refusée")
            doc_id = str(DocumentsContract.getDocumentId(created))
        else:
            doc_id = str(existing["id"])
        fd = self._open_fd(self._document_uri(doc_id), "wt")
        try:
            view = memoryview(data)
            while view:
                written = os.write(fd, view)
                if written <= 0:
                    raise SafError("écriture SAF interrompue")
                view = view[written:]
        finally:
            try:
                os.close(fd)
            except OSError:
                pass
        return {
            "path": "saf:/" + "/".join(parts),
            "bytes": len(data),
            "written": True,
            "source": "android-saf",
        }

    def delete(self, raw: str) -> dict[str, Any]:
        parts = normalize_saf_path(raw)
        if not parts:
            raise SafError("suppression SAF: fichier attendu")
        _, _, existing = self._resolve_parent(parts)
        if existing is None:
            raise SafError(f"fichier SAF introuvable: {'/'.join(parts)}")
        if existing.get("mime") == "vnd.android.document/directory":
            raise SafError("suppression de dossier SAF non autorisée")
        _, autoclass = self._android()
        DocumentsContract = autoclass("android.provider.DocumentsContract")
        try:
            DocumentsContract.deleteDocument(
                self._resolver(), self._document_uri(str(existing["id"]))
            )
        except Exception as exc:
            raise SafError(f"suppression SAF impossible: {exc}") from exc
        return {
            "path": "saf:/" + "/".join(parts),
            "deleted": True,
            "source": "android-saf",
        }

    def mkdir(self, raw: str) -> dict[str, Any]:
        parts = normalize_saf_path(raw)
        if not parts:
            raise SafError("création SAF: nom de dossier attendu")
        parent_id, name, existing = self._resolve_parent(parts)
        if existing is not None:
            if existing.get("mime") == "vnd.android.document/directory":
                return {
                    "path": "saf:/" + "/".join(parts),
                    "created": False,
                    "source": "android-saf",
                }
            raise SafError(f"un fichier existe à ce chemin: {'/'.join(parts)}")
        self._create_dir(parent_id, str(name))
        return {
            "path": "saf:/" + "/".join(parts),
            "created": True,
            "source": "android-saf",
        }

    def _open_fd(self, uri, mode: str) -> int:
        try:
            pfd = self._resolver().openFileDescriptor(uri, mode)
        except Exception as exc:
            raise SafError(f"ouverture SAF impossible: {exc}") from exc
        if pfd is None:
            raise SafError("ouverture SAF refusée")
        try:
            return int(pfd.detachFd())
        finally:
            try:
                pfd.close()
            except Exception:
                pass
