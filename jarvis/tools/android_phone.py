from __future__ import annotations

import threading
from typing import Any

from .phone import (
    PhoneAction,
    PhoneError,
    PhoneTool,
    _NUMBER_RE,
    _PACKAGE_RE,
    _URL_RE,
    _battery_labels,
    _clean_ssid,
    _connection_kind,
    _connection_label,
    _on_off,
    _require_value,
    _usable_ipv4,
)

# Les API Android changent souvent ; on les importe dans les méthodes pour que
# le module reste importable sur desktop (tests, packaging, documentation).
try:  # pragma: no cover - dépend de l'APK
    from jnius import PythonJavaClass, autoclass, cast, java_method  # type: ignore
except Exception:  # pragma: no cover
    autoclass = None  # type: ignore
    cast = None  # type: ignore
    PythonJavaClass = None  # type: ignore
    java_method = None  # type: ignore


if PythonJavaClass is not None:  # pragma: no cover - dépend de l'APK

    class _TTSInitListener(PythonJavaClass):
        """Callback Java d'initialisation du moteur TTS Android."""

        __javainterfaces__ = ["android/speech/tts/TextToSpeech$OnInitListener"]
        __javacontext__ = "app"

        def __init__(self) -> None:
            super().__init__()
            self.ready = threading.Event()
            self.status = -1

        @java_method("(I)V")
        def onInit(self, status) -> None:
            self.status = int(status)
            self.ready.set()

else:  # pragma: no cover
    _TTSInitListener = None  # type: ignore


def _android_sdk_int() -> int:
    """Retourne le niveau d'API Android, ou 0 si PyJNIus ne l'expose pas.

    PyJNIus n'expose pas toujours ``Build.VERSION`` comme attribut de
    ``android.os.Build`` ; la classe imbriquée doit être chargée avec
    ``android.os.Build$VERSION``. L'ancien accès levait
    ``type object 'android.os.build' has no attribute 'VERSION'`` et faisait
    croire à une permission de notification manquante.
    """

    if autoclass is None:
        return 0
    try:
        Version = autoclass("android.os.Build$VERSION")
        return int(Version.SDK_INT)
    except Exception:
        pass
    try:
        Build = autoclass("android.os.Build")
        version = getattr(Build, "VERSION", None)
        if version is not None:
            return int(version.SDK_INT)
    except Exception:
        pass
    return 0


def _notification_status(activity) -> tuple[bool, str]:
    """Retourne l'état effectif des notifications Android et un diagnostic.

    ``NotificationManager.areNotificationsEnabled()`` est le contrôle
    effectif : il tient compte de la permission ``POST_NOTIFICATIONS``, du
    réglage global de l'application et des canaux. Le helper
    ``android.permissions.check_permission`` de python-for-android peut
    renvoyer un faux négatif sur Android 13+ ; il ne sert donc que de repli
    et de diagnostic.
    """

    if autoclass is None or cast is None:
        return False, "pont Android indisponible"

    sdk = _android_sdk_int()
    enabled: bool | None = None
    permission: bool | None = None
    errors: list[str] = []

    try:
        Context = autoclass("android.content.Context")
        NotificationManager = autoclass("android.app.NotificationManager")
        manager = cast(
            NotificationManager,
            activity.getSystemService(Context.NOTIFICATION_SERVICE),
        )
        enabled = bool(manager.areNotificationsEnabled())
    except Exception as exc:
        errors.append(f"areNotificationsEnabled: {exc}")

    if sdk >= 33 or sdk == 0:
        try:
            permission = (
                int(
                    activity.checkSelfPermission(
                        "android.permission.POST_NOTIFICATIONS"
                    )
                )
                == 0
            )
        except Exception as exc:
            errors.append(f"checkSelfPermission: {exc}")
        if permission is None:
            try:
                from android.permissions import check_permission  # type: ignore

                permission = bool(
                    check_permission("android.permission.POST_NOTIFICATIONS")
                )
            except Exception as exc:
                errors.append(f"check_permission: {exc}")

    if enabled is not None:
        allowed = enabled
    elif permission is not None:
        allowed = permission
    else:
        allowed = sdk != 0 and sdk < 33

    details = [f"sdk={sdk}"]
    if enabled is not None:
        details.append(f"notifications_enabled={enabled}")
    if permission is not None:
        details.append(f"post_notifications={permission}")
    if errors:
        details.append("; ".join(errors))
    return allowed, ", ".join(details)


