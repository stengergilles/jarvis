from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable

from ..config import Config
from ..safety import CONFIRM, DANGER, SAFE, DENIED
from .common import read_sysfs, run_command, sanitize_result

_PACKAGE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$")
_NUMBER_RE = re.compile(r"^\+?[0-9 ()-]{3,30}$")
_URL_RE = re.compile(r"^https?://", re.I)


def _normalize_phone_number(value: str) -> str:
    """Réduit un numéro à sa forme internationale sans séparateurs."""
    digits = re.sub(r"[^0-9+]", "", str(value)).strip("+")
    if digits.startswith("00"):
        digits = digits[2:]
    if digits.startswith("0"):
        digits = "33" + digits[1:]
    return digits


def _is_trusted_phone(value: str, trusted: str) -> bool:
    normalized = _normalize_phone_number(value)
    target = _normalize_phone_number(trusted)
    return bool(normalized and target and normalized == target)


class PhoneError(RuntimeError):
    pass


@dataclass
class PhoneAction:
    name: str
    description: str
    risk: str
    run: Callable[[dict[str, Any]], dict[str, Any]]
    needs_app: bool = True
    needs_command: str | None = None
    available_without_app: bool = False


class PhoneTool:
    name = "phone"

    def __init__(self, cfg: Config, env: Any) -> None:
        self.cfg = cfg
        self.env = env
        self.trusted_phone_number = str(
            getattr(cfg, "trusted_phone_number", "+33622562247")
        ).strip()
        self._all_actions = self._build_actions()
        self.actions: dict[str, PhoneAction] = {
            name: action
            for name, action in self._all_actions.items()
            if self._is_available(action)
        }

    # ------------------------------------------------------------------
    # Catalogue
    # ------------------------------------------------------------------
    def _build_actions(self) -> dict[str, PhoneAction]:
        return {
            "battery": PhoneAction(
                "battery",
                "niveau et état de la batterie",
                SAFE,
                self._battery,
                needs_app=False,
                available_without_app=True,
            ),
            "wifi": PhoneAction(
                "wifi",
                "IP et réseau actif (Wi-Fi, mobile, VPN)",
                SAFE,
                self._wifi,
                needs_app=False,
                available_without_app=True,
            ),
            "open_url": PhoneAction(
                "open_url",
                "ouvre une URL (value=URL)",
                CONFIRM,
                self._open_url,
                needs_app=False,
                available_without_app=True,
            ),
            "open_app": PhoneAction(
                "open_app",
                "lance une app (value=package, ex: com.google.android.youtube)",
                CONFIRM,
                self._open_app,
                needs_app=False,
                available_without_app=True,
            ),
            "torch": PhoneAction(
                "torch",
                "torche on/off (value=on|off)",
                CONFIRM,
                self._torch,
                needs_command="termux-torch",
            ),
            "vibrate": PhoneAction(
                "vibrate",
                "vibration (value=durée ms, défaut 300)",
                SAFE,
                self._vibrate,
                needs_command="termux-vibrate",
            ),
            "toast": PhoneAction(
                "toast",
                "affiche un petit message (value=texte)",
                SAFE,
                self._toast,
                needs_command="termux-toast",
            ),
            "notify": PhoneAction(
                "notify",
                "notification Android (value=texte, extra=titre)",
                SAFE,
                self._notify,
                needs_command="termux-notification",
            ),
            "clipboard_get": PhoneAction(
                "clipboard_get",
                "lit le presse-papiers",
                CONFIRM,
                self._clipboard_get,
                needs_command="termux-clipboard-get",
            ),
            "clipboard_set": PhoneAction(
                "clipboard_set",
                "écrit dans le presse-papiers (value=texte)",
                CONFIRM,
                self._clipboard_set,
                needs_command="termux-clipboard-set",
            ),
            "volume": PhoneAction(
                "volume",
                "règle le volume (value=0-100, extra=music|ring|alarm|notification|call)",
                CONFIRM,
                self._volume,
                needs_command="termux-volume",
            ),
            "brightness": PhoneAction(
                "brightness",
                "règle la luminosité (value=0-100)",
                CONFIRM,
                self._brightness,
                needs_command="termux-brightness",
            ),
            "wifi_toggle": PhoneAction(
                "wifi_toggle",
                "active/désactive le Wi-Fi (value=on|off)",
                CONFIRM,
                self._wifi_toggle,
                needs_command="termux-wifi-enable",
            ),
            "sms": PhoneAction(
                "sms",
                "envoie un SMS (value=numéro, extra=message)",
                DANGER,
                self._sms,
                needs_command="termux-sms-send",
            ),
            "call": PhoneAction(
                "call",
                "appelle un numéro (value=numéro)",
                DANGER,
                self._call,
                needs_command="termux-telephony-call",
            ),
            "location": PhoneAction(
                "location",
                "position GPS/réseau",
                CONFIRM,
                self._location,
                needs_command="termux-location",
            ),
            "tts": PhoneAction(
                "tts",
                "lit un texte à voix haute (value=texte)",
                SAFE,
                self._tts,
                needs_command="termux-tts-speak",
            ),
            "media": PhoneAction(
                "media",
                "contrôle la lecture (value=play|pause|stop|info)",
                CONFIRM,
                self._media,
                needs_command="termux-media-player",
            ),
        }

    def _is_available(self, action: PhoneAction) -> bool:
        if action.name == "open_url":
            return (
                self.env.has_command("termux-open-url")
                or self.env.has_command("termux-open")
                or self.env.has_command("am")
            )
        if action.name == "open_app":
            return (
                self.env.has_command("am")
                or self.env.has_command("monkey")
                or self.env.has_command("cmd")
            )
        if action.needs_app and not self.env.termux_api_app:
            return False
        if action.needs_command and not self.env.has_command(action.needs_command):
            return False
        return True

    def schema(self) -> dict[str, Any] | None:
        if not self.actions:
            return None
        names = list(self.actions.keys())
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": (
                    "Contrôle le téléphone. Actions: " + ", ".join(names) + ". "
                    "wifi=IP et réseau actif (Wi-Fi ou mobile, lecture); "
                    "wifi_toggle=on/off; "
                    "notify: value=corps, extra=titre; tts: value=texte à lire; "
                    "clipboard_get lit le presse-papiers; clipboard_set: "
                    "value=texte à copier; "
                    "sms: value=numéro, extra=message; call: value=numéro. "
                    "SMS et appels: un contact connu ou la cible de confiance "
                    "configurée est autorisé."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": names,
                            "description": (
                                "wifi lit l'IP et le réseau actif; "
                                "wifi_toggle active/coupe; "
                                "notify value=corps extra=titre; tts lit value; "
                                "clipboard_set value=texte; clipboard_get lit."
                            ),
                        },
                        "value": {
                            "type": "string",
                            "description": (
                                "URL, package, texte, on/off, numéro ou 0-100; "
                                "corps pour notify; texte pour tts ou clipboard_set."
                            ),
                        },
                        "extra": {
                            "type": "string",
                            "description": "Titre notify, flux audio ou message SMS.",
                        },
                    },
                    "required": ["action"],
                },
            },
        }

    def _reduced_schema(
        self,
        names: list[str],
        *,
        description: str,
        with_arguments: bool,
    ) -> dict[str, Any]:
        properties: dict[str, Any] = {
            "action": {
                "type": "string",
                "enum": names,
            }
        }
        if with_arguments:
            properties["value"] = {"type": "string"}
            properties["extra"] = {"type": "string"}
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": description,
                "parameters": {
                    "type": "object",
                    "properties": properties,
                    "required": ["action"],
                },
            },
        }

    def compact_schema(self) -> dict[str, Any] | None:
        """Schéma court pour le prompt compact, avec toutes les actions."""
        if not self.actions:
            return None
        return self._reduced_schema(
            list(self.actions.keys()),
            description=(
                "Téléphone. battery=lecture batterie; wifi=IP/réseau; "
                "location=position; notify value=corps extra=titre; "
                "tts value=texte; sms value=numéro extra=message; "
                "call value=numéro; open_app value=package; open_url value=URL."
            ),
            with_arguments=True,
        )

    def read_schema(self) -> dict[str, Any] | None:
        """Schéma minimal des trois lectures, pour le prompt ~350 tokens."""
        if not self.actions:
            return None
        names = [
            name
            for name in ("battery", "wifi", "location")
            if name in self.actions
        ]
        if not names:
            return None
        return self._reduced_schema(
            names,
            description="Téléphone: batterie, wifi, position.",
            with_arguments=False,
        )

    # ------------------------------------------------------------------
    # Risque / exécution
    # ------------------------------------------------------------------
    def _check_phone_target(
        self, number: str, action_label: str
    ) -> tuple[bool, str]:
        """Vérifie si une cible SMS/appel est autorisée.

        La classe de base ne connaît que le numéro de confiance. L'APK Android
        surcharge ce contrôle pour accepter aussi tout contact connu du
        répertoire, après lecture locale du provider Contacts.
        """
        if _is_trusted_phone(number, self.trusted_phone_number):
            return True, "cible de confiance"
        return (
            False,
            f"numéro non autorisé pour un {action_label}: seule la cible de "
            "confiance est autorisée",
        )

    def risk(self, args: dict[str, Any]) -> tuple[str, str]:
        action_name = str(args.get("action", "")).strip()
        action = self.actions.get(action_name)
        if action is None:
            return DENIED, f"action indisponible ou inconnue: {action_name}"

        value = str(args.get("value", "")).strip()
        extra = str(args.get("extra", "")).strip()

        if action_name == "open_url" and not _URL_RE.match(value):
            return DENIED, "URL http(s) attendue"
        if action_name == "open_app" and not _PACKAGE_RE.match(value):
            return DENIED, "nom de package Android attendu"
        if action_name in {"torch", "wifi_toggle"} and value.lower() not in {
            "on",
            "off",
            "1",
            "0",
            "true",
            "false",
        }:
            return DENIED, "valeur on/off attendue"
        if action_name in {"volume", "brightness"}:
            if not value.isdigit() or not 0 <= int(value) <= 100:
                return DENIED, "valeur 0-100 attendue"
        if action_name == "sms":
            if not _NUMBER_RE.match(value):
                return DENIED, "numéro de téléphone attendu (value)"
            allowed, reason = self._check_phone_target(value, "SMS")
            if not allowed:
                return DENIED, reason
            if not extra:
                return DENIED, "message SMS attendu (extra)"
        if action_name == "call":
            if not _NUMBER_RE.match(value):
                return DENIED, "numéro de téléphone attendu"
            allowed, reason = self._check_phone_target(value, "appel")
            if not allowed:
                return DENIED, reason
        if action_name in {"clipboard_set", "tts", "toast", "notify"} and not value:
            return DENIED, "texte attendu (value)"
        if action_name == "notify" and not extra:
            extra = "Jarvis"
        if action_name == "media" and value.lower() not in {
            "play",
            "pause",
            "stop",
            "info",
            "next",
            "previous",
        }:
            return DENIED, "valeur media attendue: play|pause|stop|info"

        return action.risk, action.description

    def execute(self, args: dict[str, Any]) -> dict[str, Any]:
        action_name = str(args.get("action", "")).strip()
        action = self.actions.get(action_name)
        if action is None:
            return {"error": f"action indisponible: {action_name}"}
        try:
            result = action.run(args)
        except PhoneError as exc:
            return {"error": str(exc)}
        except Exception as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}
        if not isinstance(result, dict):
            result = {"result": result}
        return sanitize_result(result, self.cfg.max_tool_output)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _run_api(self, command: str, args: list[str] | None = None, timeout: int = 8):
        if not self.env.has_command(command):
            raise PhoneError(f"commande absente: {command}")
        code, out, err = run_command([command, *(args or [])], timeout=timeout)
        if code != 0:
            detail = (err or out).strip()
            if "not found" in detail.lower() or "termux:api" in detail.lower():
                detail += " (installe l'app Termux:API)"
            raise PhoneError(f"{command} a échoué: {detail or 'code ' + str(code)}")
        text = out.strip()
        # Plusieurs commandes Termux:API renvoient une erreur JSON avec
        # un code de sortie 0 (ex: permission WRITE_SETTINGS). Sans ce
        # contrôle, l'outil annoncerait un faux succès.
        try:
            parsed = json.loads(text)
        except Exception:
            parsed = None
        if isinstance(parsed, dict) and parsed.get("error"):
            raise PhoneError(f"{command}: {parsed['error']}")
        return text

    def _run_api_json(self, command: str, args: list[str] | None = None) -> Any:
        raw = self._run_api(command, args)
        try:
            return json.loads(raw)
        except Exception:
            return raw

    def _battery(self, args: dict[str, Any]) -> dict[str, Any]:
        if self.env.termux_api_app and self.env.has_command("termux-battery-status"):
            try:
                data = self._run_api_json("termux-battery-status")
                if isinstance(data, dict):
                    level = data.get("percentage")
                    labels = _battery_labels(
                        level,
                        data.get("status"),
                        data.get("plugged"),
                    )
                    # On n'expose que les libellés normalisés : le petit modèle
                    # confond facilement "UNPLUGGED" avec "branché".
                    return {
                        "level": level,
                        **labels,
                        "temperature_c": data.get("temperature"),
                        "source": "termux-api",
                    }
            except PhoneError:
                pass

        for base in ("/sys/class/power_supply/battery", "/sys/class/power_supply/bms"):
            capacity = read_sysfs(base + "/capacity")
            if capacity:
                temp = read_sysfs(base + "/temp")
                level = _int_or_none(capacity)
                labels = _battery_labels(
                    level,
                    read_sysfs(base + "/status"),
                    None,
                )
                return {
                    "level": level,
                    **labels,
                    "temperature_c": _int_or_none(temp) / 10 if temp else None,
                    "source": "sysfs",
                }

        code, out, _ = run_command(["/system/bin/dumpsys", "battery"], timeout=5)
        if code == 0 and "level:" in out:
            parsed = _parse_dumpsys_battery(out)
            if parsed:
                labels = _battery_labels(
                    parsed.get("level"),
                    parsed.get("status"),
                    parsed.get("plugged"),
                )
                parsed.pop("status", None)
                parsed.pop("plugged", None)
                parsed["source"] = "dumpsys"
                parsed.update(labels)
                return parsed

        return {
            "error": "batterie indisponible",
            "hint": "Installe Termux:API pour lire la batterie sur cet appareil.",
        }

    def _wifi(self, args: dict[str, Any]) -> dict[str, Any]:
        api_data: dict[str, Any] | None = None
        if self.env.termux_api_app and self.env.has_command("termux-wifi-connectioninfo"):
            try:
                data = self._run_api_json("termux-wifi-connectioninfo")
                if isinstance(data, dict):
                    api_data = data
            except PhoneError:
                pass

        api_ip = str(api_data.get("ip") or "").strip() if api_data else ""
        api_ssid = _clean_ssid(api_data.get("ssid")) if api_data else None
        api_state = str(api_data.get("supplicant_state") or "").upper() if api_data else ""
        disconnected_states = {
            "DISCONNECTED",
            "INACTIVE",
            "SCANNING",
            "DISABLING",
            "DISABLED",
            "UNINITIALIZED",
        }
        api_wifi_connected = bool(
            api_data
            and api_state not in disconnected_states
            and (api_ssid or _usable_ipv4(api_ip))
        )

        if api_wifi_connected and _usable_ipv4(api_ip):
            result: dict[str, Any] = {
                "ssid": api_ssid,
                "ip": api_ip,
                "network_type": "wifi",
                "connection": _connection_label("wifi"),
                "wifi_connected": True,
                "frequency_mhz": api_data.get("frequency") if api_data else None,
                "link_speed_mbps": api_data.get("link_speed") if api_data else None,
                "source": "termux-api",
            }
            if api_ssid is None:
                result["note"] = "SSID indisponible (permission localisation)."
            return result

        code, out, _ = run_command(["ip", "-4", "addr", "show"], timeout=5)
        if code != 0 or not out.strip():
            code, out, _ = run_command(["/system/bin/ip", "-4", "addr", "show"], timeout=5)

        ip_address = None
        interface = None
        candidates: list[tuple[str, str]] = []
        if code == 0:
            current_iface = None
            for line in out.splitlines():
                iface_match = re.match(r"^\d+:\s+([^:@]+)", line)
                if iface_match:
                    current_iface = iface_match.group(1)
                match = re.search(r"inet\s+(\d+\.\d+\.\d+\.\d+)", line)
                if match and current_iface:
                    candidates.append((current_iface, match.group(1)))

        gateway = None
        route_interface = None
        for ip_cmd in ("ip", "/system/bin/ip"):
            code, out, _ = run_command([ip_cmd, "route"], timeout=5)
            if code != 0:
                continue
            default = re.search(r"^\s*default\b[^\n]*", out, re.MULTILINE)
            if not default:
                continue
            line = default.group(0)
            via = re.search(r"\bvia\s+(\d+\.\d+\.\d+\.\d+)", line)
            if via:
                gateway = via.group(1)
            dev = re.search(r"\bdev\s+(\S+)", line)
            if dev:
                route_interface = dev.group(1)
            if gateway or route_interface:
                break

        # L'interface de la route par défaut est la plus fiable. Sinon on
        # préfère le Wi-Fi, puis la première interface non-loopback.
        if route_interface:
            for iface, address in candidates:
                if iface == route_interface and not address.startswith("127."):
                    interface, ip_address = iface, address
                    break
        if ip_address is None:
            for iface, address in candidates:
                if iface != "lo" and not address.startswith("127."):
                    interface, ip_address = iface, address
                    if iface.startswith("wlan"):
                        break
        if ip_address is None and candidates:
            interface, ip_address = candidates[0]

        network_type = _connection_kind(interface)
        connection = _connection_label(network_type)
        if not ip_address and not gateway:
            # « Aucun réseau actif » est un état lisible, pas une panne de
            # l'outil. On renvoie une réponse structurée pour que l'agent
            # puisse expliquer la situation sans « Action impossible ».
            return {
                "interface": interface,
                "ip": None,
                "gateway": None,
                "network_type": "none",
                "connection": _connection_label("none"),
                "wifi_connected": False,
                "network_available": False,
                "source": "ip",
                "note": "Wi-Fi coupé et données mobiles indisponibles.",
            }
        result = {
            "interface": interface,
            "ip": ip_address,
            "gateway": gateway,
            "network_type": network_type,
            "connection": connection,
            "wifi_connected": network_type == "wifi",
            "source": "ip",
        }
        if network_type == "wifi":
            if api_ssid:
                result["ssid"] = api_ssid
            else:
                result["note"] = "SSID indisponible (permission localisation)."
        elif network_type == "mobile":
            result["note"] = "Wi-Fi non connecté ; IP de l'interface mobile."
        elif network_type == "vpn":
            result["note"] = "VPN actif ; IP de l'interface VPN."
        elif api_data:
            result["note"] = "Wi-Fi non connecté ; IP de l'interface active."
        return result

    def _open_url(self, args: dict[str, Any]) -> dict[str, Any]:
        url = _require_value(args)
        if not _URL_RE.match(url):
            raise PhoneError("URL http(s) attendue")

        candidates: list[tuple[str, list[str]]] = []
        if self.env.has_command("termux-open-url"):
            candidates.append(("termux-open-url", ["termux-open-url", url]))
        if self.env.has_command("termux-open"):
            candidates.append(("termux-open", ["termux-open", url]))
        if self.env.has_command("am"):
            candidates.append(
                (
                    "am",
                    ["am", "start", "--user", "0", "-a", "android.intent.action.VIEW", "-d", url],
                )
            )

        errors: list[str] = []
        for label, cmd in candidates:
            code, out, err = run_command(cmd, timeout=10)
            if code == 0 and not _looks_like_android_error(out + err):
                return {"opened": url, "via": label}
            errors.append(f"{label}: {(err or out).strip()[:160]}")
        raise PhoneError("impossible d'ouvrir l'URL. " + " | ".join(errors))

    def _open_app(self, args: dict[str, Any]) -> dict[str, Any]:
        package = _require_value(args)
        if not _PACKAGE_RE.match(package):
            raise PhoneError("nom de package Android attendu")

        errors: list[str] = []
        if self.env.has_command("am"):
            code, out, err = run_command(
                [
                    "am",
                    "start",
                    "--user",
                    "0",
                    "-a",
                    "android.intent.action.MAIN",
                    "-c",
                    "android.intent.category.LAUNCHER",
                    "-p",
                    package,
                ],
                timeout=10,
            )
            if code == 0 and not _looks_like_android_error(out + err):
                return {"opened": package, "via": "am -p"}
            errors.append(f"am -p: {(err or out).strip()[:160]}")

        if self.env.has_command("cmd"):
            code, out, err = run_command(
                ["cmd", "package", "resolve-activity", "--user", "0", "--brief", package],
                timeout=10,
            )
            if code == 0:
                activity = _extract_activity(out)
                if activity and self.env.has_command("am"):
                    code2, out2, err2 = run_command(
                        ["am", "start", "--user", "0", "-n", activity], timeout=10
                    )
                    if code2 == 0 and not _looks_like_android_error(out2 + err2):
                        return {"opened": package, "activity": activity, "via": "am -n"}
                    errors.append(f"am -n: {(err2 or out2).strip()[:160]}")
                else:
                    errors.append("activité introuvable")
            else:
                errors.append(f"resolve-activity: {(err or out).strip()[:160]}")

        if self.env.has_command("monkey"):
            code, out, err = run_command(
                [
                    "monkey",
                    "--user",
                    "0",
                    "-p",
                    package,
                    "-c",
                    "android.intent.category.LAUNCHER",
                    "1",
                ],
                timeout=10,
            )
            if code == 0 and not _looks_like_android_error(out + err):
                return {"opened": package, "via": "monkey"}
            errors.append(f"monkey: {(err or out).strip()[:160]}")

        raise PhoneError("impossible de lancer l'app. " + " | ".join(errors))

    def _torch(self, args: dict[str, Any]) -> dict[str, Any]:
        state = _on_off(args)
        self._run_api("termux-torch", [state])
        return {"torch": state}

    def _vibrate(self, args: dict[str, Any]) -> dict[str, Any]:
        raw = str(args.get("value", "300")).strip() or "300"
        try:
            duration = max(50, min(int(raw), 2000))
        except ValueError:
            duration = 300
        self._run_api("termux-vibrate", ["-d", str(duration)])
        return {"vibrated_ms": duration}

    def _toast(self, args: dict[str, Any]) -> dict[str, Any]:
        text = _require_value(args)
        self._run_api("termux-toast", ["-g", "middle", text])
        return {"toast": text}

    def _notify(self, args: dict[str, Any]) -> dict[str, Any]:
        text = _require_value(args)
        title = str(args.get("extra", "")).strip() or "Jarvis"
        self._run_api(
            "termux-notification",
            ["--title", title, "--content", text],
        )
        return {"notified": True, "title": title}

    def _clipboard_get(self, args: dict[str, Any]) -> dict[str, Any]:
        text = self._run_api("termux-clipboard-get")
        return {"text": text}

    def _clipboard_set(self, args: dict[str, Any]) -> dict[str, Any]:
        text = _require_value(args)
        self._run_api("termux-clipboard-set", [text])
        return {"copied": True, "chars": len(text)}

    def _volume(self, args: dict[str, Any]) -> dict[str, Any]:
        value = _require_value(args)
        stream = str(args.get("extra", "")).strip() or "music"
        if stream not in {"music", "ring", "alarm", "notification", "call"}:
            raise PhoneError("flux audio invalide")
        if not value.isdigit() or not 0 <= int(value) <= 100:
            raise PhoneError("volume en pourcentage attendu (0-100)")
        percent = int(value)
        try:
            raw = self._run_api("termux-volume")
            streams = json.loads(raw)
            max_volume = next(
                int(item["max_volume"])
                for item in streams
                if isinstance(item, dict) and item.get("stream") == stream
            )
        except Exception as exc:
            raise PhoneError(f"volume maximal indisponible pour {stream}: {exc}")
        actual = round(percent * max_volume / 100)
        if percent > 0:
            actual = max(1, actual)
        self._run_api("termux-volume", [stream, str(actual)])
        return {
            "stream": stream,
            "volume_percent": percent,
            "volume": actual,
            "max_volume": max_volume,
        }

    def _brightness(self, args: dict[str, Any]) -> dict[str, Any]:
        value = int(_require_value(args))
        level = round(value * 255 / 100)
        self._run_api("termux-brightness", [str(level)])
        return {"brightness_percent": value, "brightness_255": level}

    def _wifi_toggle(self, args: dict[str, Any]) -> dict[str, Any]:
        state = _on_off(args)
        self._run_api("termux-wifi-enable", ["true" if state == "on" else "false"])
        return {"wifi": state}

    def _assert_allowed_number(self, number: str, action_label: str) -> None:
        """Défense en profondeur, même si `risk()` a déjà été appelé."""
        allowed, reason = self._check_phone_target(number, action_label)
        if not allowed:
            raise PhoneError(reason)

    def _sms(self, args: dict[str, Any]) -> dict[str, Any]:
        number = _require_value(args)
        self._assert_allowed_number(number, "SMS")
        message = str(args.get("extra", "")).strip()
        if not message:
            raise PhoneError("message SMS manquant (extra)")
        self._run_api("termux-sms-send", ["-n", number, message])
        return {"sent": True, "to": number, "chars": len(message)}

    def _call(self, args: dict[str, Any]) -> dict[str, Any]:
        number = _require_value(args)
        self._assert_allowed_number(number, "appel")
        self._run_api("termux-telephony-call", [number])
        return {"calling": number}

    def _location(self, args: dict[str, Any]) -> dict[str, Any]:
        # Android 15 / Pixel n'expose pas toujours le provider "network".
        # On demande donc la dernière position connue au provider par défaut
        # (généralement GPS), au lieu de forcer un provider inexistant.
        data = self._run_api_json("termux-location", ["-r", "last"])
        if not data:
            data = self._run_api_json(
                "termux-location", ["-p", "gps", "-r", "last"]
            )
        if not data:
            raise PhoneError(
                "termux-location n'a renvoyé aucune donnée "
                "(localisation système ou permission Termux:API ?)"
            )
        if isinstance(data, dict):
            result = {
                "latitude": data.get("latitude"),
                "longitude": data.get("longitude"),
                "accuracy_m": data.get("accuracy"),
                "provider": data.get("provider"),
            }
            if data.get("elapsedMs") is not None:
                result["fix_age_ms"] = data.get("elapsedMs")
            return result
        return {"raw": data}

    def _tts(self, args: dict[str, Any]) -> dict[str, Any]:
        text = _require_value(args)
        # Le moteur TTS peut mettre plusieurs secondes à démarrer.
        self._run_api("termux-tts-speak", [text], timeout=30)
        return {"spoke": True, "chars": len(text)}

    def _media(self, args: dict[str, Any]) -> dict[str, Any]:
        action = _require_value(args).lower()
        extra = str(args.get("extra", "")).strip()
        command = [action]
        if action == "play" and extra:
            command.append(extra)
        out = self._run_api("termux-media-player", command)
        result: dict[str, Any] = {"action": action, "output": out[:300]}
        if extra and action == "play":
            result["file"] = extra
        return result


