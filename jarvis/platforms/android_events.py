from __future__ import annotations

from typing import Callable

try:  # pragma: no cover - dépend de l'APK
    from jnius import PythonJavaClass, autoclass, java_method  # type: ignore
except Exception:  # pragma: no cover - desktop/Termux sans PyJNIus
    PythonJavaClass = None  # type: ignore
    autoclass = None  # type: ignore
    java_method = None  # type: ignore


if PythonJavaClass is not None:  # pragma: no cover - dépend de l'APK

    class _EventBridgeListener(PythonJavaClass):
        """Callback Java -> Python du pont d'événements Android."""

        __javainterfaces__ = [
            "org/gstenger/jarvis/JarvisEventBridge$Listener"
        ]
        __javacontext__ = "app"

        def __init__(self, callback: Callable[[str], None]) -> None:
            super().__init__()
            self._callback = callback

        @java_method("(Ljava/lang/String;)V")
        def onEvent(self, source) -> None:
            try:
                self._callback(str(source))
            except Exception:
                # Le thread principal Android ne doit jamais être interrompu
                # par une erreur de synchronisation Python.
                pass

else:  # pragma: no cover
    _EventBridgeListener = None  # type: ignore


class PersonalDataEventBridge:
    """Déclenche une synchronisation sur changement contacts/agenda/SMS.

    L'objet est volontairement inerte hors APK : il ne tente aucun import
    Android et retourne ``False`` sur desktop/Termux.
    """

    def __init__(self, callback: Callable[[str], None]) -> None:
        self._callback = callback
        self._listener = None
        self._bridge = None
        self.last_error = ""

    @property
    def active(self) -> bool:
        return self._bridge is not None

    def start(self) -> bool:
        if self._bridge is not None:
            return True
        if PythonJavaClass is None or autoclass is None:
            self.last_error = "PyJNIus indisponible"
            return False
        try:  # pragma: no cover - dépend de l'APK
            from android import mActivity  # type: ignore

            bridge_class = autoclass(
                "org.gstenger.jarvis.JarvisEventBridge"
            )
            self._listener = _EventBridgeListener(self._callback)
            self._bridge = bridge_class(
                mActivity.getApplicationContext(),
                self._listener,
            )
            self._bridge.start()
            return True
        except Exception as exc:  # pragma: no cover - dépend de l'APK
            bridge = self._bridge
            self._bridge = None
            self._listener = None
            if bridge is not None:
                try:
                    bridge.stop()
                except Exception:
                    pass
            self.last_error = f"{type(exc).__name__}: {exc}"
            return False

    def stop(self) -> None:
        bridge = self._bridge
        self._bridge = None
        self._listener = None
        if bridge is None:
            return
        try:  # pragma: no cover - dépend de l'APK
            bridge.stop()
        except Exception:
            pass
