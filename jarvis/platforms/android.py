from __future__ import annotations

import os
import sys


def is_android() -> bool:
    return sys.platform == "android" or "ANDROID_ROOT" in os.environ


def android_env():
    """Construit EnvInfo depuis l'APK, sans Termux."""
    from android import mActivity  # type: ignore
    from jnius import autoclass  # type: ignore

    from ..env import EnvInfo

    Build = autoclass("android.os.Build")
    try:
        Version = autoclass("android.os.Build$VERSION")
        android_version = str(Version.RELEASE)
    except Exception:
        android_version = "?"
    context = mActivity.getApplicationContext()
    app_info = context.getApplicationInfo()
    data_dir = str(context.getFilesDir().getAbsolutePath())
    native_dir = str(getattr(app_info, "nativeLibraryDir", "") or "")
    return EnvInfo.for_android(
        device_model=str(getattr(Build, "MODEL", "Android")),
        android_version=android_version,
        app_data_dir=data_dir,
        native_library_dir=native_dir,
    )


def android_personal_data_tools(cfg, env):
    from ..tools.personal_data import build_personal_data_tools

    return build_personal_data_tools(cfg, env)


def android_phone_tool(cfg, env):
    from ..tools import Tool
    from ..tools.android_phone import AndroidPhoneTool

    try:
        impl = AndroidPhoneTool(cfg, env)
    except Exception:
        return None
    schema = impl.schema()
    if not schema or not impl.actions:
        return None
    compact = impl.compact_schema() or schema
    read = impl.read_schema() or compact
    return Tool(
        name=impl.name,
        description=schema["function"]["description"],
        parameters=schema["function"]["parameters"],
        risk=impl.risk,
        execute=impl.execute,
        compact_description=compact["function"]["description"],
        compact_parameters=compact["function"]["parameters"],
        read_description=read["function"]["description"],
        read_parameters=read["function"]["parameters"],
    )
