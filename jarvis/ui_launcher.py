from __future__ import annotations

import os
import sys


def has_display() -> bool:
    if sys.platform.startswith("linux"):
        return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return sys.platform in {"darwin", "win32", "android"}


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="jarvis-ui",
        description="Lance Jarvis en TUI ou en GUI selon l'environnement.",
    )
    parser.add_argument(
        "--ui",
        choices=["auto", "tui", "gui"],
        default="auto",
        help="auto: GUI si un affichage est disponible, sinon TUI",
    )
    args = parser.parse_args(argv)

    use_gui = args.ui == "gui" or (args.ui == "auto" and has_display())
    if use_gui:
        try:
            from .gui.app import main as gui_main

            return gui_main([])
        except Exception as exc:
            if args.ui == "gui":
                print(f"Interface graphique indisponible: {exc}", file=sys.stderr)
                return 2
            print(
                f"Interface graphique indisponible ({exc}); passage au TUI.",
                file=sys.stderr,
            )
    from .cli import main as tui_main

    return tui_main([])


if __name__ == "__main__":
    raise SystemExit(main())
