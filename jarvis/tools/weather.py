from __future__ import annotations

import copy
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Callable

from ..config import Config
from ..net import urlopen
from ..safety import SAFE

_GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
_DEFAULT_TIMEOUT = 8.0
_DEFAULT_DAYS = 5
_MAX_DAYS = 7

_WMO_FR = {
    0: "ciel dégagé",
    1: "principalement dégagé",
    2: "partiellement nuageux",
    3: "couvert",
    45: "brouillard",
    48: "brouillard givrant",
    51: "bruine faible",
    53: "bruine modérée",
    55: "bruine dense",
    56: "bruine verglaçante faible",
    57: "bruine verglaçante dense",
    61: "pluie faible",
    63: "pluie modérée",
    65: "pluie forte",
    66: "pluie verglaçante faible",
    67: "pluie verglaçante forte",
    71: "neige faible",
    73: "neige modérée",
    75: "neige forte",
    77: "grains de neige",
    80: "averses de pluie faibles",
    81: "averses de pluie modérées",
    82: "averses de pluie fortes",
    85: "averses de neige faibles",
    86: "averses de neige fortes",
    95: "orage",
    96: "orage avec grêle faible",
    99: "orage avec grêle forte",
}

_LOCAL_WORDS = {
    "ici",
    "here",
    "local",
    "locale",
    "ma position",
    "mon coin",
    "autour de moi",
}
_DAY_WORDS = {
    "aujourd hui",
    "demain",
    "apres demain",
    "hier",
    "today",
    "tomorrow",
    "now",
}


class WeatherError(ValueError):
    """Erreur météo explicite, sans valeur inventée."""


def _fold(value: Any) -> str:
    text = str(value or "").strip().lower()
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _round(value: Any, digits: int = 0) -> float | int | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if digits <= 0:
        return int(round(number))
    return round(number, digits)


def _condition(code: Any) -> str:
    try:
        return _WMO_FR.get(int(code), "condition inconnue")
    except (TypeError, ValueError):
        return "condition inconnue"


def _default_fetch_json(url: str, timeout: float) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Jarvis/0.2.75 (météo; usage personnel)",
            "Accept": "application/json",
        },
    )
    payload = b""
    last_error: Exception | None = None
    for attempt in range(2):
        try:
            with urlopen(request, timeout=timeout) as response:
                payload = response.read()
            last_error = None
            break
        except (urllib.error.URLError, OSError) as exc:
            last_error = exc
            if attempt == 0:
                time.sleep(0.5)
    if last_error is not None:
        raise WeatherError(
            f"service météo indisponible: {last_error}"
        ) from last_error
    try:
        data = json.loads(payload.decode("utf-8"))
    except Exception as exc:
        raise WeatherError("réponse météo illisible") from exc
    if not isinstance(data, dict):
        raise WeatherError("réponse météo invalide")
    if data.get("error"):
        reason = str(data.get("reason") or "erreur Open-Meteo")
        raise WeatherError(reason)
    return data


@dataclass(frozen=True)
class WeatherLocation:
    name: str
    country: str
    admin1: str
    latitude: float
    longitude: float
    timezone: str = "auto"

    @property
    def label(self) -> str:
        return self.name or self.admin1 or "lieu demandé"


@dataclass(frozen=True)
class _GeoResult:
    location: WeatherLocation
    source_url: str


def _parse_day(value: Any, *, today: date | None = None) -> date:
    current = today or datetime.now().astimezone().date()
    raw = str(value or "").strip()
    if not raw:
        return current
    try:
        parsed = date.fromisoformat(raw)
    except ValueError:
        parsed = None
    if parsed is not None:
        return parsed
    low = _fold(raw)
    if low in {"today", "aujourd hui", "maintenant", "now", "ce jour"}:
        return current
    if low in {"demain", "tomorrow"}:
        return current + timedelta(days=1)
    if low in {"apres demain", "after tomorrow"}:
        return current + timedelta(days=2)
    if low in {"hier", "yesterday"}:
        return current - timedelta(days=1)
    raise WeatherError(
        f"date non reconnue: {raw!r} (utilise une date ISO ou aujourd'hui/demain)"
    )


def _date_fr(value: Any) -> str:
    try:
        return date.fromisoformat(str(value)).strftime("%d/%m/%Y")
    except ValueError:
        return str(value or "")


