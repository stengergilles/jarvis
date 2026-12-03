from __future__ import annotations

import re
from typing import Any

from .text import normalize


class ResponsePlanner:
    """Transforme des données d'outil en réponse française, sans LLM.

    Les outils restent la source de vérité : ils renvoient des champs
    structurés. Ce module ne fait que choisir une tournure et un format. Il ne
    décide jamais d'exécuter une action et ne remplace pas le LLM.
    """

    _SNOW_RE = re.compile(r"\b(?:neige|neiger|neigera|enneigement)\b")
    _MULTI_INTENT_RE = re.compile(
        r"\b(?:et|puis|ensuite|aussi|egalement|mais|ainsi que)\b"
    )
    _PHONE_READ_PATTERNS = {
        "battery": re.compile(
            r"\b(?:batterie|alimentation|alim|autonomie|niveau de charge|"
            r"pourcentage de batterie)\b"
        ),
        "wifi": re.compile(
            r"\b(?:wifi|wi\s*fi|reseau|adresse ip|ip|connexion|ssid)\b"
        ),
        "location": re.compile(
            r"\b(?:ou suis je|ou je suis|ou je me trouve|"
            r"ou est ce que je (?:suis|me trouve)|"
            r"ou me trouve je|position|localisation|localiser|"
            r"gps|coordonnees)\b"
        ),
    }

    def phone_read_action(self, user_text: str) -> str | None:
        """Retourne l'unique lecture téléphone demandée, sinon ``None``.

        La détection est volontairement conservatrice : une formulation avec
        ``et``/``puis``/``aussi`` ou plusieurs intentions téléphone repart vers
        le LLM. Cela évite de répondre seulement à la batterie quand
        l'utilisateur demande aussi le Wi-Fi.
        """
        low = normalize(user_text)
        if not low or self._MULTI_INTENT_RE.search(low):
            return None
        matches = [
            action
            for action, pattern in self._PHONE_READ_PATTERNS.items()
            if pattern.search(low)
        ]
        if len(matches) != 1:
            return None
        return matches[0]

    def render(
        self,
        tool_name: str,
        args: dict[str, Any],
        result: dict[str, Any],
        user_text: str = "",
    ) -> str | None:
        if not isinstance(result, dict) or result.get("error"):
            return None
        if tool_name == "weather":
            return self._weather(result, user_text)
        if tool_name == "phone":
            action = str(args.get("action") or "").strip().lower()
            if action == "battery":
                return self._battery(result)
            if action == "wifi":
                return self._wifi(result)
            if action == "location":
                return self._location(result)
        return None

    # ------------------------------------------------------------------
    # Météo
    # ------------------------------------------------------------------
    def _weather(self, result: dict[str, Any], user_text: str) -> str:
        answer = str(result.get("answer") or "").strip()
        if answer:
            return answer
        location = str(result.get("location") or "la zone demandée")
        wants_snow = bool(self._SNOW_RE.search(normalize(user_text))) or str(
            result.get("field") or ""
        ).lower() == "snow"
        action = str(result.get("action") or "").strip().lower()
        if action == "forecast" or isinstance(result.get("forecast"), list):
            forecast = result.get("forecast") or []
            lines: list[str] = []
            for item in forecast:
                if not isinstance(item, dict):
                    continue
                lines.append(
                    self._weather_day(
                        location,
                        item,
                        wants_snow=wants_snow,
                        prefix=str(item.get("date") or "jour"),
                    )
                )
            if not lines:
                return "Je ne sais pas : aucune prévision disponible."
            return "\n".join(lines)

        weather = result.get("weather")
        if not isinstance(weather, dict):
            weather = result
        return self._weather_day(
            location,
            weather,
            wants_snow=wants_snow,
            prefix="",
        )

    def _weather_day(
        self,
        location: str,
        item: dict[str, Any],
        *,
        wants_snow: bool,
        prefix: str,
    ) -> str:
        condition = str(item.get("condition") or "condition inconnue")
        temp = item.get("temperature_c")
        feels = item.get("feels_like_c")
        humidity = item.get("humidity_pct")
        wind = item.get("wind_kmh")
        precip = item.get("precip_probability_pct")
        snow = item.get("snow_probability_pct")
        date_prefix = f"{prefix} : " if prefix else ""
        if wants_snow:
            if snow is None:
                return (
                    f"{date_prefix}Je ne sais pas : la météo à {location} "
                    "ne fournit pas de probabilité de neige."
                )
            return (
                f"{date_prefix}Probabilité de neige à {location} : {snow} %. "
                f"Condition simulée : {condition}"
                + (f", {temp} °C" if temp is not None else "")
                + "."
            )

        parts = [f"{date_prefix}Météo à {location} : {condition}"]
        if temp is not None:
            parts.append(f"{temp} °C")
        if feels is not None and feels != temp:
            parts.append(f"ressenti {feels} °C")
        if humidity is not None:
            parts.append(f"humidité {humidity} %")
        if wind is not None:
            parts.append(f"vent {wind} km/h")
        if precip is not None:
            parts.append(f"risque de précipitations {precip} %")
        return ", ".join(parts) + "."

    # ------------------------------------------------------------------
    # Téléphone (lectures)
    # ------------------------------------------------------------------
    def _battery(self, result: dict[str, Any]) -> str:
        level = result.get("level")
        status = str(result.get("status_fr") or "").strip()
        plugged = str(result.get("plugged_fr") or "").strip()
        if level is None and not status:
            return "Batterie : informations indisponibles."
        text = f"Batterie à {level} %" if level is not None else "Batterie"
        if status:
            text += f", {status}"
        if plugged and plugged != "branchement inconnu":
            text += f", appareil {plugged}"
        temp = result.get("temperature_c")
        if temp is not None:
            text += f" · {temp} °C"
        return text + "."

    def _wifi(self, result: dict[str, Any]) -> str:
        network_type = str(result.get("network_type") or "").lower()
        if result.get("network_available") is False or (
            network_type in {"", "none"} and not result.get("ip")
        ):
            return (
                "Aucun réseau actif : Wi-Fi coupé et données mobiles "
                "indisponibles."
            )
        ssid = result.get("wifi_ssid") or result.get("ssid")
        ip = result.get("ip")
        gateway = result.get("gateway")
        if network_type == "wifi" or (not network_type and ssid):
            label = "Wi-Fi" + (f" {ssid}" if ssid else "")
        elif network_type == "mobile":
            label = "Données mobiles"
        elif network_type == "ethernet":
            label = "Ethernet"
        elif network_type == "vpn":
            label = "VPN"
        else:
            label = str(result.get("connection") or "Réseau")
        details: list[str] = []
        if ip:
            details.append(f"IP {ip}")
        if gateway:
            details.append(f"passerelle {gateway}")
        if not details:
            return f"{label} : informations indisponibles."
        text = f"{label} : " + ", ".join(details) + "."
        if network_type == "mobile":
            text += " Wi-Fi non connecté."
        note = result.get("note")
        if network_type == "wifi" and note and "SSID" in str(note):
            text += f" {note}"
        return text

    def _location(self, result: dict[str, Any]) -> str:
        lat = result.get("latitude")
        lon = result.get("longitude")
        if lat is None or lon is None:
            return "Position : coordonnées indisponibles."
        accuracy = result.get("accuracy_m")
        suffix = f" (±{accuracy} m)" if accuracy is not None else ""
        return f"Position : {lat}, {lon}{suffix}."


