"""Vince.exe giriş noktası (PyInstaller için)."""
import sys

from vince.ui.app import launch_app


def _parse_start_minimized(argv: list[str] | None = None) -> bool:
    args = sys.argv[1:] if argv is None else list(argv)
    return any(a in ("--minimized", "--mini", "/minimized") for a in args)


if __name__ == "__main__":
    launch_app(start_minimized=_parse_start_minimized())
