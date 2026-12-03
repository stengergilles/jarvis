#!/usr/bin/env python3
"""Faits vérifiés ou sourcés, avec provenance et expiration.

Le magasin est volontairement petit et déterministe. Il ne remplace pas la
mémoire composite : il conserve uniquement des valeurs factuelles atomiques
(par exemple ``capital(country=France) = Paris``) et leur provenance. Une
réponse LLM n'y entre jamais directement.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

from .text import clean_subject, normalize_text

_SCHEMA = """
CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    predicate TEXT NOT NULL,
    subject TEXT NOT NULL,
    subject_key TEXT NOT NULL,
    args_json TEXT NOT NULL DEFAULT '{}',
    value TEXT NOT NULL,
    answer TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL DEFAULT 0.0,
    status TEXT NOT NULL DEFAULT 'unverified',
    expires_at TEXT NOT NULL DEFAULT '',
    verified_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(predicate, subject_key, args_json)
);
CREATE INDEX IF NOT EXISTS idx_facts_subject
    ON facts(predicate, subject_key);
CREATE INDEX IF NOT EXISTS idx_facts_status
    ON facts(status);
CREATE TABLE IF NOT EXISTS fact_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fact_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
"""

_STATUSES = {"verified", "sourced", "unverified", "disputed", "stale"}
_TRUSTED_STATUSES = {"verified", "sourced"}
_DEFAULT_TTL_SECONDS = {
    "capital": 365 * 24 * 3600,
}
_FALLBACK_TTL_SECONDS = 7 * 24 * 3600


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _now_dt() -> datetime:
    return datetime.now().astimezone()


def _expires_at(ttl_seconds: int) -> str:
    if ttl_seconds <= 0:
        return ""
    return (_now_dt() + timedelta(seconds=ttl_seconds)).isoformat(
        timespec="seconds"
    )


def _is_fresh(expires_at: str, *, now: datetime | None = None) -> bool:
    raw = str(expires_at or "").strip()
    if not raw:
        return True
    try:
        expires = datetime.fromisoformat(raw)
    except ValueError:
        return False
    if expires.tzinfo is None:
        expires = expires.astimezone()
    return expires > (now or _now_dt())


def _canonical_args(args: dict[str, Any] | None) -> str:
    payload = args if isinstance(args, dict) else {}
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _subject_key(subject: str) -> str:
    return clean_subject(subject) or normalize_text(subject)


def _load_json(raw: Any) -> dict[str, Any]:
    try:
        payload = json.loads(str(raw or "{}"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


class FactStore:
    """Stockage SQLite local de faits atomiques.

    Le fichier est créé à la première lecture/écriture. Cela permet de
    construire l'outil ``knowledge`` au démarrage sans effet de bord.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        enabled: bool = True,
        ttl_seconds: dict[str, int] | None = None,
    ) -> None:
        self.path = str(path)
        self.enabled = bool(enabled)
        self._ttl = dict(_DEFAULT_TTL_SECONDS)
        if ttl_seconds:
            self._ttl.update(
                {str(key): int(value) for key, value in ttl_seconds.items()}
            )
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None

    # ------------------------------------------------------------------
    # Cycle de vie
    # ------------------------------------------------------------------
    def initialize(self) -> None:
        if not self.enabled:
            return
        with self._lock:
            if self._conn is not None:
                return
            if self.path != ":memory:":
                Path(self.path).expanduser().parent.mkdir(
                    parents=True, exist_ok=True
                )
            conn = sqlite3.connect(
                self.path if self.path == ":memory:" else str(Path(self.path).expanduser()),
                timeout=5.0,
                check_same_thread=False,
            )
            conn.row_factory = sqlite3.Row
            try:
                conn.execute("PRAGMA busy_timeout=3000")
                conn.execute("PRAGMA journal_mode=WAL")
            except sqlite3.DatabaseError:
                pass
            conn.executescript(_SCHEMA)
            conn.commit()
            self._conn = conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None

    def _connection(self) -> sqlite3.Connection:
        if not self.enabled:
            raise RuntimeError("magasin de faits désactivé")
        if self._conn is None:
            self.initialize()
        assert self._conn is not None
        return self._conn

    # ------------------------------------------------------------------
    # Lecture / écriture
    # ------------------------------------------------------------------
    def get(
        self,
        predicate: str,
        subject: str,
        *,
        args: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Retourne un fait, même expiré, avec un champ ``fresh``.

        Un fait expiré est marqué ``stale`` en base mais reste lisible pour
        l'audit. Les appelants ne doivent l'utiliser que si ``fresh`` est vrai
        et si son statut est ``verified`` ou ``sourced``.
        """
        if not self.enabled:
            return None
        pred = str(predicate or "").strip().lower()
        key = _subject_key(subject)
        if not pred or not key:
            return None
        args_json = _canonical_args(args)
        with self._lock:
            conn = self._connection()
            row = conn.execute(
                "SELECT * FROM facts WHERE predicate = ? "
                "AND subject_key = ? AND args_json = ?",
                (pred, key, args_json),
            ).fetchone()
            if row is None:
                return None
            payload = dict(row)
            payload["args"] = _load_json(payload.get("args_json"))
            payload["fresh"] = _is_fresh(str(payload.get("expires_at") or ""))
            if not payload["fresh"] and payload.get("status") != "stale":
                conn.execute(
                    "UPDATE facts SET status = 'stale', updated_at = ? "
                    "WHERE id = ?",
                    (_now(), int(payload["id"])),
                )
                conn.commit()
                payload["status"] = "stale"
            return payload

    def put(
        self,
        predicate: str,
        subject: str,
        value: str,
        *,
        answer: str = "",
        args: dict[str, Any] | None = None,
        source: str = "",
        source_url: str = "",
        confidence: float = 0.0,
        status: str = "unverified",
        ttl_seconds: int | None = None,
    ) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        pred = str(predicate or "").strip().lower()
        subject_text = str(subject or "").strip()
        key = _subject_key(subject_text)
        value_text = str(value or "").strip()
        if not pred or not key or not value_text:
            return None
        fact_status = str(status or "unverified").strip().lower()
        if fact_status not in _STATUSES:
            fact_status = "unverified"
        if ttl_seconds is None:
            ttl = int(self._ttl.get(pred, _FALLBACK_TTL_SECONDS))
        else:
            ttl = int(ttl_seconds)
        expires = _expires_at(ttl)
        now = _now()
        verified_at = now if fact_status == "verified" else ""
        args_json = _canonical_args(args)
        answer_text = str(answer or "").strip() or value_text
        with self._lock:
            conn = self._connection()
            conn.execute(
                """
                INSERT INTO facts (
                    predicate, subject, subject_key, args_json, value, answer,
                    source, source_url, confidence, status, expires_at,
                    verified_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(predicate, subject_key, args_json) DO UPDATE SET
                    subject = excluded.subject,
                    value = excluded.value,
                    answer = excluded.answer,
                    source = excluded.source,
                    source_url = excluded.source_url,
                    confidence = excluded.confidence,
                    status = excluded.status,
                    expires_at = excluded.expires_at,
                    verified_at = CASE
                        WHEN excluded.verified_at != '' THEN excluded.verified_at
                        ELSE facts.verified_at
                    END,
                    updated_at = excluded.updated_at
                """,
                (
                    pred,
                    subject_text,
                    key,
                    args_json,
                    value_text,
                    answer_text,
                    str(source or "").strip(),
                    str(source_url or "").strip(),
                    float(confidence or 0.0),
                    fact_status,
                    expires,
                    verified_at,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM facts WHERE predicate = ? "
                "AND subject_key = ? AND args_json = ?",
                (pred, key, args_json),
            ).fetchone()
            if row is not None:
                self._audit_locked(
                    conn,
                    int(row["id"]),
                    "put",
                    {
                        "status": fact_status,
                        "source": str(source or ""),
                        "ttl_seconds": ttl,
                    },
                )
            conn.commit()
        return self.get(pred, subject_text, args=args)

    def lookup(
        self,
        predicate: str,
        subject: str,
        *,
        args: dict[str, Any] | None = None,
        trusted_only: bool = True,
    ) -> dict[str, Any] | None:
        row = self.get(predicate, subject, args=args)
        if row is None:
            return None
        if trusted_only and str(row.get("status") or "") not in _TRUSTED_STATUSES:
            return None
        if trusted_only and not row.get("fresh"):
            return None
        return row

    def lookup_many(
        self,
        predicate: str,
        subjects: Iterable[str],
        *,
        args: dict[str, Any] | None = None,
        trusted_only: bool = True,
    ) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        for subject in subjects:
            text = str(subject or "").strip()
            if not text:
                continue
            row = self.lookup(
                predicate, text, args=args, trusted_only=trusted_only
            )
            if row is not None:
                result[text] = row
        return result

    def verify(self, fact_id: int) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        with self._lock:
            conn = self._connection()
            row = conn.execute(
                "SELECT * FROM facts WHERE id = ?", (int(fact_id),)
            ).fetchone()
            if row is None:
                return None
            now = _now()
            predicate = str(row["predicate"] or "")
            ttl = int(self._ttl.get(predicate, _FALLBACK_TTL_SECONDS))
            conn.execute(
                "UPDATE facts SET status = 'verified', verified_at = ?, "
                "expires_at = ?, updated_at = ? WHERE id = ?",
                (now, _expires_at(ttl), now, int(fact_id)),
            )
            self._audit_locked(conn, int(fact_id), "verify", {})
            conn.commit()
        return self.get_by_id(int(fact_id))

    def delete(self, fact_id: int) -> bool:
        if not self.enabled:
            return False
        with self._lock:
            conn = self._connection()
            row = conn.execute(
                "SELECT id FROM facts WHERE id = ?", (int(fact_id),)
            ).fetchone()
            if row is None:
                return False
            conn.execute("DELETE FROM facts WHERE id = ?", (int(fact_id),))
            self._audit_locked(conn, int(fact_id), "delete", {})
            conn.commit()
        return True

    def clear(self) -> int:
        if not self.enabled:
            return 0
        with self._lock:
            conn = self._connection()
            count = int(
                conn.execute("SELECT COUNT(*) FROM facts").fetchone()[0]
            )
            conn.execute("DELETE FROM facts")
            conn.execute("DELETE FROM fact_audit")
            conn.commit()
        return count

    def get_by_id(self, fact_id: int) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        with self._lock:
            row = self._connection().execute(
                "SELECT * FROM facts WHERE id = ?", (int(fact_id),)
            ).fetchone()
        if row is None:
            return None
        payload = dict(row)
        payload["args"] = _load_json(payload.get("args_json"))
        payload["fresh"] = _is_fresh(str(payload.get("expires_at") or ""))
        return payload

    def list(self, *, limit: int = 50) -> list[dict[str, Any]]:
        if not self.enabled:
            return []
        with self._lock:
            rows = self._connection().execute(
                "SELECT * FROM facts ORDER BY updated_at DESC, id DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            payload = dict(row)
            payload["args"] = _load_json(payload.get("args_json"))
            payload["fresh"] = _is_fresh(str(payload.get("expires_at") or ""))
            result.append(payload)
        return result

    def status(self) -> dict[str, Any]:
        if not self.enabled:
            return {
                "enabled": False,
                "path": self.path,
                "facts": 0,
                "verified": 0,
                "sourced": 0,
                "unverified": 0,
                "disputed": 0,
                "stale": 0,
            }
        with self._lock:
            conn = self._connection()
            counts = {
                str(row["status"]): int(row["count"])
                for row in conn.execute(
                    "SELECT status, COUNT(*) AS count FROM facts GROUP BY status"
                )
            }
            total = sum(counts.values())
        return {
            "enabled": True,
            "path": self.path,
            "facts": total,
            "verified": counts.get("verified", 0),
            "sourced": counts.get("sourced", 0),
            "unverified": counts.get("unverified", 0),
            "disputed": counts.get("disputed", 0),
            "stale": counts.get("stale", 0),
        }

    def _audit_locked(
        self,
        conn: sqlite3.Connection,
        fact_id: int,
        action: str,
        payload: dict[str, Any],
    ) -> None:
        conn.execute(
            "INSERT INTO fact_audit (fact_id, action, payload, created_at) "
            "VALUES (?, ?, ?, ?)",
            (
                int(fact_id),
                str(action),
                json.dumps(payload, ensure_ascii=False, sort_keys=True),
                _now(),
            ),
        )
