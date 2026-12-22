"""Locate the bundled Microsoft Edit executable that ships inside this package."""

from __future__ import annotations

import os
import platform
import sys

# Microsoft Edit release this package bundles. Keep in sync with payload/README.
MSEDIT_VERSION = "2.0.0"

_WINDOWS_NAME = "msedit-windows-x86_64.exe"
_LINUX_NAME = "msedit-linux-x86_64"

#: SHA-256 of the unmodified Microsoft Edit 2.0.0 release binaries.
PAYLOAD_SHA256 = {
    _WINDOWS_NAME: "a04779216412e551ee1de3b3506e45b2fbae71d4f201468161009c0de54387ad",
    _LINUX_NAME: "ff7600a8ce7d4f4e8c1470461d04965e31933a1de1983c0223b27d01d3beca5d",
}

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


def payload_sha256(path: str) -> str:
    """SHA-256 hex digest of a payload file."""
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 16), b""):
            h.update(block)
    return h.hexdigest()


def verify_payload(path: str | None = None) -> str:
    """Check the payload against its recorded digest; returns the digest."""
    if path is None:
        path = payload_path()
    name = os.path.basename(path)
    expected = PAYLOAD_SHA256.get(name)
    actual = payload_sha256(path)
    if expected is not None and actual != expected:
        raise PayloadError(
            f"bundled Microsoft Edit payload has an unexpected digest: {path}\n"
            f"expected {expected}\nactual   {actual}\n"
            "Run tools/fetch_payload.py to re-download it."
        )
    return actual
