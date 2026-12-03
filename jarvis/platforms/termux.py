from __future__ import annotations

from typing import Any

from ..env import EnvInfo


def termux_env() -> EnvInfo:
    return EnvInfo.detect()
