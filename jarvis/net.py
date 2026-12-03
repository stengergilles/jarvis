#!/usr/bin/env python3
"""Utilitaires HTTP(S) avec un bundle CA explicite.

Sur Android, ``urllib`` peut ne pas trouver de bundle CA système. Le paquet
``certifi`` est embarqué dans l'APK : on l'utilise explicitement pour les
requêtes HTTPS, sans désactiver la vérification des certificats.
"""

from __future__ import annotations

import ssl
import urllib.request
from typing import Any

_SSL_CONTEXT: ssl.SSLContext | None = None
_SSL_CONTEXT_READY = False


def _build_ssl_context() -> ssl.SSLContext | None:
    """Construit un contexte SSL avec certifi, ou None si indisponible."""
    try:
        import certifi  # type: ignore[import-not-found]
    except Exception:
        return None
    try:
        cafile = certifi.where()
        if not cafile:
            return None
        return ssl.create_default_context(cafile=cafile)
    except Exception:
        return None


def ssl_context() -> ssl.SSLContext | None:
    """Retourne le contexte SSL partagé, construit une seule fois."""
    global _SSL_CONTEXT, _SSL_CONTEXT_READY
    if not _SSL_CONTEXT_READY:
        _SSL_CONTEXT = _build_ssl_context()
        _SSL_CONTEXT_READY = True
    return _SSL_CONTEXT


def reset_ssl_context() -> None:
    """Réinitialise le cache (tests et changements d'environnement)."""
    global _SSL_CONTEXT, _SSL_CONTEXT_READY
    _SSL_CONTEXT = None
    _SSL_CONTEXT_READY = False


def urlopen(request: urllib.request.Request, *, timeout: float) -> Any:
    """Ouvre une requête HTTP(S) en utilisant certifi pour HTTPS."""
    context = ssl_context()
    if context is not None and request.full_url.lower().startswith("https://"):
        return urllib.request.urlopen(
            request, timeout=timeout, context=context
        )
    return urllib.request.urlopen(request, timeout=timeout)
