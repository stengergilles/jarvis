from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from ..config import Config
from ..safety import DENIED, SAFE
from .common import sanitize_result


class PersonalDataError(RuntimeError):
    """Erreur de lecture des données personnelles Android."""


# Types Android de ContactsContract.CommonDataKinds.Phone.
_CONTACT_TYPE_LABELS = {
    0: "custom",
    1: "maison",
    2: "mobile",
    3: "travail",
    4: "fax_maison",
    5: "fax_travail",
    6: "pager",
    7: "autre",
    8: "rappel",
    9: "voiture",
    10: "standard_entreprise",
    11: "isdn",
    12: "principal",
    13: "fax_autre",
    14: "radio",
    15: "télex",
    16: "tty_tdd",
    17: "mobile_travail",
    18: "pager_travail",
    19: "assistant",
    20: "MMS",
}

_SMS_BOX = {
    "all": None,
    "inbox": 1,  # Telephony.Sms.MESSAGE_TYPE_INBOX
    "sent": 2,  # Telephony.Sms.MESSAGE_TYPE_SENT
    "draft": 3,
    "outbox": 4,
    "failed": 5,
    "queued": 6,
}

_SMS_TYPE_LABELS = {
    1: "reçu",
    2: "envoyé",
    3: "brouillon",
    4: "boîte_d_envoi",
    5: "échec",
    6: "en_attente",
}


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _as_bool(value: Any) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes", "oui"}


def _ms_to_iso(value: Any) -> str | None:
    ms = _as_int(value, 0)
    if ms <= 0:
        return None
    try:
        return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).astimezone().isoformat(
            timespec="seconds"
        )
    except (OverflowError, OSError, ValueError):
        return None


def _local_midnight(day: date) -> datetime:
    return datetime.combine(day, time.min).astimezone()


def _parse_when(value: Any, *, default: datetime) -> datetime:
    """Convertit une date ISO, une date simple ou un mot-clé en datetime local."""
    text = str(value or "").strip().lower()
    if not text:
        return default

    now = datetime.now().astimezone()
    if text in {"now", "maintenant"}:
        return now
    if text in {"today", "aujourd'hui"}:
        return _local_midnight(now.date())
    if text in {"tomorrow", "demain"}:
        return _local_midnight(now.date() + timedelta(days=1))
    if text in {"yesterday", "hier"}:
        return _local_midnight(now.date() - timedelta(days=1))

    # Date seule : minuit local.
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return _local_midnight(date.fromisoformat(text))

    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=now.tzinfo)
    return parsed


def _parse_range(start: Any, end: Any) -> tuple[int, int, str, str]:
    now = datetime.now().astimezone()
    begin = _parse_when(start, default=_local_midnight(now.date()))
    if str(end or "").strip():
        finish = _parse_when(end, default=begin + timedelta(days=7))
    else:
        finish = begin + timedelta(days=7)
    if finish <= begin:
        raise PersonalDataError("la fin doit être après le début")
    return (
        int(begin.timestamp() * 1000),
        int(finish.timestamp() * 1000),
        begin.isoformat(timespec="minutes"),
        finish.isoformat(timespec="minutes"),
    )