class WeatherService:
    """Client Open-Meteo sans clé, avec cache court et lieu explicite."""

    def __init__(
        self,
        cfg: Config,
        *,
        fetcher: Callable[[str, float], dict[str, Any]] | None = None,
    ) -> None:
        self.cfg = cfg
        self.timeout = float(
            getattr(cfg, "weather_timeout", _DEFAULT_TIMEOUT)
        )
        self.ttl_seconds = max(
            0, int(getattr(cfg, "weather_ttl_seconds", 600))
        )
        self.default_days = max(
            1,
            min(
                _MAX_DAYS,
                int(getattr(cfg, "weather_forecast_days", _DEFAULT_DAYS)),
            ),
        )
        self._fetcher = fetcher or _default_fetch_json
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._geo_cache: dict[str, WeatherLocation] = {}

    def current(
        self,
        location: str,
        *,
        date_text: str = "",
    ) -> dict[str, Any]:
        if date_text:
            requested = _parse_day(date_text)
            today = datetime.now().astimezone().date()
            if requested < today:
                raise WeatherError("la météo passée n'est pas disponible")
            if requested > today:
                return self.forecast(
                    location, date_text=date_text, days=1
                )
        cache_key = f"current|{_fold(location)}|{date_text}"
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached
        geo = self._geocode(location)
        data = self._forecast_payload(geo.location, days=1)
        current = data.get("current")
        if not isinstance(current, dict):
            raise WeatherError("données météo actuelles absentes")
        daily = data.get("daily")
        current_time = str(current.get("time") or "")
        current_date = current_time[:10] if len(current_time) >= 10 else ""
        daily_index = 0
        if isinstance(daily, dict):
            daily_times = daily.get("time")
            if isinstance(daily_times, list) and current_date in daily_times:
                daily_index = daily_times.index(current_date)
        weather = self._current_weather(
            geo.location,
            current,
            daily,
            daily_index,
            date_text=current_date,
        )
        summary = self._format_current(geo.location, weather)
        payload = {
            "action": "current",
            "location": geo.location.label,
            "location_requested": location,
            "country": geo.location.country,
            "admin1": geo.location.admin1,
            "latitude": geo.location.latitude,
            "longitude": geo.location.longitude,
            "timezone": data.get("timezone") or geo.location.timezone,
            "source": "Open-Meteo",
            "source_url": geo.source_url,
            "weather": weather,
            "summary_fr": summary,
            "answer": summary,
            "is_live": True,
        }
        self._cache_put(cache_key, payload)
        return payload

    def forecast(
        self,
        location: str,
        *,
        date_text: str = "",
        days: int | None = None,
    ) -> dict[str, Any]:
        requested_days = max(
            1, min(_MAX_DAYS, int(days if days is not None else self.default_days))
        )
        cache_key = f"forecast|{_fold(location)}|{date_text}|{requested_days}"
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached
        geo = self._geocode(location)
        today = datetime.now().astimezone().date()
        offset = 0
        if date_text:
            requested = _parse_day(date_text)
            if requested < today:
                raise WeatherError("la météo passée n'est pas disponible")
            offset = (requested - today).days
            if offset > _MAX_DAYS - 1:
                raise WeatherError(
                    f"prévisions limitées à {_MAX_DAYS} jours"
                )
            requested_days = max(1, min(_MAX_DAYS - offset, requested_days))
        fetch_days = min(_MAX_DAYS, max(requested_days + offset, 1))
        data = self._forecast_payload(geo.location, days=fetch_days)
        daily = data.get("daily")
        if not isinstance(daily, dict):
            raise WeatherError("prévisions météo absentes")
        times = daily.get("time")
        if not isinstance(times, list) or not times:
            raise WeatherError("dates de prévision absentes")
        selected: list[dict[str, Any]] = []
        for index in range(offset, min(len(times), offset + requested_days)):
            item = self._daily_weather(daily, index)
            if item is not None:
                selected.append(item)
        if not selected:
            raise WeatherError("aucune prévision disponible pour cette date")
        summary = self._format_forecast(geo.location, selected)
        payload = {
            "action": "forecast",
            "location": geo.location.label,
            "location_requested": location,
            "country": geo.location.country,
            "admin1": geo.location.admin1,
            "latitude": geo.location.latitude,
            "longitude": geo.location.longitude,
            "timezone": data.get("timezone") or geo.location.timezone,
            "source": "Open-Meteo",
            "source_url": geo.source_url,
            "forecast": selected,
            "summary_fr": summary,
            "answer": summary,
            "is_live": True,
        }
        self._cache_put(cache_key, payload)
        return payload

    def _cache_get(self, key: str) -> dict[str, Any] | None:
        if self.ttl_seconds <= 0:
            return None
        cached = self._cache.get(key)
        if cached is None:
            return None
        if time.monotonic() - cached[0] >= self.ttl_seconds:
            return None
        result = copy.deepcopy(cached[1])
        result["cached"] = True
        return result

    def _cache_put(self, key: str, payload: dict[str, Any]) -> None:
        payload["cached"] = False
        if self.ttl_seconds > 0:
            self._cache[key] = (time.monotonic(), copy.deepcopy(payload))

    def _geocode(self, location: str) -> _GeoResult:
        raw = str(location or "").strip()
        if not raw:
            raise WeatherError("lieu manquant")
        low = _fold(raw)
        if low in _LOCAL_WORDS:
            raise WeatherError("précise une ville ou un lieu")
        cached = self._geo_cache.get(low)
        if cached is not None:
            return _GeoResult(
                location=cached,
                source_url=(
                    _GEOCODING_URL
                    + "?"
                    + urllib.parse.urlencode(
                        {"name": raw, "count": 1, "language": "fr", "format": "json"}
                    )
                ),
            )
        params = {
            "name": raw,
            "count": 5,
            "language": "fr",
            "format": "json",
        }
        url = _GEOCODING_URL + "?" + urllib.parse.urlencode(params)
        data = self._fetcher(url, self.timeout)
        rows = data.get("results")
        if not isinstance(rows, list) or not rows:
            raise WeatherError(f"lieu introuvable: {raw}")
        for row in rows:
            if not isinstance(row, dict):
                continue
            try:
                latitude = float(row.get("latitude"))
                longitude = float(row.get("longitude"))
            except (TypeError, ValueError):
                continue
            result = WeatherLocation(
                name=str(row.get("name") or raw).strip(),
                country=str(row.get("country") or "").strip(),
                admin1=str(row.get("admin1") or "").strip(),
                latitude=latitude,
                longitude=longitude,
                timezone=str(row.get("timezone") or "auto").strip(),
            )
            self._geo_cache[low] = result
            return _GeoResult(location=result, source_url=url)
        raise WeatherError(f"lieu introuvable: {raw}")

    def _forecast_payload(
        self, location: WeatherLocation, *, days: int
    ) -> dict[str, Any]:
        params = {
            "latitude": location.latitude,
            "longitude": location.longitude,
            "current": (
                "temperature_2m,relative_humidity_2m,apparent_temperature,"
                "precipitation,weather_code,wind_speed_10m"
            ),
            "daily": (
                "weather_code,temperature_2m_max,temperature_2m_min,"
                "precipitation_probability_max,precipitation_sum,"
                "wind_speed_10m_max"
            ),
            "timezone": "auto",
            "forecast_days": max(1, min(_MAX_DAYS, int(days))),
        }
        url = _FORECAST_URL + "?" + urllib.parse.urlencode(params)
        return self._fetcher(url, self.timeout)

    @staticmethod
    def _current_weather(
        location: WeatherLocation,
        current: dict[str, Any],
        daily: Any,
        index: int,
        *,
        date_text: str = "",
    ) -> dict[str, Any]:
        code = current.get("weather_code")
        weather = {
            "date": date_text
            or datetime.now().astimezone().date().isoformat(),
            "time": str(current.get("time") or ""),
            "condition": _condition(code),
            "weather_code": code,
            "temperature_c": _round(current.get("temperature_2m"), 1),
            "feels_like_c": _round(current.get("apparent_temperature"), 1),
            "humidity_pct": _round(current.get("relative_humidity_2m")),
            "precipitation_mm": _round(current.get("precipitation"), 1),
            "wind_kmh": _round(current.get("wind_speed_10m"), 1),
        }
        if isinstance(daily, dict):
            precip = daily.get("precipitation_probability_max")
            if isinstance(precip, list) and index < len(precip):
                weather["precip_probability_pct"] = _round(precip[index])
                weather["precip_probability_scope"] = "aujourd'hui"
            temp_max = daily.get("temperature_2m_max")
            temp_min = daily.get("temperature_2m_min")
            if isinstance(temp_max, list) and index < len(temp_max):
                weather["temperature_max_c"] = _round(temp_max[index], 1)
            if isinstance(temp_min, list) and index < len(temp_min):
                weather["temperature_min_c"] = _round(temp_min[index], 1)
        weather["summary_fr"] = _format_day(location, weather)
        return weather

    @staticmethod
    def _daily_weather(
        daily: dict[str, Any], index: int
    ) -> dict[str, Any] | None:
        times = daily.get("time")
        if not isinstance(times, list) or index >= len(times):
            return None

        def value(key: str) -> Any:
            rows = daily.get(key)
            if isinstance(rows, list) and index < len(rows):
                return rows[index]
            return None

        code = value("weather_code")
        item = {
            "date": str(times[index]),
            "date_fr": _date_fr(times[index]),
            "condition": _condition(code),
            "weather_code": code,
            "temperature_max_c": _round(value("temperature_2m_max"), 1),
            "temperature_min_c": _round(value("temperature_2m_min"), 1),
            "precip_probability_pct": _round(
                value("precipitation_probability_max")
            ),
            "precipitation_mm": _round(value("precipitation_sum"), 1),
            "wind_kmh": _round(value("wind_speed_10m_max"), 1),
        }
        item["summary_fr"] = _format_day(None, item)
        return item

    @staticmethod
    def _format_current(
        location: WeatherLocation, weather: dict[str, Any]
    ) -> str:
        return _format_day(location, weather)

    @staticmethod
    def _format_forecast(
        location: WeatherLocation, forecast: list[dict[str, Any]]
    ) -> str:
        lines = [f"Prévisions à {location.label} :"]
        for item in forecast:
            lines.append(
                f"- {item.get('date_fr') or item.get('date')} : "
                f"{item.get('condition')}, "
                f"{item.get('temperature_min_c')}–"
                f"{item.get('temperature_max_c')} °C, "
                f"pluie {item.get('precip_probability_pct')} %, "
                f"vent {item.get('wind_kmh')} km/h."
            )
        return "\n".join(lines)