class AndroidPhoneTool(PhoneTool):
    """Implémentation du téléphone pour l'APK, sans Termux:API.

    Elle hérite de `PhoneTool` pour conserver exactement les noms d'actions, le
    schéma et les niveaux de risque. Seules les primitives d'exécution changent.
    """

    def __init__(self, cfg, env) -> None:
        self._tts = None
        self._tts_listener = None
        super().__init__(cfg, env)

    def _build_actions(self) -> dict[str, PhoneAction]:
        return {
            "battery": PhoneAction("battery", "niveau et état de la batterie", "safe", self._battery),
            "wifi": PhoneAction(
                "wifi", "IP et réseau actif (Wi-Fi ou mobile)", "safe", self._wifi
            ),
            "open_url": PhoneAction("open_url", "ouvre une URL (value=URL)", "confirm", self._open_url),
            "open_app": PhoneAction(
                "open_app",
                "lance une app (value=package, ex: com.google.android.youtube)",
                "confirm",
                self._open_app,
            ),
            "torch": PhoneAction("torch", "torche on/off (value=on|off)", "confirm", self._torch),
            "vibrate": PhoneAction("vibrate", "vibration (value=durée ms)", "safe", self._vibrate),
            "toast": PhoneAction("toast", "petit message à l'écran (value=texte)", "safe", self._toast),
            "notify": PhoneAction(
                "notify",
                "notification Android (value=texte, extra=titre)",
                "safe",
                self._notify,
            ),
            "clipboard_get": PhoneAction(
                "clipboard_get", "lit le presse-papiers", "confirm", self._clipboard_get
            ),
            "clipboard_set": PhoneAction(
                "clipboard_set", "écrit dans le presse-papiers (value=texte)", "confirm", self._clipboard_set
            ),
            "volume": PhoneAction(
                "volume",
                "règle le volume (value=0-100, extra=music|ring|alarm|notification|call)",
                "confirm",
                self._volume,
            ),
            "brightness": PhoneAction(
                "brightness", "règle la luminosité de l'application (value=0-100)", "confirm", self._brightness
            ),
            "wifi_toggle": PhoneAction(
                "wifi_toggle",
                "ouvre le panneau Wi-Fi (Android 10+ interdit le basculement direct)",
                "confirm",
                self._wifi_toggle,
            ),
            "sms": PhoneAction(
                "sms",
                "envoie un SMS, ou ouvre Messages avec un brouillon si Android 15 "
                "le refuse (value=numéro, extra=message)",
                "danger",
                self._sms,
            ),
            "call": PhoneAction("call", "appelle un numéro (value=numéro)", "danger", self._call),
            "location": PhoneAction(
                "location", "position GPS/réseau", "confirm", self._location
            ),
            "tts": PhoneAction("tts", "lit un texte à voix haute (value=texte)", "safe", self._tts_speak),
        }

    def _is_available(self, action: PhoneAction) -> bool:
        # Les permissions sont vérifiées au moment de l'action pour produire un
        # message utile au lieu de masquer brutalement l'outil.
        return action.name not in {"media"}

    # ------------------------------------------------------------------
    # Accès Android
    # ------------------------------------------------------------------
    @staticmethod
    def _android():
        if autoclass is None:
            raise PhoneError("pont Android indisponible (PyJNIus absent)")
        try:
            from android import mActivity  # type: ignore

            return mActivity
        except Exception as exc:
            raise PhoneError(f"activité Android indisponible: {exc}") from exc

    def _context(self):
        return self._android().getApplicationContext()

    def _on_ui(self, callback) -> None:
        """Exécute une action Android sur le thread UI quand c'est possible."""
        try:
            from android.runnable import run_on_ui_thread  # type: ignore

            run_on_ui_thread(callback)()
        except Exception:
            callback()

    def _permission_granted(self, permission: str) -> bool:
        try:
            from android.permissions import check_permission  # type: ignore

            return bool(check_permission(permission))
        except Exception:
            return False

    def _require_permission(self, permission: str, label: str) -> None:
        try:
            from android.permissions import check_permission  # type: ignore

            granted = bool(check_permission(permission))
        except Exception as exc:
            raise PhoneError(f"permission Android non vérifiable ({label}): {exc}") from exc
        if not granted:
            raise PhoneError(
                f"permission Android manquante: {label}. "
                "Autorise-la dans les réglages de l'application Jarvis, puis réessaie."
            )

    def _lookup_known_contact_name(self, number: str) -> str | None:
        """Retourne le nom du contact Android associé au numéro, ou None.

        `PhoneLookup` applique la normalisation Android des numéros. La lecture
        reste locale et exige seulement READ_CONTACTS.
        """
        self._require_permission("android.permission.READ_CONTACTS", "contacts")
        try:
            Uri = autoclass("android.net.Uri")
            PhoneLookup = autoclass(
                "android.provider.ContactsContract$PhoneLookup"
            )
            resolver = self._context().getContentResolver()
            lookup_uri = Uri.withAppendedPath(
                PhoneLookup.CONTENT_FILTER_URI, Uri.encode(number)
            )
            cursor = resolver.query(
                lookup_uri, ["display_name"], None, None, None
            )
        except Exception as exc:
            raise PhoneError(f"recherche du contact impossible: {exc}") from exc
        if cursor is None:
            return None
        try:
            if not cursor.moveToFirst():
                return None
            index = int(cursor.getColumnIndex("display_name"))
            if index < 0:
                return None
            name = str(cursor.getString(index) or "").strip()
            return name or "contact"
        finally:
            try:
                cursor.close()
            except Exception:
                pass

    def _check_phone_target(
        self, number: str, action_label: str
    ) -> tuple[bool, str]:
        """Accepte la cible de confiance ou tout contact du répertoire."""
        allowed, reason = super()._check_phone_target(number, action_label)
        if allowed:
            return allowed, reason
        try:
            name = self._lookup_known_contact_name(number)
        except PhoneError as exc:
            return (
                False,
                f"numéro non autorisé pour un {action_label}: {exc}",
            )
        if name:
            return True, f"contact connu: {name}"
        return (
            False,
            f"numéro non autorisé pour un {action_label}: contact inconnu",
        )

    def _notifications_allowed(self) -> bool:
        try:
            allowed, _ = _notification_status(self._android())
        except Exception:
            return False
        return allowed

    # ------------------------------------------------------------------
    # Implémentations
    # ------------------------------------------------------------------
    def _battery(self, args: dict[str, Any]) -> dict[str, Any]:
        activity = self._android()
        Intent = autoclass("android.content.Intent")
        IntentFilter = autoclass("android.content.IntentFilter")
        BatteryManager = autoclass("android.os.BatteryManager")
        intent = activity.registerReceiver(None, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        if intent is None:
            raise PhoneError("batterie indisponible")
        level = int(intent.getIntExtra(BatteryManager.EXTRA_LEVEL, -1))
        scale = int(intent.getIntExtra(BatteryManager.EXTRA_SCALE, -1))
        percentage = int(level * 100 / scale) if level >= 0 and scale > 0 else None
        status_code = int(intent.getIntExtra(BatteryManager.EXTRA_STATUS, -1))
        status = {
            2: "CHARGING",
            3: "DISCHARGING",
            4: "NOT_CHARGING",
            5: "FULL",
        }.get(status_code, "UNKNOWN")
        plugged_code = int(intent.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0))
        plugged = {
            0: "UNPLUGGED",
            1: "AC",
            2: "USB",
            4: "WIRELESS",
        }.get(plugged_code, "UNKNOWN")
        temp = int(intent.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, 0)) / 10
        labels = _battery_labels(percentage, status, plugged)
        return {
            "level": percentage,
            **labels,
            "temperature_c": temp or None,
            "source": "android-api",
        }

    def _wifi(self, args: dict[str, Any]) -> dict[str, Any]:
        activity = self._android()
        Context = autoclass("android.content.Context")
        WifiManager = autoclass("android.net.wifi.WifiManager")
        wifi = cast(WifiManager, activity.getSystemService(Context.WIFI_SERVICE))

        wifi_enabled = False
        ssid = None
        wifi_raw_ip = None
        try:
            wifi_enabled = bool(wifi.isWifiEnabled())
        except Exception:
            pass
        try:
            info = wifi.getConnectionInfo()
            ssid = _clean_ssid(info.getSSID())
            raw_ip = int(info.getIpAddress()) & 0xFFFFFFFF
            if raw_ip:
                wifi_raw_ip = ".".join(
                    str((raw_ip >> shift) & 0xFF) for shift in (0, 8, 16, 24)
                )
        except Exception:
            pass

        network: dict[str, Any] = {}
        try:
            network = self._active_network_info(activity, Context)
        except Exception:
            pass

        network_type = str(network.get("network_type") or "")
        interface = network.get("interface")
        if network_type in {"", "none"}:
            network_type = _connection_kind(interface)
        # Certains réseaux Wi-Fi sans Internet ne sont pas renvoyés comme
        # réseau actif par Android. Un SSID visible prouve qu'on y est associé.
        if network_type == "other" and ssid:
            network_type = "wifi"
        wifi_connected = network_type == "wifi"
        if network_type == "none" and ssid:
            network_type = "wifi"
            wifi_connected = True

        ip = network.get("ip")
        if not ip and wifi_connected:
            ip = wifi_raw_ip
        if not ip:
            ip = self._network_ip(str(interface) if interface else None)

        if not ip and not ssid:
            # État « aucun réseau » normal : l'outil a répondu, il n'a pas
            # échoué. Le formateur transformera cela en message utilisateur.
            return {
                "ip": None,
                "interface": interface,
                "gateway": network.get("gateway"),
                "network_type": "none",
                "connection": _connection_label("none"),
                "wifi_enabled": wifi_enabled,
                "wifi_connected": False,
                "network_available": False,
                "source": "android-api",
                "note": "Wi-Fi coupé et données mobiles indisponibles.",
            }

        result: dict[str, Any] = {
            "ip": ip,
            "interface": interface,
            "gateway": network.get("gateway"),
            "network_type": network_type,
            "connection": _connection_label(network_type),
            "wifi_enabled": wifi_enabled,
            "wifi_connected": wifi_connected,
            "source": "android-api",
        }
        if ssid and wifi_connected:
            result["ssid"] = ssid
        elif network_type == "mobile":
            result["note"] = "Wi-Fi non connecté ; IP de l'interface mobile."
        elif network_type == "vpn":
            result["note"] = "VPN actif ; IP de l'interface VPN."
        elif wifi_connected:
            result["note"] = "SSID indisponible (permission localisation)."
        return result

    def _active_network_info(self, activity, Context) -> dict[str, Any]:
        """Lit le réseau actif via ConnectivityManager (Wi-Fi ou mobile)."""
        ConnectivityManager = autoclass("android.net.ConnectivityManager")
        NetworkCapabilities = autoclass("android.net.NetworkCapabilities")
        manager = cast(
            ConnectivityManager,
            activity.getSystemService(Context.CONNECTIVITY_SERVICE),
        )
        network = manager.getActiveNetwork()
        if network is None:
            return {"network_type": "none", "connection": _connection_label("none")}

        caps = manager.getNetworkCapabilities(network)
        network_type = ""
        if caps is not None:
            if caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN):
                network_type = "vpn"
            elif caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI):
                network_type = "wifi"
            elif caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR):
                network_type = "mobile"
            elif caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET):
                network_type = "ethernet"

        interface = None
        ip = None
        gateway = None
        link = manager.getLinkProperties(network)
        if link is not None:
            try:
                interface = str(link.getInterfaceName() or "") or None
            except Exception:
                pass
            try:
                addresses = link.getLinkAddresses()
                for index in range(int(addresses.size())):
                    address = addresses.get(index).getAddress()
                    text = str(address.getHostAddress())
                    if _usable_ipv4(text):
                        ip = text
                        break
            except Exception:
                pass
            try:
                routes = link.getRoutes()
                for index in range(int(routes.size())):
                    route = routes.get(index)
                    if not route.isDefaultRoute():
                        continue
                    gateway_address = route.getGateway()
                    if gateway_address is not None:
                        text = str(gateway_address.getHostAddress())
                        if ":" not in text:
                            gateway = text
                            break
            except Exception:
                pass

        if not network_type:
            network_type = _connection_kind(interface)
        return {
            "network_type": network_type,
            "connection": _connection_label(network_type),
            "interface": interface,
            "ip": ip,
            "gateway": gateway,
        }

    def _network_ip(self, preferred: str | None = None) -> str | None:
        fallback = None
        try:
            NetworkInterface = autoclass("java.net.NetworkInterface")
            interfaces = NetworkInterface.getNetworkInterfaces()
            while interfaces.hasMoreElements():
                iface = interfaces.nextElement()
                if not iface.isUp() or iface.isLoopback():
                    continue
                name = str(iface.getName())
                addresses = iface.getInetAddresses()
                while addresses.hasMoreElements():
                    address = addresses.nextElement()
                    if address.isLoopbackAddress():
                        continue
                    text = str(address.getHostAddress())
                    if ":" in text:
                        continue
                    if preferred and name == preferred:
                        return text
                    if fallback is None:
                        fallback = text
        except Exception:
            return fallback
        return fallback

    def _open_url(self, args: dict[str, Any]) -> dict[str, Any]:
        url = _require_value(args)
        if not _URL_RE.match(url):
            raise PhoneError("URL http(s) attendue")
        Intent = autoclass("android.content.Intent")
        Uri = autoclass("android.net.Uri")
        intent = Intent(Intent.ACTION_VIEW, Uri.parse(url))
        self._on_ui(lambda: self._android().startActivity(intent))
        return {"opened": url, "via": "android-intent"}

    def _open_app(self, args: dict[str, Any]) -> dict[str, Any]:
        package = _require_value(args)
        if not _PACKAGE_RE.match(package):
            raise PhoneError("nom de package Android attendu")
        activity = self._android()
        intent = activity.getPackageManager().getLaunchIntentForPackage(package)
        if intent is None:
            raise PhoneError(f"aucune activité de lancement pour {package}")
        self._on_ui(lambda: activity.startActivity(intent))
        return {"opened": package, "via": "android-intent"}

    def _torch(self, args: dict[str, Any]) -> dict[str, Any]:
        state = _on_off(args)
        self._require_permission("android.permission.CAMERA", "caméra/torche")
        activity = self._android()
        Context = autoclass("android.content.Context")
        CameraManager = autoclass("android.hardware.camera2.CameraManager")
        manager = cast(CameraManager, activity.getSystemService(Context.CAMERA_SERVICE))
        camera_id = "0"
        try:
            ids = manager.getCameraIdList()
            if len(ids):
                camera_id = str(ids[0])
        except Exception:
            pass
        manager.setTorchMode(camera_id, state == "on")
        return {"torch": state}

    def _vibrate(self, args: dict[str, Any]) -> dict[str, Any]:
        raw = str(args.get("value", "300")).strip() or "300"
        try:
            duration = max(50, min(int(raw), 2000))
        except ValueError:
            duration = 300
        activity = self._android()
        Context = autoclass("android.content.Context")
        Vibrator = autoclass("android.os.Vibrator")
        try:
            if _android_sdk_int() >= 31:
                VibratorManager = autoclass("android.os.VibratorManager")
                manager = cast(
                    VibratorManager,
                    activity.getSystemService(Context.VIBRATOR_MANAGER_SERVICE),
                )
                vibrator = manager.getDefaultVibrator()
            else:
                vibrator = cast(
                    Vibrator, activity.getSystemService(Context.VIBRATOR_SERVICE)
                )
        except Exception:
            vibrator = cast(
                Vibrator, activity.getSystemService(Context.VIBRATOR_SERVICE)
            )
        vibrator.vibrate(int(duration))
        return {"vibrated_ms": duration, "source": "android-api"}

    def _toast(self, args: dict[str, Any]) -> dict[str, Any]:
        text = _require_value(args)
        activity = self._android()
        Toast = autoclass("android.widget.Toast")

        def show() -> None:
            Toast.makeText(activity, text, Toast.LENGTH_SHORT).show()

        self._on_ui(show)
        return {"toast": text}

    def _notify(self, args: dict[str, Any]) -> dict[str, Any]:
        text = _require_value(args)
        title = str(args.get("extra", "")).strip() or "Jarvis"
        try:
            activity = self._android()
            allowed, detail = _notification_status(activity)
        except Exception as exc:
            raise PhoneError(
                f"vérification des notifications Android impossible: {exc}"
            ) from exc
        if not allowed:
            raise PhoneError(
                "notifications Android indisponibles "
                f"({detail}). Vérifie Réglages > Applications > Jarvis > "
                "Notifications, puis réessaie."
            )
        Context = autoclass("android.content.Context")
        NotificationManager = autoclass("android.app.NotificationManager")
        NotificationChannel = autoclass("android.app.NotificationChannel")
        NotificationBuilder = autoclass("android.app.Notification$Builder")
        manager = cast(
            NotificationManager, activity.getSystemService(Context.NOTIFICATION_SERVICE)
        )
        channel = NotificationChannel(
            "jarvis",
            "Jarvis",
            NotificationManager.IMPORTANCE_DEFAULT,
        )
        manager.createNotificationChannel(channel)
        current_channel = manager.getNotificationChannel("jarvis")
        if (
            current_channel is not None
            and int(current_channel.getImportance())
            == int(NotificationManager.IMPORTANCE_NONE)
        ):
            raise PhoneError(
                "le canal de notifications Jarvis est bloqué. "
                "Autorise-le dans Réglages > Applications > Jarvis > "
                "Notifications, puis réessaie."
            )
        builder = NotificationBuilder(activity, "jarvis")
        builder.setContentTitle(title)
        builder.setContentText(text)
        builder.setSmallIcon(int(activity.getApplicationInfo().icon))
        builder.setAutoCancel(True)
        manager.notify(1001, builder.build())
        return {"notified": True, "title": title, "source": "android-api"}

    def _clipboard_get(self, args: dict[str, Any]) -> dict[str, Any]:
        activity = self._android()
        Context = autoclass("android.content.Context")
        ClipboardManager = autoclass("android.content.ClipboardManager")
        manager = cast(ClipboardManager, activity.getSystemService(Context.CLIPBOARD_SERVICE))
        clip = manager.getPrimaryClip()
        if clip is None or int(clip.getItemCount()) < 1:
            return {"text": ""}
        text = clip.getItemAt(0).getText()
        return {"text": str(text) if text is not None else ""}

    def _clipboard_set(self, args: dict[str, Any]) -> dict[str, Any]:
        text = _require_value(args)
        activity = self._android()
        Context = autoclass("android.content.Context")
        ClipboardManager = autoclass("android.content.ClipboardManager")
        ClipData = autoclass("android.content.ClipData")
        manager = cast(ClipboardManager, activity.getSystemService(Context.CLIPBOARD_SERVICE))
        manager.setPrimaryClip(ClipData.newPlainText("jarvis", text))
        return {"copied": True, "chars": len(text), "source": "android-api"}

    def _volume(self, args: dict[str, Any]) -> dict[str, Any]:
        value = _require_value(args)
        stream_name = str(args.get("extra", "")).strip() or "music"
        if stream_name not in {"music", "ring", "alarm", "notification", "call"}:
            raise PhoneError("flux audio invalide")
        if not value.isdigit() or not 0 <= int(value) <= 100:
            raise PhoneError("volume en pourcentage attendu (0-100)")
        activity = self._android()
        Context = autoclass("android.content.Context")
        AudioManager = autoclass("android.media.AudioManager")
        audio = cast(AudioManager, activity.getSystemService(Context.AUDIO_SERVICE))
        streams = {
            "music": AudioManager.STREAM_MUSIC,
            "ring": AudioManager.STREAM_RING,
            "alarm": AudioManager.STREAM_ALARM,
            "notification": AudioManager.STREAM_NOTIFICATION,
            "call": AudioManager.STREAM_VOICE_CALL,
        }
        stream = streams[stream_name]
        maximum = int(audio.getStreamMaxVolume(stream))
        actual = round(int(value) * maximum / 100)
        if int(value) > 0:
            actual = max(1, actual)
        audio.setStreamVolume(stream, actual, 0)
        return {
            "stream": stream_name,
            "volume_percent": int(value),
            "volume": actual,
            "max_volume": maximum,
            "source": "android-api",
        }

    def _brightness(self, args: dict[str, Any]) -> dict[str, Any]:
        value = int(_require_value(args))
        if not 0 <= value <= 100:
            raise PhoneError("luminosité 0-100 attendue")
        activity = self._android()

        def apply() -> None:
            attrs = activity.getWindow().getAttributes()
            attrs.screenBrightness = value / 100.0
            activity.getWindow().setAttributes(attrs)

        self._on_ui(apply)
        return {
            "brightness_percent": value,
            "scope": "application",
            "source": "android-api",
        }

    def _wifi_toggle(self, args: dict[str, Any]) -> dict[str, Any]:
        state = _on_off(args)
        Intent = autoclass("android.content.Intent")
        try:
            Settings = autoclass("android.provider.Settings")
            intent = Intent(Settings.Panel.ACTION_WIFI)
            self._on_ui(lambda: self._android().startActivity(intent))
            return {"opened_settings": "wifi", "requested": state}
        except Exception:
            Settings = autoclass("android.provider.Settings")
            intent = Intent(Settings.ACTION_WIFI_SETTINGS)
            self._on_ui(lambda: self._android().startActivity(intent))
            return {
                "opened_settings": "wifi",
                "requested": state,
                "note": "Android 10+ interdit le basculement direct par une application.",
            }

    def _compose_sms(self, number: str, message: str) -> dict[str, Any]:
        """Ouvre Messages avec un brouillon quand SEND_SMS est indisponible.

        Android 15 (API 35) réserve SEND_SMS aux applications installées via
        le Play Store. Un APK sideloadé ne peut donc pas envoyer directement ;
        le brouillon reste utile et ne contourne pas la confirmation Jarvis.
        """
        Intent = autoclass("android.content.Intent")
        Uri = autoclass("android.net.Uri")
        intent = Intent(Intent.ACTION_SENDTO, Uri.parse("smsto:" + number))
        intent.putExtra("sms_body", message)
        intent.putExtra("android.intent.extra.TEXT", message)
        activity = self._android()
        errors: list[Exception] = []

        def open_draft() -> None:
            try:
                activity.startActivity(intent)
            except Exception as exc:
                errors.append(exc)

        self._on_ui(open_draft)
        if errors:
            raise PhoneError(
                f"impossible d'ouvrir l'application Messages: {errors[0]}"
            ) from errors[0]
        return {
            "sent": False,
            "drafted": True,
            "manual_send_required": True,
            "to": number,
            "chars": len(message),
            "source": "android-intent",
            "note": (
                "Android 15 réserve SEND_SMS aux applications installées "
                "depuis le Play Store. Le SMS est prérempli dans Messages ; "
                "appuie sur Envoyer pour le transmettre."
            ),
        }

    def _sms(self, args: dict[str, Any]) -> dict[str, Any]:
        number = _require_value(args)
        message = str(args.get("extra", "")).strip()
        if not message:
            raise PhoneError("message SMS manquant (extra)")
        if not _NUMBER_RE.match(number):
            raise PhoneError("numéro de téléphone attendu")
        self._assert_allowed_number(number, "SMS")
        if not self._permission_granted("android.permission.SEND_SMS"):
            return self._compose_sms(number, message)
        SmsManager = autoclass("android.telephony.SmsManager")
        SmsManager.getDefault().sendTextMessage(number, None, message, None, None)
        return {"sent": True, "to": number, "chars": len(message), "source": "android-api"}

    def _call(self, args: dict[str, Any]) -> dict[str, Any]:
        number = _require_value(args)
        if not _NUMBER_RE.match(number):
            raise PhoneError("numéro de téléphone attendu")
        self._assert_allowed_number(number, "appel")
        self._require_permission("android.permission.CALL_PHONE", "appel téléphonique")
        Intent = autoclass("android.content.Intent")
        Uri = autoclass("android.net.Uri")
        intent = Intent(Intent.ACTION_CALL, Uri.parse("tel:" + number))
        self._on_ui(lambda: self._android().startActivity(intent))
        return {"calling": number, "source": "android-api"}

    def _location(self, args: dict[str, Any]) -> dict[str, Any]:
        self._require_permission(
            "android.permission.ACCESS_FINE_LOCATION", "localisation précise"
        )
        activity = self._android()
        Context = autoclass("android.content.Context")
        LocationManager = autoclass("android.location.LocationManager")
        manager = cast(
            LocationManager, activity.getSystemService(Context.LOCATION_SERVICE)
        )
        location = None
        for provider in (
            LocationManager.GPS_PROVIDER,
            LocationManager.NETWORK_PROVIDER,
        ):
            try:
                location = manager.getLastKnownLocation(provider)
            except Exception:
                location = None
            if location is not None:
                break
        if location is None:
            raise PhoneError("aucune position connue (GPS désactivé ou trop récent)")
        return {
            "latitude": float(location.getLatitude()),
            "longitude": float(location.getLongitude()),
            "accuracy_m": float(location.getAccuracy()),
            "provider": str(location.getProvider()),
            "source": "android-api",
        }

    def _tts_speak(self, args: dict[str, Any]) -> dict[str, Any]:
        text = _require_value(args)
        TextToSpeech = autoclass("android.speech.tts.TextToSpeech")
        if self._tts is None:
            if _TTSInitListener is None:
                raise PhoneError("initialisation TTS Android impossible")
            listener = _TTSInitListener()
            self._tts_listener = listener
            created = threading.Event()
            errors: list[Exception] = []

            def create_tts() -> None:
                try:
                    self._tts = TextToSpeech(self._android(), listener)
                except Exception as exc:  # la callback UI ne peut pas propager
                    errors.append(exc)
                finally:
                    created.set()

            self._on_ui(create_tts)
            if not created.wait(timeout=5):
                raise PhoneError("création du moteur TTS Android impossible")
            if errors:
                raise PhoneError(f"création TTS Android en échec: {errors[0]}")
            if not listener.ready.wait(timeout=5):
                raise PhoneError("le moteur TTS Android ne répond pas")
            if listener.status != 0:
                raise PhoneError(f"initialisation TTS Android en échec (code {listener.status})")
        self._tts.speak(text, TextToSpeech.QUEUE_FLUSH, None, "jarvis")
        return {"spoke": True, "chars": len(text), "source": "android-api"}