def _phone_digits(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    if digits.startswith("0033"):
        digits = "33" + digits[4:]
    elif digits.startswith("0") and len(digits) == 10:
        digits = "33" + digits[1:]
    return digits


# Mots de remplissage qu'un petit modèle peut laisser dans `query` (« numéro
# de téléphone de Josette »). Ils ne doivent pas empêcher la recherche.
_CONTACT_QUERY_STOPWORDS = {
    "a",
    "au",
    "aux",
    "avec",
    "carnet",
    "cherche",
    "chercher",
    "contact",
    "contacts",
    "coordonnees",
    "d",
    "de",
    "des",
    "donne",
    "du",
    "est",
    "fixe",
    "la",
    "le",
    "les",
    "l",
    "mail",
    "merci",
    "mobile",
    "mon",
    "ma",
    "mes",
    "numero",
    "portable",
    "pour",
    "quel",
    "quelle",
    "recherche",
    "rechercher",
    "s",
    "son",
    "sa",
    "ses",
    "stp",
    "svp",
    "te",
    "telephone",
    "trouve",
    "trouver",
    "un",
    "une",
}


def _contact_words(value: str) -> list[str]:
    """Découpe un nom en mots sans accents, ponctuation ni espaces doubles."""
    folded = "".join(
        ch
        for ch in unicodedata.normalize("NFD", str(value).lower())
        if unicodedata.category(ch) != "Mn"
    )
    return re.findall(r"[a-z0-9]+", folded)


def _contact_matches(row: dict[str, Any], query: str) -> bool:
    raw = str(query or "").strip()
    if not raw:
        return True
    name_words = _contact_words(row.get("display_name") or "")
    name = " ".join(name_words)
    needle = " ".join(_contact_words(raw))
    if len(needle) >= 2 and needle in name:
        return True

    digits = _phone_digits(raw)
    if digits and digits in _phone_digits(str(row.get("number") or "")):
        return True

    query_words = [
        word
        for word in needle.split()
        if word not in _CONTACT_QUERY_STOPWORDS and len(word) >= 2
    ]
    if not query_words:
        return False
    name_set = set(name_words)
    # Recherche par mots, dans n'importe quel ordre : « Stenger Josette »
    # retrouve « Josette Stenger ».
    return all(
        any(word in candidate for candidate in name_set)
        for word in query_words
    )


def _group_contacts(rows: Iterable[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for row in rows:
        contact_id = str(row.get("contact_id") or row.get("display_name") or "")
        if not contact_id:
            continue
        if len(grouped) >= limit and contact_id not in grouped:
            break
        name = str(row.get("display_name") or "").strip() or "(sans nom)"
        number = str(row.get("number") or "").strip()
        entry = grouped.setdefault(
            contact_id,
            {"id": contact_id, "name": name, "numbers": []},
        )
        if number and all(item["number"] != number for item in entry["numbers"]):
            type_code = _as_int(row.get("type"), 0)
            entry["numbers"].append(
                {
                    "number": number,
                    "type": _CONTACT_TYPE_LABELS.get(type_code, "autre"),
                }
            )
    return list(grouped.values())


class AndroidContentBackend:
    """Accès direct aux ContentProviders Android, sans cache."""

    # Valeurs réelles des constantes Android, pas les noms Java. Les
    # ContentProviders valident les projections de façon sensible à la casse :
    # « CONTACT_ID » est rejeté alors que Phone.CONTACT_ID vaut « contact_id ».
    _COLUMNS = {
        "contacts": {
            "contact_id": "contact_id",
            "display_name": "display_name",
            "number": "data1",
            "type": "data2",
            "label": "data3",
        },
        "events": {
            "event_id": "_id",
            "calendar_id": "calendar_id",
            "title": "title",
            "start": "dtstart",
            "end": "dtend",
            "all_day": "allDay",
            "location": "eventLocation",
            "description": "description",
        },
        "sms": {
            "id": "_id",
            "address": "address",
            "body": "body",
            "date": "date",
            "type": "type",
            "read": "read",
            "thread_id": "thread_id",
        },
    }

    def __init__(self) -> None:
        self._resolver = None

    def permission_granted(self, permission: str) -> bool:
        try:
            from android.permissions import check_permission  # type: ignore

            return bool(check_permission(permission))
        except Exception:
            return False

    def _get_resolver(self):
        if self._resolver is not None:
            return self._resolver
        try:
            from android import mActivity  # type: ignore

            self._resolver = mActivity.getContentResolver()
        except Exception as exc:
            raise PersonalDataError(
                f"ContentResolver Android indisponible: {exc}"
            ) from exc
        return self._resolver

    @staticmethod
    def _uri(kind: str):
        from jnius import autoclass  # type: ignore

        if kind == "contacts":
            return autoclass(
                "android.provider.ContactsContract$CommonDataKinds$Phone"
            ).CONTENT_URI
        if kind == "events":
            return autoclass("android.provider.CalendarContract$Events").CONTENT_URI
        if kind == "sms":
            return autoclass("android.provider.Telephony$Sms").CONTENT_URI
        raise PersonalDataError(f"source inconnue: {kind}")

    def query(
        self,
        kind: str,
        *,
        selection: str | None = None,
        sort_order: str | None = None,
    ) -> list[dict[str, Any]]:
        resolver = self._get_resolver()
        columns = self._COLUMNS.get(kind)
        if columns is None:
            raise PersonalDataError(f"source inconnue: {kind}")
        try:
            # Projeter uniquement les colonnes utiles évite les curseurs
            # inutilement larges et les différences entre fournisseurs.
            cursor = resolver.query(
                self._uri(kind),
                list(columns.values()),
                selection,
                None,
                sort_order,
            )
        except Exception as exc:
            raise PersonalDataError(f"lecture {kind} impossible: {exc}") from exc
        if cursor is None:
            return []

        rows: list[dict[str, Any]] = []
        try:
            while cursor.moveToNext():
                row: dict[str, Any] = {}
                for key, column in columns.items():
                    index = int(cursor.getColumnIndex(column))
                    if index < 0 or bool(cursor.isNull(index)):
                        row[key] = None
                    else:
                        row[key] = cursor.getString(index)
                rows.append(row)
        finally:
            try:
                cursor.close()
            except Exception:
                pass
        return rows


class _ReadTool:
    name = ""
    description = ""
    parameters: dict[str, Any] = {}
    permission = ""
    default_limit = 10
    max_limit = 50

    def __init__(
        self,
        cfg: Config,
        backend: AndroidContentBackend | None = None,
        cache: Any | None = None,
    ) -> None:
        self.cfg = cfg
        self.backend = backend or AndroidContentBackend()
        self.cache = cache

    def _limit(self, args: dict[str, Any]) -> int:
        value = _as_int(args.get("limit"), self.default_limit)
        return max(1, min(value, self.max_limit))

    def _ttl(self) -> int:
        return int(getattr(self.cfg, "personal_cache_ttl_seconds", 900))

    def _cache_available(self, source: str) -> bool:
        cache = self.cache
        if cache is None:
            return False
        try:
            return bool(cache.enabled) and bool(cache.has_source(source))
        except Exception:
            return False

    def _cache_fresh(self, source: str) -> bool:
        cache = self.cache
        if cache is None:
            return False
        try:
            return bool(cache.enabled) and bool(
                cache.is_fresh(source, self._ttl())
            )
        except Exception:
            return False

    def _cache_rows(self, source: str, reader) -> list[dict[str, Any]]:
        cache = self.cache
        if cache is None:
            return []
        try:
            return list(reader(cache))
        except Exception:
            return []

    def _permission_granted(self) -> bool:
        try:
            return bool(self.backend.permission_granted(self.permission))
        except Exception:
            return False

    def _require_permission(self) -> None:
        if not self.backend.permission_granted(self.permission):
            raise PersonalDataError(
                f"permission Android manquante: {self.permission}. "
                "Autorise-la dans les réglages de Jarvis, puis réessaie."
            )

    def _rows(self, kind: str, *, selection: str | None, sort_order: str):
        return self.backend.query(kind, selection=selection, sort_order=sort_order)

    def risk(self, args: dict[str, Any]) -> tuple[str, str]:
        action = str(args.get("action", "")).strip()
        if action not in self._actions():
            return DENIED, f"action inconnue: {action}"
        try:
            self._validate(args)
        except PersonalDataError as exc:
            return DENIED, str(exc)
        return SAFE, "lecture seule de données personnelles"

    def _actions(self) -> set[str]:
        return {"list"}

    def _validate(self, args: dict[str, Any]) -> None:
        limit = _as_int(args.get("limit"), self.default_limit)
        if limit < 1 or limit > self.max_limit:
            raise PersonalDataError(f"limit doit être entre 1 et {self.max_limit}")


class ContactsTool(_ReadTool):
    name = "contacts"
    description = (
        "Recherche ou liste les contacts Android (lecture seule). "
        "Retourne les noms et numéros, jamais de photos."
    )
    permission = "android.permission.READ_CONTACTS"
    default_limit = 10
    max_limit = 50
    parameters = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["search", "list"],
                "description": "search=filtrer par nom/numéro, list=lister.",
            },
            "query": {
                "type": "string",
                "description": "Nom, numéro ou fragment à rechercher.",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 50,
                "description": "Nombre maximum de contacts (défaut 10).",
            },
        },
        "required": ["action"],
    }

    def _actions(self) -> set[str]:
        return {"search", "list"}

    def _validate(self, args: dict[str, Any]) -> None:
        super()._validate(args)
        if str(args.get("action", "")).strip() == "search" and not str(
            args.get("query") or ""
        ).strip():
            raise PersonalDataError("query est requis pour action=search")

    def execute(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action", "")).strip()
        if action not in self._actions():
            return {"error": f"action inconnue: {action}"}
        query = str(args.get("query") or "").strip()
        limit = self._limit(args)
        rows: list[dict[str, Any]] = []
        cached = False
        cache_stale = False

        if self._cache_available("contacts") and self._permission_granted():
            if self._cache_fresh("contacts"):
                rows = self._cache_rows(
                    "contacts", lambda cache: cache.contacts_rows()
                )
                cached = True
            else:
                try:
                    self._require_permission()
                    rows = self._rows(
                        "contacts",
                        selection=None,
                        sort_order="DISPLAY_NAME ASC",
                    )
                except Exception:
                    rows = self._cache_rows(
                        "contacts", lambda cache: cache.contacts_rows()
                    )
                    cached = True
                    cache_stale = True
        else:
            self._require_permission()
            rows = self._rows(
                "contacts",
                selection=None,
                sort_order="DISPLAY_NAME ASC",
            )

        filtered = [row for row in rows if _contact_matches(row, query)]
        contacts = _group_contacts(filtered, limit)
        result = {
            "action": action,
            "query": query or None,
            "count": len(contacts),
            "provider_rows": len(rows),
            "contacts": contacts,
            "source": "android-contacts-cache" if cached else "android-contacts",
        }
        if cached:
            result["cached"] = True
        if cache_stale:
            result["cache_stale"] = True
        return sanitize_result(result, self.cfg.max_tool_output)


class CalendarTool(_ReadTool):
    name = "calendar"
    description = (
        "Liste les événements du calendrier Android sur une plage de dates "
        "(lecture seule)."
    )
    permission = "android.permission.READ_CALENDAR"
    default_limit = 10
    max_limit = 100
    parameters = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["list"],
                "description": "list=événements sur la plage demandée.",
            },
            "start": {
                "type": "string",
                "description": "Début ISO 8601, date simple ou 'today'.",
            },
            "end": {
                "type": "string",
                "description": "Fin ISO 8601, date simple ou 'tomorrow'.",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 100,
                "description": "Nombre maximum d'événements (défaut 10).",
            },
        },
        "required": ["action"],
    }

    def _validate(self, args: dict[str, Any]) -> None:
        super()._validate(args)
        try:
            _parse_range(args.get("start"), args.get("end"))
        except ValueError as exc:
            raise PersonalDataError(f"date invalide: {exc}") from exc

    def execute(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action", "")).strip()
        if action != "list":
            return {"error": f"action inconnue: {action}"}
        start_ms, end_ms, start_iso, end_iso = _parse_range(
            args.get("start"), args.get("end")
        )
        limit = self._limit(args)
        cached = False
        cache_stale = False
        rows: list[dict[str, Any]] = []

        if self._cache_available("events") and self._permission_granted():
            if self._cache_fresh("events"):
                rows = self._cache_rows(
                    "events",
                    lambda cache: cache.events_rows(
                        start_ms=start_ms, end_ms=end_ms
                    ),
                )
                cached = True
            else:
                try:
                    self._require_permission()
                    selection = f"DTSTART >= {start_ms} AND DTSTART < {end_ms}"
                    rows = self._rows(
                        "events",
                        selection=selection,
                        sort_order="DTSTART ASC",
                    )
                except Exception:
                    rows = self._cache_rows(
                        "events",
                        lambda cache: cache.events_rows(
                            start_ms=start_ms, end_ms=end_ms
                        ),
                    )
                    cached = True
                    cache_stale = True
        else:
            self._require_permission()
            selection = f"DTSTART >= {start_ms} AND DTSTART < {end_ms}"
            rows = self._rows(
                "events",
                selection=selection,
                sort_order="DTSTART ASC",
            )

        events: list[dict[str, Any]] = []
        for row in rows[:limit]:
            description = str(row.get("description") or "").strip()
            events.append(
                {
                    "id": str(row.get("event_id") or ""),
                    "title": str(row.get("title") or "(sans titre)"),
                    "start": _ms_to_iso(row.get("start")),
                    "end": _ms_to_iso(row.get("end")),
                    "all_day": _as_bool(row.get("all_day")),
                    "location": str(row.get("location") or "").strip() or None,
                    "description": description[:300] or None,
                    "calendar_id": str(row.get("calendar_id") or "") or None,
                }
            )
        result = {
            "action": action,
            "range": {"start": start_iso, "end": end_iso},
            "count": len(events),
            "events": events,
            "source": "android-calendar-cache" if cached else "android-calendar",
        }
        if cached:
            result["cached"] = True
        if cache_stale:
            result["cache_stale"] = True
        return sanitize_result(result, self.cfg.max_tool_output)


class SmsTool(_ReadTool):
    name = "sms"
    description = (
        "Liste ou recherche les SMS Android (lecture seule). "
        "N'envoie jamais de message."
    )
    permission = "android.permission.READ_SMS"
    default_limit = 5
    max_limit = 50
    parameters = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["list", "search"],
                "description": "list=derniers SMS, search=filtrer.",
            },
            "query": {
                "type": "string",
                "description": "Texte ou numéro à rechercher.",
            },
            "box": {
                "type": "string",
                "enum": list(_SMS_BOX),
                "description": "Boîte: all, inbox, sent, etc. Défaut all.",
            },
            "since_days": {
                "type": "integer",
                "minimum": 0,
                "maximum": 3650,
                "description": "Fenêtre en jours (0=tout, défaut 30).",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 50,
                "description": "Nombre maximum de SMS (défaut 5).",
            },
        },
        "required": ["action"],
    }

    def _actions(self) -> set[str]:
        return {"list", "search"}

    def _validate(self, args: dict[str, Any]) -> None:
        super()._validate(args)
        box = str(args.get("box") or "all").strip().lower() or "all"
        if box not in _SMS_BOX:
            raise PersonalDataError(f"box inconnue: {box}")
        since = _as_int(args.get("since_days"), 30)
        if since < 0 or since > 3650:
            raise PersonalDataError("since_days doit être entre 0 et 3650")
        if str(args.get("action", "")).strip() == "search" and not str(
            args.get("query") or ""
        ).strip():
            raise PersonalDataError("query est requis pour action=search")

    def execute(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action", "")).strip()
        if action not in self._actions():
            return {"error": f"action inconnue: {action}"}
        query = str(args.get("query") or "").strip()
        box = str(args.get("box") or "all").strip().lower() or "all"
        since_days = _as_int(args.get("since_days"), 30)
        limit = self._limit(args)
        since_ms: int | None = None
        if since_days > 0:
            since_ms = int(
                (datetime.now().astimezone() - timedelta(days=since_days)).timestamp()
                * 1000
            )
        box_type = _SMS_BOX[box]
        cached = False
        cache_stale = False
        rows: list[dict[str, Any]] = []

        if self._cache_available("sms") and self._permission_granted():
            if self._cache_fresh("sms"):
                rows = self._cache_rows(
                    "sms",
                    lambda cache: cache.sms_rows(
                        since_ms=since_ms, box_type=box_type
                    ),
                )
                cached = True
            else:
                try:
                    self._require_permission()
                    clauses: list[str] = []
                    if since_ms is not None:
                        clauses.append(f"DATE >= {since_ms}")
                    if box_type is not None:
                        clauses.append(f"TYPE = {box_type}")
                    selection = " AND ".join(clauses) or None
                    rows = self._rows(
                        "sms", selection=selection, sort_order="DATE DESC"
                    )
                except Exception:
                    rows = self._cache_rows(
                        "sms",
                        lambda cache: cache.sms_rows(
                            since_ms=since_ms, box_type=box_type
                        ),
                    )
                    cached = True
                    cache_stale = True
        else:
            self._require_permission()
            clauses = []
            if since_ms is not None:
                clauses.append(f"DATE >= {since_ms}")
            if box_type is not None:
                clauses.append(f"TYPE = {box_type}")
            selection = " AND ".join(clauses) or None
            rows = self._rows("sms", selection=selection, sort_order="DATE DESC")

        messages: list[dict[str, Any]] = []
        needle = query.lower()
        needle_digits = _phone_digits(query)
        for row in rows:
            address = str(row.get("address") or "").strip()
            body = str(row.get("body") or "").strip()
            if needle:
                address_match = needle in address.lower() or bool(
                    needle_digits and needle_digits in _phone_digits(address)
                )
                if needle not in body.lower() and not address_match:
                    continue
            messages.append(
                {
                    "id": str(row.get("id") or ""),
                    "address": address or None,
                    "date": _ms_to_iso(row.get("date")),
                    "type": _SMS_TYPE_LABELS.get(_as_int(row.get("type"), 0), "autre"),
                    "read": _as_bool(row.get("read")),
                    "thread_id": str(row.get("thread_id") or "") or None,
                    "body": body[:500],
                }
            )
            if len(messages) >= limit:
                break
        result = {
            "action": action,
            "query": query or None,
            "box": box,
            "since_days": since_days,
            "count": len(messages),
            "messages": messages,
            "source": "android-sms-cache" if cached else "android-sms",
        }
        if cached:
            result["cached"] = True
        if cache_stale:
            result["cache_stale"] = True
        return sanitize_result(result, self.cfg.max_tool_output)


def build_personal_data_tools(
    cfg: Config,
    env: Any,
    backend: AndroidContentBackend | None = None,
    cache: Any | None = None,
) -> list[Any]:
    """Construit les outils Android de lecture, ou [] hors APK."""
    if getattr(env, "platform", "") != "android_app":
        return []
    if cache is None and getattr(cfg, "personal_cache_enabled", False):
        data_dir = str(getattr(env, "app_data_dir", "") or "").strip()
        if data_dir:
            try:
                from ..personal_cache import PersonalCache

                cache_path = Path(data_dir) / Path(cfg.personal_cache_file).name
                cache = PersonalCache(
                    cache_path,
                    enabled=bool(cfg.personal_cache_enabled),
                )
                cache.initialize()
            except Exception:
                cache = None
    return [
        ContactsTool(cfg, backend, cache),
        CalendarTool(cfg, backend, cache),
        SmsTool(cfg, backend, cache),
    ]
