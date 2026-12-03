from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable


class PersonalCacheError(RuntimeError):
    """Erreur du cache local des données personnelles."""


_SCHEMA = """
CREATE TABLE IF NOT EXISTS contacts (
    id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    numbers_json TEXT NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY,
    calendar_id TEXT,
    title TEXT,
    start_ms INTEGER,
    end_ms INTEGER,
    all_day INTEGER NOT NULL DEFAULT 0,
    location TEXT,
    description TEXT,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS sms (
    id TEXT PRIMARY KEY,
    address TEXT,
    body TEXT,
    date_ms INTEGER,
    type INTEGER,
    read INTEGER NOT NULL DEFAULT 0,
    thread_id TEXT,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS sync_state (
    source TEXT PRIMARY KEY,
    last_sync_ms INTEGER NOT NULL,
    last_cursor TEXT
);

CREATE INDEX IF NOT EXISTS contacts_display_name
    ON contacts(display_name COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS events_start_ms ON events(start_ms);
CREATE INDEX IF NOT EXISTS events_end_ms ON events(end_ms);
CREATE INDEX IF NOT EXISTS sms_date_ms ON sms(date_ms DESC);
CREATE INDEX IF NOT EXISTS sms_address ON sms(address);
CREATE INDEX IF NOT EXISTS sms_thread_id ON sms(thread_id);
"""


def _now_ms() -> int:
    return int(time.time() * 1000)


def _int_or_none(value: Any) -> int | None:
    try:
        text = str(value).strip()
        return int(text) if text else None
    except (TypeError, ValueError):
        return None


def _int_or_zero(value: Any) -> int:
    parsed = _int_or_none(value)
    return parsed if parsed is not None else 0


def _bool_int(value: Any) -> int:
    return 1 if str(value).strip().lower() in {"1", "true", "yes", "oui"} else 0


def _text_or_none(value: Any) -> str | None:
    text = str(value or "").strip()
    return text or None