def _format_day(
    location: WeatherLocation | None, item: dict[str, Any]
) -> str:
    label = location.label if location is not None else ""
    condition = str(item.get("condition") or "condition inconnue")
    temp = item.get("temperature_c")
    feels = item.get("feels_like_c")
    humidity = item.get("humidity_pct")
    wind = item.get("wind_kmh")
    precip = item.get("precip_probability_pct")
    parts: list[str] = []
    if label:
        parts.append(f"À {label}")
    parts.append(condition)
    if temp is not None:
        parts.append(f"{temp} °C")
    if feels is not None and feels != temp:
        parts.append(f"ressenti {feels} °C")
    if humidity is not None:
        parts.append(f"humidité {humidity} %")
    if wind is not None:
        parts.append(f"vent {wind} km/h")
    if precip is not None:
        scope = str(item.get("precip_probability_scope") or "").strip()
        if scope:
            parts.append(f"risque de précipitations {scope} {precip} %")
        else:
            parts.append(f"risque de précipitations {precip} %")
    return ", ".join(parts) + "."


class WeatherTool:
    name = "weather"
    description = (
        "Météo réelle actuelle ou prévisions via Open-Meteo, en lecture seule. "
        "Un lieu explicite est requis. Si location est absent, demande une "
        "ville ; ne suppose jamais Paris."
    )
    parameters = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["current", "forecast"],
                "description": "current=météo actuelle, forecast=prévisions.",
            },
            "location": {
                "type": "string",
                "description": "Ville ou lieu explicite (ex. Paris, Lyon, Bruxelles).",
            },
            "date": {
                "type": "string",
                "description": (
                    "Date ISO (AAAA-MM-JJ) ou aujourd'hui/demain ; "
                    "facultatif."
                ),
            },
            "days": {
                "type": "integer",
                "minimum": 1,
                "maximum": 7,
                "description": "Nombre de jours de prévision, 5 par défaut.",
            },
        },
        "required": [],
        "additionalProperties": False,
    }
    read_parameters = parameters

    def __init__(
        self,
        cfg: Config,
        *,
        service: WeatherService | None = None,
    ) -> None:
        self.cfg = cfg
        self.service = service or WeatherService(cfg)

    def risk(self, args: dict[str, Any]) -> tuple[str, str]:
        return SAFE, "lecture météo en ligne"

    def execute(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action") or "current").strip().lower()
        location = str(args.get("location") or "").strip()
        date_text = str(args.get("date") or "").strip()
        if action not in {"current", "forecast"}:
            return {
                "outcome": "error",
                "error": f"action météo inconnue: {action}",
            }
        if not location:
            return {
                "outcome": "needs_location",
                "needs_location": True,
                "answer": "Quelle ville ou quel lieu ?",
                "message": "Précise une ville : je ne suppose pas la localisation.",
                "is_live": True,
            }
        try:
            days = int(args.get("days") or self.service.default_days)
        except (TypeError, ValueError):
            days = self.service.default_days
        try:
            if action == "forecast":
                payload = self.service.forecast(
                    location, date_text=date_text, days=days
                )
            else:
                payload = self.service.current(
                    location, date_text=date_text
                )
        except WeatherError as exc:
            return {
                "outcome": "error",
                "error": str(exc),
                "location_requested": location,
                "is_live": True,
            }
        except Exception as exc:
            return {
                "outcome": "error",
                "error": f"service météo indisponible: {exc}",
                "location_requested": location,
                "is_live": True,
            }
        payload["outcome"] = "ok"
        return payload
