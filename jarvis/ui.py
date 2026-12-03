from __future__ import annotations

import os
import re
import sys
import threading
import time

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def color_enabled() -> bool:
    return (
        sys.stdout.isatty()
        and os.environ.get("NO_COLOR") is None
        and os.environ.get("TERM") != "dumb"
    )


def _paint(text: str, code: str) -> str:
    if not color_enabled():
        return text
    return f"\x1b[{code}m{text}\x1b[0m"


def bold(text: str) -> str:
    return _paint(text, "1")


def dim(text: str) -> str:
    return _paint(text, "2")


def red(text: str) -> str:
    return _paint(text, "31")


def green(text: str) -> str:
    return _paint(text, "32")


def yellow(text: str) -> str:
    return _paint(text, "33")


def blue(text: str) -> str:
    return _paint(text, "34")


def cyan(text: str) -> str:
    return _paint(text, "36")


def info(text: str) -> None:
    print(text)


def warn(text: str) -> None:
    print(yellow(f"⚠ {text}"), file=sys.stderr)


def error(text: str) -> None:
    print(red(f"✖ {text}"), file=sys.stderr)


def ok(text: str) -> None:
    print(green(f"✔ {text}"))


def strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", str(text))


def truncate(text: str, limit: int = 300) -> str:
    text = str(text)
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 20)] + f"… (+{len(text) - limit} car.)"


def clean_display(text: str, limit: int = 4000) -> str:
    """Nettoie une sortie pour l'affichage terminal."""
    text = strip_ansi(str(text))
    text = "".join(ch for ch in text if ch in "\n\t" or ord(ch) >= 32)
    text = re.sub(r"\n{4,}", "\n\n\n", text)
    return truncate(text, limit)


def _terminal_columns() -> int:
    """Largeur réelle du terminal, avec un repli sûr hors TTY."""
    try:
        columns = os.get_terminal_size(sys.stdout.fileno()).columns
    except OSError:
        columns = 80
    return max(2, columns)


def _fit_spinner_line(text: str, columns: int) -> str:
    """Tronque une ligne de spinner pour éviter le retour à la ligne.

    Quand la ligne dépasse la largeur du terminal, le terminal passe à la
    ligne suivante ; le ``\\r`` suivant ne revient alors qu'au début de cette
    nouvelle ligne, ce qui laisse une trace par frame. On réserve une colonne
    pour éviter ce phénomène, même sur un terminal Termux étroit.
    """
    limit = max(1, columns - 1)
    text = " ".join(str(text).splitlines())
    if len(text) <= limit:
        return text
    if limit == 1:
        return text[:1]
    return text[: limit - 1] + "…"


class Spinner:
    """Petit indicateur d'attente, silencieux si la sortie n'est pas un TTY."""

    def __init__(self, label: str = "réflexion") -> None:
        self.label = label
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._started_at = 0.0

    def start(self) -> "Spinner":
        if self._thread is not None:
            return self
        if not color_enabled():
            return self
        self._stop.clear()
        self._started_at = time.monotonic()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def _run(self) -> None:
        frames = "|/-\\"
        index = 0
        while not self._stop.wait(0.15):
            elapsed = int(time.monotonic() - self._started_at)
            text = strip_ansi(
                f"{frames[index % len(frames)]} {self.label} {elapsed}s"
            )
            line = _fit_spinner_line(text, _terminal_columns())
            sys.stdout.write(f"\r{line}\x1b[K")
            sys.stdout.flush()
            index += 1

    def stop(self) -> None:
        if self._thread is None:
            return
        self._stop.set()
        self._thread.join(timeout=0.5)
        self._thread = None
        sys.stdout.write("\r\x1b[K")
        sys.stdout.flush()

    def __enter__(self) -> "Spinner":
        return self.start()

    def __exit__(self, *exc_info: object) -> None:
        self.stop()
