#!/usr/bin/env python3
"""Stockage SQLite du lexique composite et des règles apprises.

Cette couche sépare trois choses :
- la base embarquée, immuable, lue depuis ``jarvis/data/`` ;
- l'overlay local actif, stocké en SQLite ;
- les candidats et les règles composites en attente de validation.

Le matching reste déterministe. Aucun LLM n'est appelé ici.
"""

from __future__ import annotations

import copy
import json
import re
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Literal

from .composite import (
    AmbiguousPredicate,
    CompositeFrame,
    CompositeFrameError,
    CompositeFrameExtractor,
    Segment,
    bind_frame_slots,
    frame_shape,
    match_composite,
)
from .frame import get_parser, normalize
from .knowledge_templates import (
    KnowledgeTemplate,
    KnowledgeTemplateMatch,
    load_knowledge_templates,
    match_knowledge_templates,
)
from .lexicon import (
    ClauseAnalysis,
    Construction,
    ConstructionMatch,
    LexiconStore,
    PredicateRegistry,
    PredicateSpec,
)
from .text import clean_subject, normalize_text

_SCHEMA = """
CREATE TABLE IF NOT EXISTS composite_local_constructions (
    id TEXT PRIMARY KEY,
    predicate TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS composite_candidate_constructions (
    id TEXT PRIMARY KEY,
    predicate TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS composite_deprecated (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS composite_local_predicates (
    name TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS composite_candidate_predicates (
    name TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS composite_captures (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_key TEXT NOT NULL,
    request TEXT NOT NULL,
    steps TEXT NOT NULL DEFAULT '[]',
    answer TEXT NOT NULL DEFAULT '',
    answer_value TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    error TEXT NOT NULL DEFAULT '',
    rule_id INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_composite_captures_status
    ON composite_captures(status);
CREATE TABLE IF NOT EXISTS composite_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_key TEXT NOT NULL,
    status TEXT NOT NULL,
    text TEXT NOT NULL,
    frame TEXT NOT NULL,
    slot_map TEXT NOT NULL DEFAULT '{}',
    constructions TEXT NOT NULL DEFAULT '[]',
    steps TEXT NOT NULL DEFAULT '[]',
    answer TEXT NOT NULL DEFAULT '',
    answer_value TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    semantic_intent TEXT NOT NULL DEFAULT '',
    semantic_topic TEXT NOT NULL DEFAULT '',
    semantic_confidence REAL NOT NULL DEFAULT 0,
    semantic_source TEXT NOT NULL DEFAULT '',
    semantic_positives TEXT NOT NULL DEFAULT '[]',
    semantic_negatives TEXT NOT NULL DEFAULT '[]',
    hit_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_hit_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_composite_rules_status
    ON composite_rules(status);
CREATE INDEX IF NOT EXISTS idx_composite_rules_key
    ON composite_rules(rule_key);
"""


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _load_json_dict(raw: Any) -> dict[str, Any]:
    try:
        payload = json.loads(str(raw or "{}"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def _load_json_list(raw: Any) -> list[str]:
    try:
        payload = json.loads(str(raw or "[]"))
    except Exception:
        return []
    if not isinstance(payload, list):
        return []
    return [str(item) for item in payload if str(item).strip()]


def _json_dict(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False)


def _json_list(values: Iterable[str]) -> str:
    return json.dumps(list(values), ensure_ascii=False)


def _load_json_items(raw: Any) -> list[Any]:
    try:
        payload = json.loads(str(raw or "[]"))
    except Exception:
        return []
    return payload if isinstance(payload, list) else []


def _ensure_composite_columns(conn: sqlite3.Connection) -> None:
    """Ajoute les colonnes de trajectoire aux bases créées avant ce jalon."""
    columns = {
        str(row[1])
        for row in conn.execute("PRAGMA table_info(composite_rules)")
    }
    additions = {
        "steps": "TEXT NOT NULL DEFAULT '[]'",
        "answer": "TEXT NOT NULL DEFAULT ''",
        "answer_value": "TEXT NOT NULL DEFAULT ''",
        "semantic_intent": "TEXT NOT NULL DEFAULT ''",
        "semantic_topic": "TEXT NOT NULL DEFAULT ''",
        "semantic_confidence": "REAL NOT NULL DEFAULT 0",
        "semantic_source": "TEXT NOT NULL DEFAULT ''",
        "semantic_positives": "TEXT NOT NULL DEFAULT '[]'",
        "semantic_negatives": "TEXT NOT NULL DEFAULT '[]'",
    }
    for name, ddl in additions.items():
        if name not in columns:
            conn.execute(
                f"ALTER TABLE composite_rules ADD COLUMN {name} {ddl}"
            )


_STEP_SLOT_RE = re.compile(r"\$(?P<slot>\d+)")
_SEMANTIC_CACHE_LIMIT = 256


def _semantic_tokens(doc: Any) -> set[str]:
    tokens: set[str] = set()
    for token in doc:
        if token.is_stop or token.is_punct or token.is_space:
            continue
        key = normalize_text(token.lemma_ or token.text)
        if len(key) > 1:
            tokens.add(key)
    return tokens


def _semantic_score(
    query_doc: Any,
    query_tokens: set[str],
    example_doc: Any,
    example_tokens: set[str],
) -> float:
    if not query_tokens or not example_tokens:
        return 0.0
    union = query_tokens | example_tokens
    jaccard = len(query_tokens & example_tokens) / len(union) if union else 0.0
    try:
        cosine = max(0.0, float(query_doc.similarity(example_doc)))
    except Exception:
        cosine = 0.0
    return (0.55 * jaccard) + (0.45 * cosine)


def _step_slot_names(value: Any) -> set[str]:
    if isinstance(value, str):
        return set(_STEP_SLOT_RE.findall(value))
    if isinstance(value, list):
        return {
            slot
            for item in value
            for slot in _step_slot_names(item)
        }
    if isinstance(value, dict):
        return {
            slot
            for item in value.values()
            for slot in _step_slot_names(item)
        }
    return set()


def _replace_step_slots(
    value: Any,
    mapping: dict[str, str],
    literals: dict[str, str] | None = None,
) -> Any:
    """Remplace les slots par un slot du frame ou, en mode full, par sa valeur."""
    literals = literals or {}
    if isinstance(value, str):
        def replace(match: re.Match[str]) -> str:
            slot = match.group("slot")
            if slot in mapping:
                return "$" + mapping[slot]
            return literals.get(slot, match.group(0))

        return _STEP_SLOT_RE.sub(replace, value)
    if isinstance(value, list):
        return [
            _replace_step_slots(item, mapping, literals) for item in value
        ]
    if isinstance(value, dict):
        return {
            key: _replace_step_slots(item, mapping, literals)
            for key, item in value.items()
        }
    return value


def _remap_steps(
    steps: Iterable[Any],
    step_bindings: dict[str, str] | None,
    *,
    template: CompositeFrame,
    frame: CompositeFrame,
    slot_ids: set[str],
) -> tuple[CompositeStep, ...]:
    """Aligne une trajectoire observée sur les slots du frame.

    Les étapes observées utilisent des slots ``$1``. Le frame composite peut
    numéroter autrement : on traduit chaque slot par la valeur liée. En mode
    ``full``, un slot absent du frame est remplacé par sa valeur littérale au
    lieu de faire échouer la proposition.
    """
    parsed: list[CompositeStep] = []
    for payload in steps:
        if hasattr(payload, "as_dict"):
            payload = payload.as_dict()
        step = CompositeStep.from_dict(payload)
        if step is None:
            raise ValueError("étape de trajectoire invalide")
        parsed.append(step)
    if not parsed:
        return ()

    if step_bindings is not None:
        ok, frame_bindings, reason = match_composite(template, frame)
        if not ok:
            raise ValueError(
                "trajectoire non alignée avec le frame: " + reason
            )
        mapping: dict[str, str] = {}
        for old_slot, old_value in step_bindings.items():
            normalized = normalize(old_value)
            if not normalized:
                continue
            candidates = [
                new_slot
                for new_slot, new_value in frame_bindings.items()
                if normalize(new_value) == normalized
            ]
            if len(candidates) > 1:
                raise ValueError(
                    "trajectoire ambiguë pour le slot "
                    f"${old_slot}: plusieurs slots du frame partagent "
                    "la même valeur"
                )
            if candidates:
                mapping[str(old_slot)] = candidates[0]
        remapped_steps: list[CompositeStep] = []
        for step in parsed:
            used = _step_slot_names(step.args)
            missing = sorted(used - set(mapping))
            literals: dict[str, str] = {}
            for slot in missing:
                value = step_bindings.get(slot)
                if value is None or not str(value).strip():
                    raise ValueError(
                        "trajectoire non alignée: valeur absente pour "
                        + ", ".join(f"${item}" for item in missing)
                    )
                literals[slot] = str(value)
            remapped_steps.append(
                CompositeStep(
                    tool=step.tool,
                    args=_replace_step_slots(
                        step.args, mapping, literals
                    ),
                    route=step.route,
                    intent=step.intent,
                    result_status=step.result_status,
                    risk=step.risk,
                )
            )
        parsed = remapped_steps

    for step in parsed:
        unknown = sorted(_step_slot_names(step.args) - slot_ids)
        if unknown:
            raise ValueError(
                "trajectoire avec slots inconnus: "
                + ", ".join(f"${slot}" for slot in unknown)
            )
    return tuple(parsed)


def _align_construction_types(
    payload: Any, predicate: PredicateSpec | None
) -> Any:
    """Aligne un type générique du LLM sur les rôles du prédicat.

    Le modèle écrit souvent ``type: text`` par défaut. Pour un rôle déjà
    déclaré sans ``text`` (par exemple ``patient: person|phone``), le
    registre fait foi. Un type déclaré qui contient ``text`` reste
    inchangé.
    """
    if predicate is None or not isinstance(payload, dict):
        return payload
    data = copy.deepcopy(payload)
    args = data.get("args")
    if not isinstance(args, dict) or not isinstance(predicate.roles, dict):
        return data
    for role, spec in args.items():
        role_spec = predicate.roles.get(str(role))
        if not isinstance(spec, dict) or not isinstance(role_spec, dict):
            continue
        current = str(spec.get("type") or "text").strip().lower()
        declared = str(role_spec.get("type") or "").strip()
        declared_types = {
            item.strip().lower()
            for item in declared.split("|")
            if item.strip()
        }
        if current == "text" and declared_types and "text" not in declared_types:
            spec["type"] = declared
    return data


def _construction_core(construction: Construction) -> tuple[str, ...]:
    """Identité sémantique d'une construction, hors statut et exemples."""
    return (
        construction.predicate,
        construction.surface_lemma,
        construction.surface_upos,
        json.dumps(construction.args, ensure_ascii=False, sort_keys=True),
        json.dumps(
            construction.constraints, ensure_ascii=False, sort_keys=True
        ),
    )


@dataclass(frozen=True)
class CompositeStep:
    """Étape d'outil observée, avec slots ``$1`` abstraits."""

    tool: str
    args: dict[str, Any] = field(default_factory=dict)
    route: str = ""
    intent: str = ""
    result_status: str = ""
    risk: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "args": copy.deepcopy(self.args),
            "route": self.route or self.tool,
            "intent": self.intent or self.route or self.tool,
            "result_status": self.result_status,
            "risk": self.risk,
        }

    @classmethod
    def from_dict(cls, payload: Any) -> "CompositeStep | None":
        if not isinstance(payload, dict):
            return None
        tool = str(payload.get("tool") or "").strip()
        if not tool:
            return None
        args = payload.get("args")
        if not isinstance(args, dict):
            args = {}
        return cls(
            tool=tool,
            args=copy.deepcopy(args),
            route=str(payload.get("route") or "").strip(),
            intent=str(payload.get("intent") or "").strip(),
            result_status=str(payload.get("result_status") or "").strip(),
            risk=str(payload.get("risk") or "").strip(),
        )


@dataclass(frozen=True)
class CompositeRule:
    id: int
    rule_key: str
    status: Literal["candidate", "validated", "rejected"]
    text: str
    frame: CompositeFrame
    slot_map: dict[str, str] = field(default_factory=dict)
    constructions: tuple[str, ...] = ()
    steps: tuple[CompositeStep, ...] = ()
    answer: str = ""
    answer_value: str = ""
    source: str = ""
    hit_count: int = 0
    created_at: str = ""
    updated_at: str = ""
    last_hit_at: str = ""
    semantic_intent: str = ""
    semantic_topic: str = ""
    semantic_confidence: float = 0.0
    semantic_source: str = ""
    semantic_positives: tuple[str, ...] = ()
    semantic_negatives: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "rule_key": self.rule_key,
            "status": self.status,
            "text": self.text,
            "frame": self.frame.as_dict(),
            "slot_map": dict(self.slot_map),
            "constructions": list(self.constructions),
            "steps": [step.as_dict() for step in self.steps],
            "answer": self.answer,
            "answer_value": self.answer_value,
            "source": self.source,
            "hit_count": self.hit_count,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "last_hit_at": self.last_hit_at,
            "semantic_intent": self.semantic_intent,
            "semantic_topic": self.semantic_topic,
            "semantic_confidence": self.semantic_confidence,
            "semantic_source": self.semantic_source,
            "semantic_positives": list(self.semantic_positives),
            "semantic_negatives": list(self.semantic_negatives),
        }


