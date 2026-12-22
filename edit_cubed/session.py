"""Pick the platform pseudo terminal backend."""

from __future__ import annotations

import os
import sys


def create_session(argv: list[str], cols: int, rows: int, cwd: str | None = None):
    """Spawn *argv* inside a pseudo terminal sized *cols* x *rows*."""
    if os.name == "nt":
        from .pty_win import WinPtySession

        return WinPtySession(argv, cols, rows, cwd=cwd)
    if sys.platform.startswith("linux"):
        from .pty_posix import PosixPtySession

        return PosixPtySession(argv, cols, rows, cwd=cwd)
    raise OSError(f"unsupported platform for pseudo terminal: {sys.platform}")