# ----------------------------------------------------------------------
# Utilitaires
# ----------------------------------------------------------------------
def _require_value(args: dict[str, Any]) -> str:
    value = str(args.get("value", "")).strip()
    if not value:
        raise PhoneError("valeur requise (value)")
    return value


def _on_off(args: dict[str, Any]) -> str:
    value = str(args.get("value", "")).strip().lower()
    if value in {"on", "1", "true", "oui", "yes", "enable"}:
        return "on"
    if value in {"off", "0", "false", "non", "no", "disable"}:
        return "off"
    raise PhoneError("valeur on/off attendue")


def _int_or_none(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _usable_ipv4(value: str) -> bool:
    parts = value.split(".")
    if len(parts) != 4:
        return False
    if not all(part.isdigit() and 0 <= int(part) <= 255 for part in parts):
        return False
    return value not in {"0.0.0.0", "127.0.0.1"} and not value.startswith(
        ("127.", "169.254.")
    )


def _clean_ssid(value: Any) -> str | None:
    text = str(value or "").strip()
    if text.lower() in {"", "unknown", "<unknown ssid>"}:
        return None
    return text


def _connection_kind(interface: str | None) -> str:
    """Déduit le type de réseau à partir du nom d'interface Linux/Android."""
    name = str(interface or "").strip().lower()
    if not name:
        return "other"
    if name.startswith(("wlan", "wifi", "swlan", "ap")):
        return "wifi"
    if name.startswith(("rmnet", "ccmni", "pdp", "wwan", "v4-rmnet")):
        return "mobile"
    if name.startswith(("eth",)):
        return "ethernet"
    if name.startswith(("tun", "tap", "ppp")):
        return "vpn"
    return "other"


def _connection_label(kind: str | None) -> str:
    return {
        "wifi": "Wi-Fi",
        "mobile": "données mobiles",
        "ethernet": "Ethernet",
        "vpn": "VPN",
        "none": "aucun réseau",
        "other": "réseau",
    }.get(str(kind or "other"), "réseau")


def _looks_like_android_error(text: str) -> bool:
    lowered = (text or "").lower()
    markers = (
        "error:",
        "exception",
        "unable to",
        "does not exist",
        "no activities found",
        "permission denial",
        "securityexception",
        "activity not started",
        "cmd: failure",
    )
    return any(marker in lowered for marker in markers)


def _extract_activity(output: str) -> str | None:
    for line in reversed(output.splitlines()):
        line = line.strip()
        if "/" in line and " " not in line:
            return line
        match = re.search(r"([A-Za-z0-9_.]+/[A-Za-z0-9_.$]+)", line)
        if match:
            return match.group(1)
    return None


def _battery_labels(
    level: Any,
    status: Any,
    plugged: Any,
) -> dict[str, str]:
    """Ajoute des libellés français non ambigus pour le petit modèle."""
    status_raw = str(status or "").strip()
    status_upper = status_raw.upper()
    if "DISCHARG" in status_upper:
        status_fr = "en décharge"
    elif "NOT_CHARG" in status_upper:
        status_fr = "non en charge"
    elif "FULL" in status_upper:
        status_fr = "pleine"
    elif "CHARG" in status_upper:
        status_fr = "en charge"
    elif not status_raw:
        status_fr = "état inconnu"
    else:
        status_fr = status_raw

    plugged_raw = str(plugged or "").strip()
    plugged_upper = plugged_raw.upper()
    if "WIRELESS" in plugged_upper:
        plugged_fr = "branché sans fil"
    elif "USB" in plugged_upper:
        plugged_fr = "branché en USB"
    elif "AC" in plugged_upper:
        plugged_fr = "branché sur secteur"
    elif plugged_upper == "UNPLUGGED":
        plugged_fr = "débranché"
    elif not plugged_raw:
        plugged_fr = "branchement inconnu"
    else:
        plugged_fr = plugged_raw

    summary = (
        f"Batterie à {level} %" if level is not None else "Batterie"
    )
    summary += f", {status_fr}"
    if plugged_fr != "branchement inconnu":
        summary += f", appareil {plugged_fr}"
    summary += "."

    return {
        "status_fr": status_fr,
        "plugged_fr": plugged_fr,
        "summary_fr": summary,
    }


def _parse_dumpsys_battery(output: str) -> dict[str, Any] | None:
    values: dict[str, str] = {}
    for line in output.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        values[key.strip().lower()] = value.strip()

    level = _int_or_none(values.get("level"))
    if level is None:
        return None
    temp = _int_or_none(values.get("temperature"))
    return {
        "level": level,
        "status": values.get("status"),
        "plugged": values.get("plugged"),
        "temperature_c": temp / 10 if temp is not None else None,
        "voltage_mv": _int_or_none(values.get("voltage")),
    }