@dataclass(frozen=True)
class CompositeCapture:
    """Tour LLM observé, capturé sans appel LLM supplémentaire.

    La préparation (proposition de constructions/prédicats) est faite plus
    tard, à la revue ou à la validation. Le tour reste inactif tant que la
    règle n'est pas validée.
    """

    id: int
    rule_key: str
    request: str
    steps: tuple[CompositeStep, ...] = ()
    answer: str = ""
    answer_value: str = ""
    source: str = ""
    status: Literal["pending", "prepared", "failed", "rejected"] = "pending"
    error: str = ""
    rule_id: int = 0
    created_at: str = ""
    updated_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "rule_key": self.rule_key,
            "request": self.request,
            "steps": [step.as_dict() for step in self.steps],
            "answer": self.answer,
            "answer_value": self.answer_value,
            "source": self.source,
            "status": self.status,
            "error": self.error,
            "rule_id": self.rule_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class CompositeProposal:
    ok: bool
    reason: str = ""
    rule: CompositeRule | None = None
    frame: CompositeFrame | None = None
    construction_ids: tuple[str, ...] = ()
    predicate_names: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class CompositeMatch:
    rule: CompositeRule
    bindings: dict[str, str] = field(default_factory=dict)
    query: CompositeFrame | None = None

    def payload(self) -> dict[str, Any]:
        return {
            "id": self.rule.id,
            "key": self.rule.rule_key,
            "bindings": dict(self.bindings),
            "text": self.rule.text,
        }


