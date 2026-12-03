from __future__ import annotations

import os

from ..env import EnvInfo


def desktop_env() -> EnvInfo:
    return EnvInfo.desktop()


def detect_env() -> EnvInfo:
    from .android import is_android

    if is_android():
        try:
            from .android import android_env

            return android_env()
        except Exception:
            # p4a définit ANDROID_PRIVATE avant même que mActivity soit
            # disponible. Ce repli garde l'APK dans son stockage privé.
            private = os.environ.get("ANDROID_PRIVATE", "")
            if private:
                return EnvInfo.for_android(
                    device_model="Android",
                    android_version="?",
                    app_data_dir=private,
                )
            return EnvInfo.desktop()
    return EnvInfo.desktop()
