"""Build a single-file edit_cubed executable with PyInstaller.

    py -3.13 tools/build_exe.py

Produces dist/edit_cubed.exe (Windows) or dist/edit_cubed (Linux) with the
Microsoft Edit payload and its licence bundled inside.
"""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main() -> int:
    try:
        import PyInstaller.__main__
    except ImportError:
        print(
            "edit_cubed: PyInstaller is required; run this through uv:\n"
            "    uv run --group build python tools/build_exe.py",
            file=sys.stderr,
        )
        return 1

    payload_dir = os.path.join(ROOT, "payload")
    if not os.path.isdir(payload_dir):
        print("edit_cubed: payload/ is missing; run tools/fetch_payload.py first", file=sys.stderr)
        return 1

    sep = ";" if os.name == "nt" else ":"
    args = [
        "--noconfirm",
        "--clean",
        "--onefile",
        "--name",
        "edit_cubed",
        "--distpath",
        os.path.join(ROOT, "dist"),
        "--workpath",
        os.path.join(ROOT, "build", "pyinstaller"),
        "--specpath",
        os.path.join(ROOT, "build"),
        "--paths",
        ROOT,
        "--add-data",
        f"{payload_dir}{sep}payload",
        os.path.join(ROOT, "tools", "launcher.py"),
    ]
    print("PyInstaller " + " ".join(args))
    PyInstaller.__main__.run(args)
    out = os.path.join(ROOT, "dist", "edit_cubed.exe" if os.name == "nt" else "edit_cubed")
    if not os.path.isfile(out):
        print(f"edit_cubed: build finished but {out} was not produced", file=sys.stderr)
        return 1
    print(f"built {out} ({os.path.getsize(out)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