class CompositeMemory:
    """Lexique composite persistant + règles validées.

    Le fichier SQLite contient uniquement les tables ``composite_*`` et WAL
    est activé.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        enabled: bool = True,
        base_path: str | Path | None = None,
        predicates_path: str | Path | None = None,
        parser: Any | None = None,
        knowledge_templates_path: str | Path | None = None,
    ) -> None:
        self.path = str(path)
        self.enabled = bool(enabled)
        self._parser = parser
        self.knowledge_templates = load_knowledge_templates(
            knowledge_templates_path
        )
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self._semantic_cache: dict[int, tuple[tuple[str, ...], Any, list[Any], list[Any]]] = {}
        self._semantic_query_cache: dict[str, int | None] = {}
        self._base_lexicon = LexiconStore(
            base_path=base_path,
            local_path=None,
            predicates_path=predicates_path,
        )
        self.predicates = self._base_lexicon.predicates
        if self.enabled:
            self.initialize()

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
                self.path
                if self.path == ":memory:"
                else str(Path(self.path).expanduser()),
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
            _ensure_composite_columns(conn)
            conn.commit()
            self._conn = conn
            self._refresh_predicates()

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None

    def clear(self) -> int:
        """Efface l'overlay local, les candidats et les règles composites."""
        if not self.enabled:
            return 0
        with self._lock:
            conn = self._connection()
            count = int(
                conn.execute(
                    "SELECT COUNT(*) FROM composite_rules"
                ).fetchone()[0]
            )
            conn.execute("DELETE FROM composite_local_constructions")
            conn.execute("DELETE FROM composite_candidate_constructions")
            conn.execute("DELETE FROM composite_deprecated")
            conn.execute("DELETE FROM composite_local_predicates")
            conn.execute("DELETE FROM composite_candidate_predicates")
            conn.execute("DELETE FROM composite_captures")
            conn.execute("DELETE FROM composite_rules")
            conn.commit()
            self._refresh_predicates()
        return count

    def _connection(self) -> sqlite3.Connection:
        if not self.enabled:
            raise RuntimeError("mémoire composite désactivée")
        if self._conn is None:
            self.initialize()
        assert self._conn is not None
        return self._conn

    def _refresh_predicates(self) -> None:
        """Reconstruit le registre: base immuable + overlay + candidats."""
        predicates = dict(self._base_lexicon.predicates.predicates)
        if self.enabled and self._conn is not None:
            for table in (
                "composite_local_predicates",
                "composite_candidate_predicates",
            ):
                rows = self._conn.execute(
                    f"SELECT name, payload FROM {table}"
                ).fetchall()
                for row in rows:
                    name = str(row["name"])
                    if name in self._base_lexicon.predicates.predicates:
                        # La base ne peut pas être remplacée silencieusement.
                        continue
                    try:
                        payload = json.loads(str(row["payload"]))
                    except Exception:
                        continue
                    predicates[name] = PredicateSpec.from_dict(name, payload)
        self.predicates = PredicateRegistry(predicates)

    # ------------------------------------------------------------------
    # Prédicats
    # ------------------------------------------------------------------
    @staticmethod
    def _predicate_payload(payload: Any) -> PredicateSpec:
        if not isinstance(payload, dict):
            raise ValueError("prédicat invalide")
        name = str(payload.get("name") or "").strip().lower()
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,40}", name):
            raise ValueError(f"nom de prédicat invalide: {name!r}")
        kind = str(payload.get("kind") or "action").strip().lower()
        if kind not in {"action", "content", "answer", "condition"}:
            raise ValueError(f"type de prédicat invalide: {kind!r}")
        roles_raw = payload.get("roles", {})
        if roles_raw is None:
            roles_raw = {}
        if not isinstance(roles_raw, dict):
            raise ValueError(f"rôles invalides pour le prédicat {name}")
        roles: dict[str, dict[str, Any]] = {}
        for role, spec in roles_raw.items():
            role_name = str(role).strip().lower()
            if not re.fullmatch(r"[a-z][a-z0-9_]{0,40}", role_name):
                raise ValueError(
                    f"nom de rôle invalide pour {name}: {role!r}"
                )
            if not isinstance(spec, dict):
                raise ValueError(
                    f"rôle {role_name} invalide pour le prédicat {name}"
                )
            role_type = str(spec.get("type") or "text").strip()
            if not role_type:
                raise ValueError(
                    f"type absent pour {name}.{role_name}"
                )
            roles[role_name] = {
                "type": role_type,
                "required": bool(spec.get("required", True)),
            }
        return PredicateSpec(name=name, kind=kind, roles=roles)

    def add_predicate_candidate(self, payload: Any) -> str:
        """Ajoute ou met à jour un prédicat candidat, sans l'activer."""
        spec = self._predicate_payload(payload)
        base = self._base_lexicon.predicates.get(spec.name)
        if base is not None:
            if (
                base.kind == spec.kind
                and base.roles == spec.roles
            ):
                return spec.name
            raise ValueError(
                f"prédicat de base non modifiable: {spec.name}"
            )
        with self._lock:
            conn = self._connection()
            local = conn.execute(
                "SELECT payload FROM composite_local_predicates "
                "WHERE name = ?",
                (spec.name,),
            ).fetchone()
            if local is not None:
                try:
                    current = PredicateSpec.from_dict(
                        spec.name, json.loads(str(local["payload"]))
                    )
                except Exception:
                    current = None
                if current == spec:
                    return spec.name
                raise ValueError(
                    f"prédicat déjà actif: {spec.name}"
                )
            now = _now()
            conn.execute(
                "INSERT OR REPLACE INTO composite_candidate_predicates "
                "(name, payload, created_at, updated_at) "
                "VALUES (?, ?, ?, ?)",
                (
                    spec.name,
                    _json_dict(spec.as_dict()),
                    now,
                    now,
                ),
            )
            conn.commit()
            self._refresh_predicates()
        return spec.name

    def list_predicates(
        self, *, status: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        if not self.enabled:
            return []
        base = self._base_lexicon.predicates.predicates
        local: dict[str, PredicateSpec] = {}
        candidates: dict[str, PredicateSpec] = {}
        with self._lock:
            conn = self._connection()
            for table, target in (
                ("composite_local_predicates", local),
                ("composite_candidate_predicates", candidates),
            ):
                rows = conn.execute(
                    f"SELECT name, payload FROM {table}"
                ).fetchall()
                for row in rows:
                    name = str(row["name"])
                    if name in base:
                        continue
                    try:
                        target[name] = PredicateSpec.from_dict(
                            name, json.loads(str(row["payload"]))
                        )
                    except Exception:
                        continue
        entries: list[dict[str, Any]] = []
        for name, spec in base.items():
            entries.append(
                {
                    "name": name,
                    "kind": spec.kind,
                    "roles": copy.deepcopy(spec.roles),
                    "status": "base",
                }
            )
        for name, spec in local.items():
            entries.append(
                {
                    "name": name,
                    "kind": spec.kind,
                    "roles": copy.deepcopy(spec.roles),
                    "status": "active",
                }
            )
        for name, spec in candidates.items():
            entries.append(
                {
                    "name": name,
                    "kind": spec.kind,
                    "roles": copy.deepcopy(spec.roles),
                    "status": "candidate",
                }
            )
        if status:
            entries = [
                entry for entry in entries if entry["status"] == status
            ]
        return entries[: max(1, int(limit))]

    def _activate_predicates_locked(
        self,
        conn: sqlite3.Connection,
        names: Iterable[str],
        now: str,
    ) -> None:
        for name in dict.fromkeys(str(item) for item in names):
            if not name:
                continue
            row = conn.execute(
                "SELECT payload FROM composite_candidate_predicates "
                "WHERE name = ?",
                (name,),
            ).fetchone()
            if row is None:
                continue
            conn.execute(
                "INSERT OR REPLACE INTO composite_local_predicates "
                "(name, payload, created_at, updated_at) "
                "VALUES (?, ?, ?, ?)",
                (name, str(row["payload"]), now, now),
            )
            conn.execute(
                "DELETE FROM composite_candidate_predicates WHERE name = ?",
                (name,),
            )

    def _cleanup_candidate_predicates_locked(
        self, conn: sqlite3.Connection
    ) -> None:
        rows = conn.execute(
            "SELECT payload FROM composite_candidate_constructions"
        ).fetchall()
        referenced: set[str] = set()
        for row in rows:
            try:
                construction = Construction.from_dict(
                    json.loads(str(row["payload"]))
                )
            except Exception:
                continue
            referenced.add(construction.predicate)
        if not referenced:
            conn.execute("DELETE FROM composite_candidate_predicates")
            return
        placeholders = ",".join("?" for _ in referenced)
        conn.execute(
            "DELETE FROM composite_candidate_predicates "
            f"WHERE name NOT IN ({placeholders})",
            tuple(sorted(referenced)),
        )

    # ------------------------------------------------------------------
    # Lexique
    # ------------------------------------------------------------------
    def _deprecated_ids(self) -> set[str]:
        rows = self._connection().execute(
            "SELECT id FROM composite_deprecated"
        ).fetchall()
        return {str(row["id"]) for row in rows}

    def _local_constructions(self) -> dict[str, Construction]:
        rows = self._connection().execute(
            "SELECT id, payload FROM composite_local_constructions"
        ).fetchall()
        result: dict[str, Construction] = {}
        for row in rows:
            try:
                construction = Construction.from_dict(
                    json.loads(str(row["payload"])),
                    default_status="active",
                )
            except Exception:
                continue
            result[construction.id] = Construction.from_dict(
                construction.as_dict(), default_status="active"
            )
        return result

    def _candidate_constructions(self) -> dict[str, Construction]:
        rows = self._connection().execute(
            "SELECT id, payload FROM composite_candidate_constructions"
        ).fetchall()
        result: dict[str, Construction] = {}
        for row in rows:
            try:
                construction = Construction.from_dict(
                    json.loads(str(row["payload"])),
                    default_status="candidate",
                )
            except Exception:
                continue
            result[construction.id] = construction
        return result

    def active_constructions(self) -> tuple[Construction, ...]:
        deprecated = self._deprecated_ids()
        merged = {
            construction.id: construction
            for construction in self._base_lexicon.active_constructions()
            if construction.id not in deprecated
        }
        for construction_id, construction in self._local_constructions().items():
            if construction_id in deprecated:
                continue
            merged[construction_id] = construction
        return tuple(merged.values())

    def constructions(
        self, *, include_candidates: bool = False
    ) -> tuple[Construction, ...]:
        result = list(self.active_constructions())
        if include_candidates:
            active_ids = {construction.id for construction in result}
            result.extend(
                construction
                for construction_id, construction in self._candidate_constructions().items()
                if construction_id not in active_ids
            )
        return tuple(result)

    def match_clause(
        self,
        analysis: ClauseAnalysis,
        *,
        include_candidates: bool = False,
    ) -> list[ConstructionMatch]:
        matches = []
        for construction in self.constructions(
            include_candidates=include_candidates
        ):
            match = construction.matches(analysis)
            if match is not None:
                matches.append(match)
        return matches

    def add_candidate(self, payload: Any) -> str:
        construction = Construction.from_dict(
            payload, default_status="candidate"
        )
        if self.predicates.get(construction.predicate) is None:
            raise ValueError(
                f"prédicat inconnu: {construction.predicate}"
            )
        base_ids = {
            item.id for item in self._base_lexicon.active_constructions()
        }
        if construction.id in base_ids:
            raise ValueError(
                f"construction déjà dans la base: {construction.id}"
            )
        with self._lock:
            conn = self._connection()
            local = conn.execute(
                "SELECT 1 FROM composite_local_constructions WHERE id = ?",
                (construction.id,),
            ).fetchone()
            if local is not None:
                raise ValueError(
                    f"construction déjà active: {construction.id}"
                )
            now = _now()
            conn.execute(
                "INSERT OR REPLACE INTO composite_candidate_constructions "
                "(id, predicate, payload, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    construction.id,
                    construction.predicate,
                    _json_dict(construction.as_dict()),
                    now,
                    now,
                ),
            )
            conn.commit()
        return construction.id

    def reject_candidate(self, construction_id: str) -> bool:
        with self._lock:
            conn = self._connection()
            cursor = conn.execute(
                "DELETE FROM composite_candidate_constructions WHERE id = ?",
                (str(construction_id),),
            )
            self._cleanup_candidate_predicates_locked(conn)
            conn.commit()
            self._refresh_predicates()
        return bool(cursor.rowcount)

    def activate(self, construction_id: str) -> Construction | None:
        activated = self._activate_many([str(construction_id)])
        if not activated:
            return None
        return next(
            (
                construction
                for construction in self.active_constructions()
                if construction.id == str(construction_id)
            ),
            None,
        )

    def _activate_many(self, construction_ids: Iterable[str]) -> list[str]:
        unique = list(
            dict.fromkeys(
                str(item) for item in construction_ids if str(item).strip()
            )
        )
        if not unique:
            return []
        with self._lock:
            conn = self._connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                for construction_id in unique:
                    row = conn.execute(
                        "SELECT 1 FROM composite_candidate_constructions "
                        "WHERE id = ?",
                        (construction_id,),
                    ).fetchone()
                    if row is None:
                        raise ValueError(
                            f"candidat introuvable: {construction_id}"
                        )
                now = _now()
                predicate_names: list[str] = []
                for construction_id in unique:
                    row = conn.execute(
                        "SELECT predicate, payload "
                        "FROM composite_candidate_constructions WHERE id = ?",
                        (construction_id,),
                    ).fetchone()
                    assert row is not None
                    predicate_names.append(str(row["predicate"]))
                self._activate_predicates_locked(
                    conn, predicate_names, now
                )
                for construction_id in unique:
                    row = conn.execute(
                        "SELECT predicate, payload "
                        "FROM composite_candidate_constructions WHERE id = ?",
                        (construction_id,),
                    ).fetchone()
                    assert row is not None
                    conn.execute(
                        "INSERT OR REPLACE INTO composite_local_constructions "
                        "(id, predicate, payload, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (
                            construction_id,
                            str(row["predicate"]),
                            str(row["payload"]),
                            now,
                            now,
                        ),
                    )
                    conn.execute(
                        "DELETE FROM composite_candidate_constructions "
                        "WHERE id = ?",
                        (construction_id,),
                    )
                    conn.execute(
                        "DELETE FROM composite_deprecated WHERE id = ?",
                        (construction_id,),
                    )
                conn.commit()
                self._refresh_predicates()
            except Exception:
                conn.rollback()
                raise
        return unique

    def deactivate(self, construction_id: str) -> bool:
        target = str(construction_id)
        with self._lock:
            active_ids = {
                construction.id for construction in self.active_constructions()
            }
            if target not in active_ids:
                return False
            conn = self._connection()
            conn.execute(
                "DELETE FROM composite_local_constructions WHERE id = ?",
                (target,),
            )
            conn.execute(
                "INSERT OR IGNORE INTO composite_deprecated "
                "(id, created_at) VALUES (?, ?)",
                (target, _now()),
            )
            conn.commit()
        return True

    # ------------------------------------------------------------------
    # Règles composites
    # ------------------------------------------------------------------
    def _row_to_rule(self, row: sqlite3.Row) -> CompositeRule | None:
        frame = CompositeFrame.from_dict(
            _load_json_dict(row["frame"])
        )
        if frame is None:
            return None
        status = str(row["status"] or "candidate")
        if status not in {"candidate", "validated", "rejected"}:
            status = "candidate"
        return CompositeRule(
            id=int(row["id"]),
            rule_key=str(row["rule_key"] or ""),
            status=status,  # type: ignore[arg-type]
            text=str(row["text"] or ""),
            frame=frame,
            slot_map={
                str(key): str(value)
                for key, value in _load_json_dict(row["slot_map"]).items()
                if str(key).strip() and str(value).strip()
            },
            constructions=tuple(_load_json_list(row["constructions"])),
            steps=tuple(
                step
                for payload in _load_json_items(row["steps"])
                if (step := CompositeStep.from_dict(payload)) is not None
            ),
            answer=str(row["answer"] or ""),
            answer_value=str(row["answer_value"] or ""),
            source=str(row["source"] or ""),
            semantic_intent=str(row["semantic_intent"] or ""),
            semantic_topic=str(row["semantic_topic"] or ""),
            semantic_confidence=float(row["semantic_confidence"] or 0.0),
            semantic_source=str(row["semantic_source"] or ""),
            semantic_positives=tuple(
                _load_json_list(row["semantic_positives"])
            ),
            semantic_negatives=tuple(
                _load_json_list(row["semantic_negatives"])
            ),
            hit_count=int(row["hit_count"] or 0),
            created_at=str(row["created_at"] or ""),
            updated_at=str(row["updated_at"] or ""),
            last_hit_at=str(row["last_hit_at"] or ""),
        )

    def get_rule(self, rule_id: int) -> CompositeRule | None:
        if not self.enabled:
            return None
        with self._lock:
            row = self._connection().execute(
                "SELECT * FROM composite_rules WHERE id = ?",
                (int(rule_id),),
            ).fetchone()
        return self._row_to_rule(row) if row is not None else None

    def list_rules(
        self,
        *,
        status: str | None = None,
        limit: int = 50,
    ) -> list[CompositeRule]:
        if not self.enabled:
            return []
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(str(status))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, int(limit)))
        with self._lock:
            rows = self._connection().execute(
                f"SELECT * FROM composite_rules {where} "
                "ORDER BY updated_at DESC, id DESC LIMIT ?",
                params,
            ).fetchall()
        result = []
        for row in rows:
            rule = self._row_to_rule(row)
            if rule is not None:
                result.append(rule)
        return result

    # ------------------------------------------------------------------
    # Captures de tours LLM (préparation différée)
    # ------------------------------------------------------------------
    def _row_to_capture(self, row: sqlite3.Row) -> CompositeCapture | None:
        try:
            steps = tuple(
                step
                for payload in _load_json_items(row["steps"])
                if (step := CompositeStep.from_dict(payload)) is not None
            )
        except Exception:
            steps = ()
        status = str(row["status"] or "pending")
        if status not in {"pending", "prepared", "failed", "rejected"}:
            status = "pending"
        return CompositeCapture(
            id=int(row["id"]),
            rule_key=str(row["rule_key"] or ""),
            request=str(row["request"] or ""),
            steps=steps,
            answer=str(row["answer"] or ""),
            answer_value=str(row["answer_value"] or ""),
            source=str(row["source"] or ""),
            status=status,  # type: ignore[arg-type]
            error=str(row["error"] or ""),
            rule_id=int(row["rule_id"] or 0),
            created_at=str(row["created_at"] or ""),
            updated_at=str(row["updated_at"] or ""),
        )

    def capture_turn(
        self,
        request: str,
        *,
        steps: Iterable[Any] = (),
        answer: str = "",
        answer_value: str = "",
        source: str = "llm",
    ) -> CompositeCapture | None:
        """Capture un tour LLM sans appeler le LLM.

        La proposition de constructions/prédicats est différée à la revue
        ou à la validation. Aucun tour capturé n'est actif.
        """
        if not self.enabled:
            return None
        raw = str(request or "").strip()
        rule_key = normalize(raw) or raw.lower()
        if not raw or not rule_key:
            return None
        parsed_steps: list[CompositeStep] = []
        for payload in steps:
            if hasattr(payload, "as_dict"):
                payload = payload.as_dict()
            step = CompositeStep.from_dict(payload)
            if step is not None:
                parsed_steps.append(step)
        with self._lock:
            conn = self._connection()
            validated = conn.execute(
                "SELECT 1 FROM composite_rules WHERE rule_key = ? "
                "AND status = 'validated' LIMIT 1",
                (rule_key,),
            ).fetchone()
            if validated is not None:
                return None
            existing = conn.execute(
                "SELECT * FROM composite_captures WHERE rule_key = ? "
                "AND status IN ('pending', 'failed') "
                "ORDER BY id DESC LIMIT 1",
                (rule_key,),
            ).fetchone()
            now = _now()
            if existing is not None:
                conn.execute(
                    "UPDATE composite_captures SET request = ?, "
                    "steps = ?, answer = ?, "
                    "answer_value = ?, source = ?, status = 'pending', "
                    "error = '', rule_id = 0, updated_at = ? WHERE id = ?",
                    (
                        raw,
                        json.dumps(
                            [step.as_dict() for step in parsed_steps],
                            ensure_ascii=False,
                        ),
                        str(answer or ""),
                        str(answer_value or ""),
                        str(source or ""),
                        now,
                        int(existing["id"]),
                    ),
                )
                conn.commit()
                return self.get_capture(int(existing["id"]))
            prepared = conn.execute(
                "SELECT * FROM composite_captures WHERE rule_key = ? "
                "AND status = 'prepared' ORDER BY id DESC LIMIT 1",
                (rule_key,),
            ).fetchone()
            if prepared is not None:
                linked = conn.execute(
                    "SELECT status FROM composite_rules WHERE id = ?",
                    (int(prepared["rule_id"] or 0),),
                ).fetchone()
                if linked is not None and str(linked["status"]) in (
                    "candidate",
                    "validated",
                ):
                    return self.get_capture(int(prepared["id"]))

                # La règle liée a été rejetée/révoquée : la capture ne doit
                # pas bloquer une nouvelle observation du même tour.
                conn.execute(
                    "UPDATE composite_captures SET status = 'rejected', "
                    "error = '', updated_at = ? WHERE id = ?",
                    (now, int(prepared["id"])),
                )
                conn.commit()
            cursor = conn.execute(
                "INSERT INTO composite_captures ("
                "rule_key, request, steps, answer, "
                "answer_value, source, status, error, rule_id, "
                "created_at, updated_at"
                ") VALUES (?, ?, ?, ?, ?, ?, 'pending', '', 0, ?, ?)",
                (
                    rule_key,
                    raw,
                    json.dumps(
                        [step.as_dict() for step in parsed_steps],
                        ensure_ascii=False,
                    ),
                    str(answer or ""),
                    str(answer_value or ""),
                    str(source or ""),
                    now,
                    now,
                ),
            )
            conn.commit()
            capture_id = int(cursor.lastrowid or 0)
        return self.get_capture(capture_id)

    def get_capture(self, capture_id: int) -> CompositeCapture | None:
        if not self.enabled:
            return None
        with self._lock:
            row = self._connection().execute(
                "SELECT * FROM composite_captures WHERE id = ?",
                (int(capture_id),),
            ).fetchone()
        return self._row_to_capture(row) if row is not None else None

    def list_captures(
        self,
        *,
        status: str | None = None,
        limit: int = 50,
    ) -> list[CompositeCapture]:
        if not self.enabled:
            return []
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(str(status))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, int(limit)))
        with self._lock:
            rows = self._connection().execute(
                f"SELECT * FROM composite_captures {where} "
                "ORDER BY updated_at DESC, id DESC LIMIT ?",
                params,
            ).fetchall()
        return [
            capture
            for row in rows
            if (capture := self._row_to_capture(row)) is not None
        ]

    def mark_capture_prepared(
        self, capture_id: int, rule_id: int
    ) -> CompositeCapture | None:
        with self._lock:
            conn = self._connection()
            conn.execute(
                "UPDATE composite_captures SET status = 'prepared', "
                "rule_id = ?, error = '', updated_at = ? WHERE id = ?",
                (int(rule_id), _now(), int(capture_id)),
            )
            conn.commit()
        return self.get_capture(int(capture_id))

    def mark_capture_failed(
        self, capture_id: int, error: str
    ) -> CompositeCapture | None:
        with self._lock:
            conn = self._connection()
            conn.execute(
                "UPDATE composite_captures SET status = 'failed', "
                "error = ?, updated_at = ? WHERE id = ?",
                (str(error or ""), _now(), int(capture_id)),
            )
            conn.commit()
        return self.get_capture(int(capture_id))

    def reject_capture(self, capture_id: int) -> CompositeCapture | None:
        with self._lock:
            conn = self._connection()
            conn.execute(
                "UPDATE composite_captures SET status = 'rejected', "
                "error = '', updated_at = ? WHERE id = ?",
                (_now(), int(capture_id)),
            )
            conn.commit()
        return self.get_capture(int(capture_id))

    def status(self) -> dict[str, Any]:
        if not self.enabled:
            return {
                "enabled": False,
                "path": self.path,
                "active": 0,
                "base_constructions": 0,
                "local_constructions": 0,
                "candidate_constructions": 0,
                "deprecated_constructions": 0,
                "predicates": len(self.predicates.predicates),
                "predicates_base": len(
                    self._base_lexicon.predicates.predicates
                ),
                "predicates_local": 0,
                "predicates_candidates": 0,
                "captures_pending": 0,
                "rules": 0,
                "candidates": 0,
                "validated": 0,
                "executable": 0,
                "rejected": 0,
                "knowledge_templates": len(self.knowledge_templates),
            }
        with self._lock:
            conn = self._connection()
            local = int(
                conn.execute(
                    "SELECT COUNT(*) FROM composite_local_constructions"
                ).fetchone()[0]
            )
            candidates = int(
                conn.execute(
                    "SELECT COUNT(*) FROM composite_candidate_constructions"
                ).fetchone()[0]
            )
            deprecated = int(
                conn.execute(
                    "SELECT COUNT(*) FROM composite_deprecated"
                ).fetchone()[0]
            )
            rule_counts = {
                str(row["status"]): int(row["count"])
                for row in conn.execute(
                    "SELECT status, COUNT(*) AS count FROM composite_rules "
                    "GROUP BY status"
                )
            }
            executable = int(
                conn.execute(
                    "SELECT COUNT(*) FROM composite_rules "
                    "WHERE status = 'validated' "
                    "AND (steps != '[]' OR answer != '')"
                ).fetchone()[0]
            )
            predicate_counts = {
                "local": int(
                    conn.execute(
                        "SELECT COUNT(*) FROM composite_local_predicates"
                    ).fetchone()[0]
                ),
                "candidates": int(
                    conn.execute(
                        "SELECT COUNT(*) FROM composite_candidate_predicates"
                    ).fetchone()[0]
                ),
            }
            captures_pending = int(
                conn.execute(
                    "SELECT COUNT(*) FROM composite_captures "
                    "WHERE status IN ('pending', 'failed')"
                ).fetchone()[0]
            )
        return {
            "enabled": True,
            "path": self.path,
            "active": len(self.active_constructions()),
            "base_constructions": len(
                self._base_lexicon.active_constructions()
            ),
            "local_constructions": local,
            "candidate_constructions": candidates,
            "deprecated_constructions": deprecated,
            "predicates": len(self.predicates.predicates),
            "predicates_base": len(
                self._base_lexicon.predicates.predicates
            ),
            "predicates_local": predicate_counts["local"],
            "predicates_candidates": predicate_counts["candidates"],
            "captures_pending": captures_pending,
            "rules": sum(rule_counts.values()),
            "candidates": rule_counts.get("candidate", 0),
            "validated": rule_counts.get("validated", 0),
            "executable": executable,
            "rejected": rule_counts.get("rejected", 0),
            "knowledge_templates": len(self.knowledge_templates),
        }

    def snapshot(self) -> dict[str, Any]:
        return {
            "version": 1,
            "predicates": self.list_predicates(status="active", limit=1000),
            "constructions": [
                construction.as_dict()
                for construction in self.active_constructions()
            ],
            "rules": [
                rule.as_dict()
                for rule in self.list_rules(status="validated", limit=10000)
            ],
        }

    # ------------------------------------------------------------------
    # Proposition / validation
    # ------------------------------------------------------------------
    def propose(
        self,
        request: str,
        constructions: Iterable[dict[str, Any]],
        *,
        slot_paths: dict[str, str],
        predicates: Iterable[dict[str, Any]] = (),
        positives: Iterable[str] = (),
        negatives: Iterable[str] = (),
        steps: Iterable[Any] = (),
        step_bindings: dict[str, str] | None = None,
        answer: str = "",
        answer_value: str = "",
        source: str = "validation",
    ) -> CompositeProposal:
        """Teste des constructions et crée une règle candidate.

        Les prédicats et constructions ne sont pas activés ici. ``approve``
        les active avec la règle. Un échec de test rejette les candidats
        ajoutés.
        """
        rule_key = normalize(request) or request.strip().lower()
        steps = tuple(steps)
        with self._lock:
            validated = self._connection().execute(
                "SELECT 1 FROM composite_rules WHERE rule_key = ? "
                "AND status = 'validated' LIMIT 1",
                (rule_key,),
            ).fetchone()
        if validated is not None:
            return CompositeProposal(
                False,
                "règle déjà validée pour cette clé; conflit explicite requis",
            )

        predicate_names: list[str] = []
        candidate_ids: list[str] = []
        try:
            for payload in predicates:
                # Le LLM répète parfois un prédicat déjà connu pour justifier
                # sa construction. Ce n'est pas un nouveau prédicat : on
                # réutilise le registre existant et la validation des rôles de
                # la construction tranchera.
                name = str(
                    payload.get("name")
                    if isinstance(payload, dict)
                    else getattr(payload, "name", "")
                    or ""
                ).strip()
                if name and self.predicates.get(name) is not None:
                    continue
                predicate_names.append(
                    self.add_predicate_candidate(payload)
                )
            active_by_id = {
                construction.id: construction
                for construction in self.active_constructions()
            }
            for payload in constructions:
                construction = Construction.from_dict(
                    payload, default_status="candidate"
                )
                active = active_by_id.get(construction.id)
                if active is not None:
                    if _construction_core(active) == _construction_core(
                        construction
                    ):
                        # Le lexique actif couvre déjà cette construction :
                        # la nouvelle règle peut la réutiliser sans la
                        # redéclarer.
                        continue
                    raise ValueError(
                        "construction active conflictuelle: "
                        f"{construction.id}"
                    )
                predicate_spec = self.predicates.get(
                    construction.predicate
                )
                if predicate_spec is None:
                    # Le LLM omet parfois le bloc `predicates` tout en
                    # utilisant un prédicat nouveau dans la construction.
                    # Le nom et les rôles viennent de sa construction ; le
                    # prédicat reste candidat et sera validé avec la règle.
                    roles = {
                        str(role): {
                            "type": str(spec.get("type") or "text"),
                            "required": bool(spec.get("required", True)),
                        }
                        for role, spec in construction.args.items()
                    }
                    kind = (
                        "action"
                        if steps
                        else (
                            "answer"
                            if str(answer or "").strip()
                            else "content"
                        )
                    )
                    predicate_names.append(
                        self.add_predicate_candidate(
                            {
                                "name": construction.predicate,
                                "kind": kind,
                                "roles": roles,
                            }
                        )
                    )
                    predicate_spec = self.predicates.get(
                        construction.predicate
                    )
                normalized_payload = _align_construction_types(
                    payload, predicate_spec
                )
                candidate_ids.append(
                    self.add_candidate(normalized_payload)
                )
        except Exception as exc:
            self._reject_candidates(candidate_ids, predicate_names)
            return CompositeProposal(False, f"candidat invalide: {exc}")
        candidate_ids = list(dict.fromkeys(candidate_ids))

        candidate_extractor = CompositeFrameExtractor(
            self,
            parser=self._parser,
            use_candidates=True,
        )
        try:
            frame = candidate_extractor.extract(request)
        except AmbiguousPredicate as exc:
            self._reject_candidates(candidate_ids, predicate_names)
            return CompositeProposal(False, f"ambiguïté: {exc}")
        except CompositeFrameError as exc:
            self._reject_candidates(candidate_ids, predicate_names)
            return CompositeProposal(
                False, f"requête non couverte: {exc}"
            )
        except Exception as exc:
            self._reject_candidates(candidate_ids, predicate_names)
            return CompositeProposal(
                False, f"requête non couverte: {exc}"
            )

        expected_shape = frame_shape(frame)
        try:
            template = bind_frame_slots(frame, slot_paths)
        except ValueError as exc:
            self._reject_candidates(candidate_ids, predicate_names)
            return CompositeProposal(False, f"slots invalides: {exc}")

        for positive in positives:
            try:
                positive_frame = candidate_extractor.extract(positive)
            except CompositeFrameError as exc:
                self._reject_candidates(candidate_ids, predicate_names)
                return CompositeProposal(
                    False, f"paraphrase refusée: {positive!r}: {exc}"
                )
            except Exception as exc:
                self._reject_candidates(candidate_ids, predicate_names)
                return CompositeProposal(
                    False, f"paraphrase refusée: {positive!r}: {exc}"
                )
            equivalent = (
                frame_shape(positive_frame) == expected_shape
            )
            if equivalent and not slot_paths:
                # Une règle statique doit aussi conserver les valeurs :
                # « capitale de la France » ne couvre pas « ... Belgique ».
                equivalent = match_composite(
                    template, positive_frame
                )[0]
            if not equivalent:
                self._reject_candidates(candidate_ids, predicate_names)
                return CompositeProposal(
                    False, f"paraphrase non équivalente: {positive!r}"
                )

        for construction in self.constructions(include_candidates=True):
            if construction.id not in candidate_ids:
                continue
            for negative in construction.examples.get("negative", []):
                try:
                    negative_frame = candidate_extractor.extract(negative)
                except CompositeFrameError:
                    continue
                except Exception:
                    continue
                if any(
                    segment.predicate == construction.predicate
                    for segment in negative_frame.segments
                ):
                    self._reject_candidates(candidate_ids, predicate_names)
                    return CompositeProposal(
                        False,
                        f"négatif de construction accepté: {negative!r}",
                    )

        for negative in negatives:
            try:
                negative_frame = candidate_extractor.extract(negative)
            except CompositeFrameError:
                continue
            except Exception:
                continue
            if match_composite(template, negative_frame)[0]:
                self._reject_candidates(candidate_ids, predicate_names)
                return CompositeProposal(
                    False, f"négatif accepté: {negative!r}"
                )

        slot_ids = {
            str(value).lstrip("$")
            for value in slot_paths.values()
            if str(value).strip()
        }
        try:
            rule_steps = _remap_steps(
                steps,
                step_bindings,
                template=template,
                frame=frame,
                slot_ids=slot_ids,
            )
        except ValueError as exc:
            self._reject_candidates(candidate_ids, predicate_names)
            return CompositeProposal(
                False, f"trajectoire invalide: {exc}"
            )

        try:
            rule = self._store_candidate_rule(
                rule_key=rule_key,
                request=request,
                frame=template,
                slot_map=slot_paths,
                construction_ids=candidate_ids,
                steps=rule_steps,
                answer=answer,
                answer_value=answer_value,
                source=source,
            )
        except Exception as exc:
            self._reject_candidates(candidate_ids, predicate_names)
            return CompositeProposal(
                False, f"stockage du candidat impossible: {exc}"
            )
        if rule is None:
            self._reject_candidates(candidate_ids, predicate_names)
            return CompositeProposal(
                False,
                "règle déjà validée pour cette clé; conflit explicite requis",
            )
        warnings: list[str] = []
        if not rule.steps and not str(rule.answer or "").strip():
            warnings.append(
                "aucune trajectoire observée; la règle ne sera pas "
                "exécutable sans étapes"
            )
        return CompositeProposal(
            True,
            rule=rule,
            frame=frame,
            construction_ids=tuple(candidate_ids),
            predicate_names=tuple(dict.fromkeys(predicate_names)),
            warnings=tuple(warnings),
        )

    def _store_candidate_rule(
        self,
        *,
        rule_key: str,
        request: str,
        frame: CompositeFrame,
        slot_map: dict[str, str],
        construction_ids: Iterable[str],
        steps: Iterable[CompositeStep] = (),
        answer: str = "",
        answer_value: str = "",
        source: str,
    ) -> CompositeRule | None:
        now = _now()
        new_ids = tuple(
            dict.fromkeys(
                str(item) for item in construction_ids if str(item).strip()
            )
        )
        new_steps = tuple(steps)
        new_steps_json = json.dumps(
            [step.as_dict() for step in new_steps],
            ensure_ascii=False,
        )
        with self._lock:
            conn = self._connection()
            validated = conn.execute(
                "SELECT id FROM composite_rules WHERE rule_key = ? "
                "AND status = 'validated' LIMIT 1",
                (rule_key,),
            ).fetchone()
            if validated is not None:
                return None
            existing = conn.execute(
                "SELECT * FROM composite_rules WHERE rule_key = ? "
                "AND status = 'candidate' ORDER BY id LIMIT 1",
                (rule_key,),
            ).fetchone()
            if existing is not None:
                merged_ids = tuple(
                    dict.fromkeys(
                        _load_json_list(existing["constructions"]) + list(new_ids)
                    )
                )
                merged_steps_json = (
                    new_steps_json
                    if new_steps
                    else str(existing["steps"] or "[]")
                )
                merged_answer = str(answer or existing["answer"] or "")
                merged_answer_value = str(
                    answer_value or existing["answer_value"] or ""
                )
                conn.execute(
                    "UPDATE composite_rules SET text = ?, frame = ?, "
                    "slot_map = ?, constructions = ?, steps = ?, "
                    "answer = ?, answer_value = ?, source = ?, "
                    "updated_at = ? WHERE id = ?",
                    (
                        str(request),
                        _json_dict(frame.as_dict()),
                        _json_dict(slot_map),
                        _json_list(merged_ids),
                        merged_steps_json,
                        merged_answer,
                        merged_answer_value,
                        str(source or existing["source"] or ""),
                        now,
                        int(existing["id"]),
                    ),
                )
                conn.commit()
                return self.get_rule(int(existing["id"]))
            cursor = conn.execute(
                "INSERT INTO composite_rules ("
                "rule_key, status, text, frame, slot_map, constructions, "
                "steps, answer, answer_value, source, hit_count, "
                "created_at, updated_at, last_hit_at"
                ") VALUES (?, 'candidate', ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, '')",
                (
                    rule_key,
                    str(request),
                    _json_dict(frame.as_dict()),
                    _json_dict(slot_map),
                    _json_list(new_ids),
                    new_steps_json,
                    str(answer or ""),
                    str(answer_value or ""),
                    str(source or ""),
                    now,
                    now,
                ),
            )
            conn.commit()
            rule_id = int(cursor.lastrowid or 0)
        return self.get_rule(rule_id)

    def approve(self, rule_id: int) -> CompositeRule | None:
        """Active la règle candidate et ses constructions dans une transaction."""
        with self._lock:
            conn = self._connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT * FROM composite_rules WHERE id = ?",
                    (int(rule_id),),
                ).fetchone()
                if row is None or str(row["status"]) != "candidate":
                    conn.rollback()
                    return None
                rule = self._row_to_rule(row)
                if rule is None:
                    conn.rollback()
                    return None
                base_ids = {
                    construction.id
                    for construction in self._base_lexicon.active_constructions()
                }
                predicate_names: list[str] = []
                for construction_id in rule.constructions:
                    candidate = conn.execute(
                        "SELECT predicate, payload "
                        "FROM composite_candidate_constructions "
                        "WHERE id = ?",
                        (construction_id,),
                    ).fetchone()
                    if candidate is not None:
                        predicate_names.append(str(candidate["predicate"]))
                        continue
                    local = conn.execute(
                        "SELECT 1 FROM composite_local_constructions "
                        "WHERE id = ?",
                        (construction_id,),
                    ).fetchone()
                    if local is not None or construction_id in base_ids:
                        continue
                    conn.rollback()
                    return None
                now = _now()
                self._activate_predicates_locked(
                    conn, predicate_names, now
                )
                for construction_id in rule.constructions:
                    candidate = conn.execute(
                        "SELECT predicate, payload "
                        "FROM composite_candidate_constructions WHERE id = ?",
                        (construction_id,),
                    ).fetchone()
                    if candidate is None:
                        # Construction déjà active, partagée avec une autre
                        # règle composite : rien à activer.
                        continue
                    conn.execute(
                        "INSERT OR REPLACE INTO composite_local_constructions "
                        "(id, predicate, payload, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (
                            construction_id,
                            str(candidate["predicate"]),
                            str(candidate["payload"]),
                            now,
                            now,
                        ),
                    )
                    conn.execute(
                        "DELETE FROM composite_candidate_constructions "
                        "WHERE id = ?",
                        (construction_id,),
                    )
                    conn.execute(
                        "DELETE FROM composite_deprecated WHERE id = ?",
                        (construction_id,),
                    )
                conn.execute(
                    "UPDATE composite_rules SET status = 'validated', "
                    "updated_at = ? WHERE id = ?",
                    (now, int(rule_id)),
                )
                conn.commit()
                self._refresh_predicates()
            except Exception:
                conn.rollback()
                return None
        return self.get_rule(int(rule_id))

    def revoke(self, rule_id: int) -> CompositeRule | None:
        """Retire une règle validée sans supprimer les constructions."""
        with self._lock:
            conn = self._connection()
            now = _now()
            cursor = conn.execute(
                "UPDATE composite_rules SET status = 'rejected', "
                "updated_at = ? WHERE id = ? AND status = 'validated'",
                (now, int(rule_id)),
            )
            if cursor.rowcount:
                conn.execute(
                    "UPDATE composite_captures SET status = 'rejected', "
                    "error = '', updated_at = ? "
                    "WHERE rule_id = ? AND status = 'prepared'",
                    (now, int(rule_id)),
                )
            conn.commit()
        if not cursor.rowcount:
            return None
        return self.get_rule(int(rule_id))

    def reject(self, rule_id: int) -> CompositeRule | None:
        with self._lock:
            conn = self._connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT * FROM composite_rules WHERE id = ?",
                    (int(rule_id),),
                ).fetchone()
                if row is None or str(row["status"]) != "candidate":
                    conn.rollback()
                    return None
                rule = self._row_to_rule(row)
                if rule is None:
                    conn.rollback()
                    return None
                other_rules = conn.execute(
                    "SELECT constructions FROM composite_rules "
                    "WHERE status = 'candidate' AND id != ?",
                    (int(rule_id),),
                ).fetchall()
                referenced = {
                    construction_id
                    for other in other_rules
                    for construction_id in _load_json_list(
                        other["constructions"]
                    )
                }
                for construction_id in rule.constructions:
                    if construction_id in referenced:
                        # Une autre règle candidate utilise encore cette
                        # construction : elle doit rester disponible.
                        continue
                    conn.execute(
                        "DELETE FROM composite_candidate_constructions "
                        "WHERE id = ?",
                        (construction_id,),
                    )
                self._cleanup_candidate_predicates_locked(conn)
                now = _now()
                conn.execute(
                    "UPDATE composite_rules SET status = 'rejected', "
                    "updated_at = ? WHERE id = ?",
                    (now, int(rule_id)),
                )
                conn.execute(
                    "UPDATE composite_captures SET status = 'rejected', "
                    "error = '', updated_at = ? "
                    "WHERE rule_id = ? AND status = 'prepared'",
                    (now, int(rule_id)),
                )
                conn.commit()
                self._refresh_predicates()
            except Exception:
                conn.rollback()
                return None
        return self.get_rule(int(rule_id))

    def _reject_candidates(
        self,
        construction_ids: Iterable[str],
        predicate_names: Iterable[str] = (),
    ) -> None:
        for construction_id in construction_ids:
            self.reject_candidate(construction_id)
        if not predicate_names:
            return
        with self._lock:
            conn = self._connection()
            self._cleanup_candidate_predicates_locked(conn)
            conn.commit()
            self._refresh_predicates()

    # ------------------------------------------------------------------
    # Matching
    # ------------------------------------------------------------------
    def has_validated_rules(self, *, executable_only: bool = False) -> bool:
        if not self.enabled:
            return False
        if not executable_only:
            with self._lock:
                row = self._connection().execute(
                    "SELECT 1 FROM composite_rules "
                    "WHERE status = 'validated' LIMIT 1"
                ).fetchone()
            return row is not None
        return any(
            rule.steps or rule.answer
            for rule in self.list_rules(status="validated", limit=10000)
        )

    def match_decision(
        self, text: str, *, executable_only: bool = False
    ) -> tuple[CompositeMatch | None, bool]:
        """Retourne ``(match, ambigu)`` sans enregistrer de hit.

        Un match ambigu n'est pas un échec de couverture : l'appelant doit
        s'arrêter et laisser le LLM décider, au lieu de retomber sur un autre
        moteur.
        """
        if not self.enabled:
            return None, False
        knowledge_matches = match_knowledge_templates(
            text, self.knowledge_templates
        )
        if len(knowledge_matches) == 1:
            return self._knowledge_match(knowledge_matches[0]), False
        if len(knowledge_matches) > 1:
            return None, True
        rules = [
            rule
            for rule in self.list_rules(status="validated", limit=1000)
            if not executable_only or rule.steps or rule.answer
        ]
        if not rules:
            # Base vide, règle de lexique seule ou dernière règle révoquée :
            # le tour part au LLM sans charger le parser spaCy.
            return None, False
        try:
            extractor = CompositeFrameExtractor(
                self, parser=self._parser, use_candidates=False
            )
            query = extractor.extract(text)
        except Exception:
            return None, False
        matches: list[tuple[CompositeRule, dict[str, str]]] = []
        for rule in rules:
            ok, bindings, _reason = match_composite(rule.frame, query)
            if ok:
                matches.append((rule, bindings))
        if len(matches) == 1:
            rule, bindings = matches[0]
            return (
                CompositeMatch(rule=rule, bindings=bindings, query=query),
                False,
            )
        return None, len(matches) > 1

    def _knowledge_match(
        self, match: KnowledgeTemplateMatch
    ) -> CompositeMatch:
        """Construit une règle synthétique non persistée pour un gabarit."""
        template = match.template
        subjects = list(match.subjects)
        if not subjects and match.slot and match.subject:
            subjects = [match.subject]
        has_subject = bool(subjects)
        bindings = {
            str(index): subject
            for index, subject in enumerate(subjects, start=1)
        }
        extra_bindings: list[tuple[str, str, int]] = []
        next_index = len(subjects) + 1
        for name, value in match.extra:
            placeholder = f"${next_index}"
            bindings[str(next_index)] = value
            extra_bindings.append((name, placeholder, next_index))
            next_index += 1
        args: dict[str, str] = {}
        if has_subject and len(subjects) == 1:
            args[match.slot] = "$1"
        for name, placeholder, _index in extra_bindings:
            args[name] = placeholder
        tool = template.tool or "knowledge"
        if tool == "knowledge":
            if len(subjects) > 1:
                step_args = {
                    "action": "lookup_many",
                    "predicate": template.predicate,
                    "subjects": [
                        f"${index}"
                        for index in range(1, len(subjects) + 1)
                    ],
                }
            else:
                step_args = {
                    "action": "lookup",
                    "predicate": template.predicate,
                    "subject": "$1",
                }
        else:
            step_args = dict(template.step_args) or (
                {match.slot: "$1"} if has_subject else {}
            )
        frame = CompositeFrame(
            text=match.original,
            segments=[
                Segment(
                    kind="knowledge" if tool == "knowledge" else "tool",
                    predicate=template.predicate,
                    args=args,
                    features={"template": template.id, "tool": tool},
                )
            ],
            features={"template": template.id, "tool": tool},
            notes=["knowledge-template"],
        )
        rule = CompositeRule(
            id=0,
            rule_key=f"{tool}/{template.id}",
            status="validated",
            text=match.original,
            frame=frame,
            slot_map={
                **(
                    {f"segments.0.args.{match.slot}": "1"}
                    if has_subject and len(subjects) == 1
                    else {}
                ),
                **{
                    f"segments.0.args.{name}": str(index)
                    for name, _placeholder, index in extra_bindings
                },
            },
            steps=(
                CompositeStep(
                    tool=tool,
                    args=step_args,
                    route=tool,
                    intent=template.predicate,
                ),
            ),
            source="knowledge_template",
        )
        return CompositeMatch(
            rule=rule,
            bindings=bindings,
            query=frame,
        )

    def match(self, text: str) -> CompositeMatch | None:
        match, _ambiguous = self.match_decision(text)
        if match is None:
            return None
        return match

    def match_semantic(self, text: str) -> CompositeMatch | None:
        """Retrouve une règle directe par exemples appris, sans LLM.

        Les exemples positifs/négatifs et le thème ont été proposés par le
        LLM à la validation. Le matching runtime utilise spaCy (lemmes,
        vecteurs) et ne dépend ni d'un appel réseau ni d'un motif regex
        d'intention.
        """
        raw = str(text or "").strip()
        if not raw:
            return None
        cache = getattr(self, "_semantic_query_cache", None)
        if cache is None:
            cache = {}
            self._semantic_query_cache = cache
        cache_key = normalize_text(raw)
        if cache_key in cache:
            cached_rule = cache[cache_key]
            if cached_rule is None:
                return None
            rule = self.get_rule(int(cached_rule))
            if rule is not None and rule.status == "validated":
                return CompositeMatch(rule=rule, bindings={}, query=None)
            cache.pop(cache_key, None)
        try:
            parser = self._parser or get_parser()
            query_doc = parser(raw)
        except Exception:
            return None
        query_tokens = _semantic_tokens(query_doc)
        if not query_tokens:
            return None

        best_rule: CompositeRule | None = None
        best_score = 0.0
        for rule in self.list_rules(status="validated", limit=500):
            if rule.steps or not str(rule.answer or "").strip():
                continue
            positives = tuple(rule.semantic_positives)
            if not positives or not rule.semantic_topic:
                continue
            signature = positives + tuple(rule.semantic_negatives)
            cached = self._semantic_cache.get(rule.id)
            if cached is None or cached[0] != signature:
                try:
                    topic_doc = parser(rule.semantic_topic)
                    positive_docs = [parser(item) for item in positives]
                    negative_docs = [
                        parser(item) for item in rule.semantic_negatives
                    ]
                except Exception:
                    continue
                self._semantic_cache[rule.id] = (
                    signature,
                    topic_doc,
                    positive_docs,
                    negative_docs,
                )
            else:
                _signature, topic_doc, positive_docs, negative_docs = cached
            topic_tokens = _semantic_tokens(topic_doc)
            if not topic_tokens or not topic_tokens.issubset(query_tokens):
                continue
            positive_score = max(
                (
                    _semantic_score(
                        query_doc,
                        query_tokens,
                        example_doc,
                        _semantic_tokens(example_doc),
                    )
                    for example_doc in positive_docs
                ),
                default=0.0,
            )
            negative_score = max(
                (
                    _semantic_score(
                        query_doc,
                        query_tokens,
                        example_doc,
                        _semantic_tokens(example_doc),
                    )
                    for example_doc in negative_docs
                ),
                default=0.0,
            )
            if positive_score < 0.60:
                continue
            if positive_score - negative_score < 0.12:
                continue
            if positive_score > best_score:
                best_score = positive_score
                best_rule = rule

        if best_rule is None:
            if len(cache) >= _SEMANTIC_CACHE_LIMIT:
                cache.clear()
            cache[cache_key] = None
            return None
        if len(cache) >= _SEMANTIC_CACHE_LIMIT:
            cache.clear()
        cache[cache_key] = best_rule.id
        return CompositeMatch(rule=best_rule, bindings={}, query=None)

    def set_rule_semantics(
        self,
        rule_id: int,
        intent: str,
        topic: str,
        *,
        confidence: float = 0.0,
        source: str = "llm",
        positives: Iterable[str] | None = None,
        negatives: Iterable[str] | None = None,
    ) -> CompositeRule | None:
        """Attache une intention canonique à une règle.

        L'appelant doit avoir validé la règle par ailleurs. Les métadonnées
        servent au matching runtime et restent éditables.
        """
        intent_value = str(intent or "").strip().lower()
        topic_value = clean_subject(str(topic or ""))
        if not intent_value or not topic_value:
            return None
        if not self.enabled:
            return None
        assignments = [
            "semantic_intent = ?",
            "semantic_topic = ?",
            "semantic_confidence = ?",
            "semantic_source = ?",
            "updated_at = ?",
        ]
        params: list[Any] = [
            intent_value,
            topic_value,
            max(0.0, min(1.0, float(confidence or 0.0))),
            str(source or "llm"),
            _now(),
        ]
        if positives is not None:
            assignments.append("semantic_positives = ?")
            params.append(
                _json_list(
                    dict.fromkeys(
                        str(item).strip()
                        for item in positives
                        if str(item).strip()
                    )
                )
            )
        if negatives is not None:
            assignments.append("semantic_negatives = ?")
            params.append(
                _json_list(
                    dict.fromkeys(
                        str(item).strip()
                        for item in negatives
                        if str(item).strip()
                    )
                )
            )
        params.append(int(rule_id))
        with self._lock:
            conn = self._connection()
            conn.execute(
                "UPDATE composite_rules SET "
                + ", ".join(assignments)
                + " WHERE id = ?",
                params,
            )
            conn.commit()
        self._semantic_cache.pop(int(rule_id), None)
        self._semantic_query_cache.clear()
        return self.get_rule(int(rule_id))

    def match_semantic_intent(
        self,
        intent: str,
        topic: str,
    ) -> CompositeMatch | None:
        intent_value = str(intent or "").strip().lower()
        topic_value = clean_subject(str(topic or ""))
        if not intent_value or not topic_value:
            return None
        for rule in self.list_rules(status="validated", limit=500):
            if rule.steps or not str(rule.answer or "").strip():
                continue
            if rule.semantic_intent != intent_value:
                continue
            if rule.semantic_topic != topic_value:
                continue
            return CompositeMatch(rule=rule, bindings={}, query=None)
        return None

    def record_hit(self, rule_id: int) -> None:
        if not self.enabled or int(rule_id) <= 0:
            return
        with self._lock:
            conn = self._connection()
            conn.execute(
                "UPDATE composite_rules SET hit_count = hit_count + 1, "
                "last_hit_at = ? WHERE id = ?",
                (_now(), int(rule_id)),
            )
            conn.commit()
