from __future__ import annotations

import os
import platform
from dataclasses import dataclass, field
from pathlib import Path

from .tools.common import available, run_command

_TERMUX_COMMANDS = [
    "termux-battery-status",
    "termux-wifi-connectioninfo",
    "termux-wifi-enable",
    "termux-torch",
    "termux-vibrate",
    "termux-toast",
    "termux-notification",
    "termux-clipboard-get",
    "termux-clipboard-set",
    "termux-volume",
    "termux-brightness",
    "termux-sms-send",
    "termux-telephony-call",
    "termux-location",
    "termux-tts-speak",
    "termux-media-player",
    "termux-open-url",
    "termux-open",
]

_ANDROID_COMMANDS = ["am", "pm", "cmd", "settings", "getprop", "monkey", "ip", "dumpsys"]


def _getprop(key: str) -> str:
    code, out, _ = run_command(["getprop", key], timeout=3)
    if code == 0 and out.strip():
        return out.strip()
    code, out, _ = run_command(["/system/bin/getprop", key], timeout=3)
    if code == 0 and out.strip():
        return out.strip()
    return ""


def _detect_termux_api_app() -> bool:
    for cmd in (["pm", "list", "packages"], ["cmd", "package", "list", "packages"]):
        code, out, _ = run_command(cmd, timeout=5)
        if code == 0 and "com.termux.api" in out:
            return True
    return False


@dataclass
class EnvInfo:
    termux_api_app: bool
    commands: dict[str, bool] = field(default_factory=dict)
    device_model: str = "Android"
    android_version: str = "?"
    termux_prefix: str = ""
    home: str = ""
    platform: str = "termux"
    app_data_dir: str = ""
    native_library_dir: str = ""
    has_gui: bool = True

    @classmethod
    def detect(cls) -> "EnvInfo":
        commands = {name: available(name) for name in _TERMUX_COMMANDS + _ANDROID_COMMANDS}
        prefix = os.environ.get("PREFIX", str(Path.home().parent.parent / "usr"))
        is_termux = bool(
            os.environ.get("TERMUX_VERSION")
            or "com.termux" in prefix
            or Path("/data/data/com.termux/files/usr/bin/bash").exists()
        )
        return cls(
            termux_api_app=_detect_termux_api_app(),
            commands=commands,
            device_model=_getprop("ro.product.model") or "Android",
            android_version=_getprop("ro.build.version.release") or "?",
            termux_prefix=prefix,
            home=str(Path.home()),
            platform="termux" if is_termux else "desktop",
        )

    @classmethod
    def for_android(
        cls,
        *,
        device_model: str,
        android_version: str,
        app_data_dir: str,
        native_library_dir: str = "",
    ) -> "EnvInfo":
        return cls(
            termux_api_app=False,
            commands={},
            device_model=device_model or "Android",
            android_version=android_version or "?",
            termux_prefix="",
            home=app_data_dir,
            platform="android_app",
            app_data_dir=app_data_dir,
            native_library_dir=native_library_dir,
            has_gui=True,
        )

    @classmethod
    def desktop(cls) -> "EnvInfo":
        return cls(
            termux_api_app=False,
            commands={},
            device_model=platform.node() or "Linux",
            android_version="",
            termux_prefix="",
            home=str(Path.home()),
            platform="desktop",
            has_gui=True,
        )

    def has_command(self, name: str) -> bool:
        return bool(self.commands.get(name))

    def summary(self) -> str:
        if self.platform == "android_app":
            return f"{self.device_model} (Android {self.android_version}, application)"
        if self.platform == "desktop":
            return f"{self.device_model} (desktop)"
        api = "installé" if self.termux_api_app else "absent"
        return f"{self.device_model} (Android {self.android_version}), Termux:API {api}"