# Verbes et noms d'action qui interdisent le profil de prompt « lectures
# téléphone » : le schéma réduit ne contient que battery/wifi/location.
_PHONE_NON_READ_RE = re.compile(
    r"\b(?:sms|message|appel|appelle|torche|lampe|flash|notification|"
    r"notifie|toast|tts|voix|vibr\w*|volume|luminosite|presse|papier|"
    r"clipboard|ouvre|lance|url|lien|active|desactive|coupe|couper|"
    r"allume|eteins|joue|pause|stop|media|musique|photo|camera)\b"
)


def phone_read_actions(user_text: str) -> tuple[str, ...]:
    """Retourne les lectures téléphone si la demande n'en contient pas d'autre.

    Contrairement à ``ResponsePlanner.phone_read_action``, cette fonction
    accepte plusieurs lectures (« batterie et wifi »). Elle est utilisée pour
    choisir le prompt local ultra-court et son schéma réduit ; dès qu'un verbe
    d'action ou un outil non-lecture apparaît, on revient au profil compact
    complet.
    """
    low = normalize(user_text)
    if not low or _PHONE_NON_READ_RE.search(low):
        return ()
    matches = tuple(
        action
        for action, pattern in ResponsePlanner._PHONE_READ_PATTERNS.items()
        if pattern.search(low)
    )
    return matches