class PersonalCache:
    """Index SQLite en lecture seule pour contacts, agenda et SMS.

    Le provider Android reste la source de vérité. Ce cache est un instantané
    local destiné aux lectures rapides et hors ligne ; les écritures ne sont
    jamais propagées vers le provider.
    """

    enabled: bool = True

    def __init__(self, path: str | Path, *, enabled: bool = True) -> None:
        self.path = Path(path).expanduser()
        self.enabled = bool(enabled)
        self._lock = threading.RLock()
        self._initialized = False

    # ------------------------------------------------------------------
    # Connexion et schéma
    # ------------------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.path), timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.DatabaseError:
            # Certains systèmes de fichiers Android ne supportent pas WAL ;
            # le mode par défaut reste correct pour un cache mono-processus.
            pass
        return conn

    def initialize(self) -> None:
        if not self.enabled:
            return
        with self._lock:
            if self._initialized:
                return
            conn = self._connect()
            try:
                conn.executescript(_SCHEMA)
                conn.commit()
            finally:
                conn.close()
            self._initialized = True

    @property
    def exists(self) -> bool:
        return self.path.exists()

    # ------------------------------------------------------------------
    # État de synchronisation
    # ------------------------------------------------------------------
    def sync_state(self, source: str) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        self.initialize()
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT source, last_sync_ms, last_cursor FROM sync_state "
                "WHERE source = ?",
                (source,),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        return {
            "source": str(row["source"]),
            "last_sync_ms": int(row["last_sync_ms"]),
            "last_cursor": row["last_cursor"],
        }

    def has_source(self, source: str) -> bool:
        return self.sync_state(source) is not None

    def is_fresh(self, source: str, ttl_seconds: int) -> bool:
        if not self.enabled or ttl_seconds <= 0:
            return False
        state = self.sync_state(source)
        if state is None:
            return False
        age_ms = _now_ms() - int(state["last_sync_ms"])
        return 0 <= age_ms <= int(ttl_seconds) * 1000

    def sync_states(self) -> dict[str, dict[str, Any]]:
        if not self.enabled:
            return {}
        self.initialize()
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT source, last_sync_ms, last_cursor FROM sync_state"
            ).fetchall()
        finally:
            conn.close()
        return {
            str(row["source"]): {
                "last_sync_ms": int(row["last_sync_ms"]),
                "last_cursor": row["last_cursor"],
            }
            for row in rows
        }

    # ------------------------------------------------------------------
    # Import atomique des instantanés provider
    # ------------------------------------------------------------------
    def replace_source(
        self,
        source: str,
        rows: Iterable[dict[str, Any]],
        *,
        synced_at_ms: int | None = None,
    ) -> int:
        """Remplace en une transaction l'instantané d'une source.

        Une erreur annule la transaction : l'ancien cache reste intact et
        `sync_state` n'est pas avancé.
        """
        if not self.enabled:
            return 0
        normalized = list(rows)
        if source == "contacts":
            records = self._contact_records(normalized)
        elif source == "events":
            records = self._event_records(normalized)
        elif source == "sms":
            records = self._sms_records(normalized)
        else:
            raise PersonalCacheError(f"source inconnue: {source}")

        self.initialize()
        synced_at = _now_ms() if synced_at_ms is None else int(synced_at_ms)
        table = {"contacts": "contacts", "events": "events", "sms": "sms"}[source]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                if records:
                    ids = [record[0] for record in records]
                    placeholders = ",".join("?" for _ in ids)
                    conn.execute(
                        f"DELETE FROM {table} WHERE id NOT IN ({placeholders})",
                        ids,
                    )
                else:
                    conn.execute(f"DELETE FROM {table}")

                if source == "contacts":
                    conn.executemany(
                        "INSERT INTO contacts(id, display_name, numbers_json, updated_at) "
                        "VALUES(?, ?, ?, ?) "
                        "ON CONFLICT(id) DO UPDATE SET "
                        "display_name = excluded.display_name, "
                        "numbers_json = excluded.numbers_json, "
                        "updated_at = excluded.updated_at",
                        records,
                    )
                elif source == "events":
                    conn.executemany(
                        "INSERT INTO events(id, calendar_id, title, start_ms, end_ms, "
                        "all_day, location, description, updated_at) "
                        "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?) "
                        "ON CONFLICT(id) DO UPDATE SET "
                        "calendar_id = excluded.calendar_id, "
                        "title = excluded.title, start_ms = excluded.start_ms, "
                        "end_ms = excluded.end_ms, all_day = excluded.all_day, "
                        "location = excluded.location, "
                        "description = excluded.description, "
                        "updated_at = excluded.updated_at",
                        records,
                    )
                else:
                    conn.executemany(
                        "INSERT INTO sms(id, address, body, date_ms, type, read, "
                        "thread_id, updated_at) "
                        "VALUES(?, ?, ?, ?, ?, ?, ?, ?) "
                        "ON CONFLICT(id) DO UPDATE SET "
                        "address = excluded.address, body = excluded.body, "
                        "date_ms = excluded.date_ms, type = excluded.type, "
                        "read = excluded.read, thread_id = excluded.thread_id, "
                        "updated_at = excluded.updated_at",
                        records,
                    )

                conn.execute(
                    "INSERT INTO sync_state(source, last_sync_ms, last_cursor) "
                    "VALUES(?, ?, NULL) "
                    "ON CONFLICT(source) DO UPDATE SET "
                    "last_sync_ms = excluded.last_sync_ms, last_cursor = NULL",
                    (source, synced_at),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
        return len(records)

    @staticmethod
    def _contact_records(rows: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
        grouped: dict[str, dict[str, Any]] = {}
        for row in rows:
            contact_id = str(
                row.get("contact_id") or row.get("display_name") or ""
            ).strip()
            if not contact_id:
                continue
            name = str(row.get("display_name") or "").strip() or "(sans nom)"
            entry = grouped.setdefault(contact_id, {"name": name, "numbers": []})
            number = str(row.get("number") or "").strip()
            if not number:
                continue
            type_code = str(row.get("type") or "").strip()
            normalized = {
                "number": number,
                "type": type_code,
                "label": str(row.get("label") or "").strip(),
            }
            if normalized not in entry["numbers"]:
                entry["numbers"].append(normalized)
        now = _now_ms()
        return [
            (
                contact_id,
                entry["name"],
                json.dumps(entry["numbers"], ensure_ascii=False),
                now,
            )
            for contact_id, entry in grouped.items()
        ]

    @staticmethod
    def _event_records(rows: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
        now = _now_ms()
        records: list[tuple[Any, ...]] = []
        seen: set[str] = set()
        for row in rows:
            event_id = str(row.get("event_id") or row.get("id") or "").strip()
            if not event_id or event_id in seen:
                continue
            seen.add(event_id)
            records.append(
                (
                    event_id,
                    _text_or_none(row.get("calendar_id")),
                    str(row.get("title") or "").strip() or None,
                    _int_or_none(row.get("start")),
                    _int_or_none(row.get("end")),
                    _bool_int(row.get("all_day")),
                    _text_or_none(row.get("location")),
                    _text_or_none(row.get("description")),
                    now,
                )
            )
        return records

    @staticmethod
    def _sms_records(rows: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
        now = _now_ms()
        records: list[tuple[Any, ...]] = []
        seen: set[str] = set()
        for row in rows:
            sms_id = str(row.get("id") or "").strip()
            if not sms_id or sms_id in seen:
                continue
            seen.add(sms_id)
            records.append(
                (
                    sms_id,
                    _text_or_none(row.get("address")),
                    str(row.get("body") or ""),
                    _int_or_none(row.get("date")),
                    _int_or_none(row.get("type")),
                    _bool_int(row.get("read")),
                    _text_or_none(row.get("thread_id")),
                    now,
                )
            )
        return records

    # ------------------------------------------------------------------
    # Lectures pour les outils
    # ------------------------------------------------------------------
    def contacts_rows(self) -> list[dict[str, Any]]:
        if not self.enabled:
            return []
        self.initialize()
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT id, display_name, numbers_json FROM contacts "
                "ORDER BY display_name COLLATE NOCASE"
            ).fetchall()
        finally:
            conn.close()
        result: list[dict[str, Any]] = []
        for row in rows:
            try:
                numbers = json.loads(row["numbers_json"] or "[]")
            except (TypeError, ValueError):
                numbers = []
            if not isinstance(numbers, list) or not numbers:
                result.append(
                    {
                        "contact_id": str(row["id"]),
                        "display_name": str(row["display_name"]),
                        "number": None,
                        "type": None,
                        "label": None,
                    }
                )
                continue
            for item in numbers:
                if not isinstance(item, dict):
                    continue
                result.append(
                    {
                        "contact_id": str(row["id"]),
                        "display_name": str(row["display_name"]),
                        "number": item.get("number"),
                        "type": item.get("type"),
                        "label": item.get("label"),
                    }
                )
        return result

    def events_rows(
        self,
        *,
        start_ms: int | None = None,
        end_ms: int | None = None,
    ) -> list[dict[str, Any]]:
        if not self.enabled:
            return []
        self.initialize()
        clauses: list[str] = []
        params: list[Any] = []
        if start_ms is not None:
            clauses.append("start_ms >= ?")
            params.append(int(start_ms))
        if end_ms is not None:
            clauses.append("start_ms < ?")
            params.append(int(end_ms))
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT id, calendar_id, title, start_ms, end_ms, all_day, "
                f"location, description FROM events{where} "
                "ORDER BY start_ms ASC",
                params,
            ).fetchall()
        finally:
            conn.close()
        return [
            {
                "event_id": str(row["id"]),
                "calendar_id": row["calendar_id"],
                "title": row["title"],
                "start": str(row["start_ms"]) if row["start_ms"] is not None else None,
                "end": str(row["end_ms"]) if row["end_ms"] is not None else None,
                "all_day": str(row["all_day"]),
                "location": row["location"],
                "description": row["description"],
            }
            for row in rows
        ]

    def sms_rows(
        self,
        *,
        since_ms: int | None = None,
        box_type: int | None = None,
    ) -> list[dict[str, Any]]:
        if not self.enabled:
            return []
        self.initialize()
        clauses: list[str] = []
        params: list[Any] = []
        if since_ms is not None:
            clauses.append("date_ms >= ?")
            params.append(int(since_ms))
        if box_type is not None:
            clauses.append("type = ?")
            params.append(int(box_type))
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT id, address, body, date_ms, type, read, thread_id "
                f"FROM sms{where} ORDER BY date_ms DESC",
                params,
            ).fetchall()
        finally:
            conn.close()
        return [
            {
                "id": str(row["id"]),
                "address": row["address"],
                "body": row["body"],
                "date": str(row["date_ms"]) if row["date_ms"] is not None else None,
                "type": str(row["type"]) if row["type"] is not None else None,
                "read": str(row["read"]),
                "thread_id": row["thread_id"],
            }
            for row in rows
        ]

    # ------------------------------------------------------------------
    # Maintenance
    # ------------------------------------------------------------------
    def stats(self) -> dict[str, Any]:
        if not self.enabled:
            return {"enabled": False, "path": str(self.path)}
        self.initialize()
        conn = self._connect()
        try:
            counts = {
                table: int(
                    conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                )
                for table in ("contacts", "events", "sms")
            }
        finally:
            conn.close()
        return {
            "enabled": True,
            "path": str(self.path),
            "counts": counts,
            "sources": self.sync_states(),
        }

    def purge_sms(self, retention_days: int, *, now_ms: int | None = None) -> int:
        if not self.enabled or retention_days <= 0:
            return 0
        self.initialize()
        cutoff = (_now_ms() if now_ms is None else int(now_ms)) - (
            int(retention_days) * 24 * 60 * 60 * 1000
        )
        with self._lock:
            conn = self._connect()
            try:
                cursor = conn.execute("DELETE FROM sms WHERE date_ms < ?", (cutoff,))
                conn.commit()
                return int(cursor.rowcount or 0)
            finally:
                conn.close()

    def clear(self) -> None:
        if not self.enabled:
            return
        self.initialize()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                for table in ("contacts", "events", "sms", "sync_state"):
                    conn.execute(f"DELETE FROM {table}")
                conn.commit()
            finally:
                conn.close()


class PersonalDataSync:
    """Synchronise les ContentProviders Android vers `PersonalCache`."""

    _SOURCES = {
        "contacts": ("android.permission.READ_CONTACTS", "DISPLAY_NAME ASC"),
        "events": ("android.permission.READ_CALENDAR", "DTSTART ASC"),
        "sms": ("android.permission.READ_SMS", "DATE DESC"),
    }

    def __init__(self, cfg: Any, cache: PersonalCache, backend: Any) -> None:
        self.cfg = cfg
        self.cache = cache
        self.backend = backend
        self._lock = threading.Lock()
        self.last_result: dict[str, Any] | None = None

    @property
    def enabled(self) -> bool:
        return bool(getattr(self.cfg, "personal_cache_enabled", False)) and bool(
            getattr(self.cache, "enabled", False)
        )

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "path": str(getattr(self.cache, "path", "")),
            "sources": self.cache.sync_states() if self.enabled else {},
            "last_result": self.last_result,
        }

    def sync_all(self) -> dict[str, Any]:
        if not self.enabled:
            return {"ok": False, "enabled": False, "error": "cache désactivé"}
        with self._lock:
            results: dict[str, Any] = {}
            for source, (permission, order) in self._SOURCES.items():
                results[source] = self._sync_one(source, permission, order)
            if getattr(self.cfg, "personal_cache_retention_days", 0):
                try:
                    removed = self.cache.purge_sms(
                        int(getattr(self.cfg, "personal_cache_retention_days", 0))
                    )
                    if removed:
                        results.setdefault("retention", {})["sms_removed"] = removed
                except Exception as exc:
                    results.setdefault("retention", {})["error"] = str(exc)
            ok = all(
                bool(item.get("ok"))
                for item in results.values()
                if isinstance(item, dict) and "ok" in item
            )
            self.last_result = {
                "ok": ok,
                "sources": results,
                "synced_at_ms": _now_ms(),
            }
            return self.last_result

    def _sync_one(self, source: str, permission: str, order: str) -> dict[str, Any]:
        try:
            granted = self.backend.permission_granted(permission)
        except Exception as exc:
            return {"ok": False, "error": f"permission: {exc}"}
        if not granted:
            return {"ok": False, "error": f"permission Android manquante: {permission}"}
        try:
            rows = self.backend.query(source, selection=None, sort_order=order)
            count = self.cache.replace_source(source, rows)
            return {"ok": True, "rows": count, "provider_rows": len(rows)}
        except Exception as exc:
            return {
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
            }
