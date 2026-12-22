"""Locate the bundled Microsoft Edit executable that ships inside this package."""

from __future__ import annotations

import os
import platform
import sys

# Microsoft Edit release this package bundles. Keep in sync with payload/README.
MSEDIT_VERSION = "2.0.0"

_WINDOWS_NAME = "msedit-windows-x86_64.exe"
_LINUX_NAME = "msedit-linux-x86_64"

_X86_64 = {"x86_64", "amd64", "x64"}


class PayloadError(RuntimeError):
    """Raised when the bundled Microsoft Edit executable cannot be located."""


def payload_filename(os_name: str | None = None, machine: str | None = None) -> str:
    """Return the payload file name for the given (or current) platform."""
    os_name = os_name or ("nt" if os.name == "nt" else "posix")
    machine = (machine or platform.machine()).lower()
    if os_name == "nt":
        if machine in _X86_64:
            return _WINDOWS_NAME
    elif os_name == "posix":
        if sys.platform.startswith("linux") and machine in _X86_64:
            return _LINUX_NAME
    raise PayloadError(
        "no bundled Microsoft Edit payload for this platform "
        f"(os={os_name!r}, machine={machine!r}); only x86_64 Windows and x86_64 Linux are supported"
    )


def payload_dir() -> str:
    """Directory holding the bundled payload, whether running from source or frozen."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return os.path.join(sys._MEIPASS, "payload")
    # Source checkout: <repo>/edit_cubed/payload.py -> <repo>/payload
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(repo_root, "payload")


def payload_path() -> str:
    """Absolute path of the bundled Microsoft Edit executable for this platform."""
    path = os.path.join(payload_dir(), payload_filename())
    if not os.path.isfile(path):
        raise PayloadError(
            f"bundled Microsoft Edit payload is missing: {path}\n"
            "Run tools/fetch_payload.py to download it into payload/."
        )
    return path
