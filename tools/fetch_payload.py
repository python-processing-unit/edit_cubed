"""Download the Microsoft Edit release binaries that edit_cubed bundles.

Usage (from the repository root):

    python tools/fetch_payload.py            # current platform only
    python tools/fetch_payload.py --all      # Windows + Linux payloads

Files land in payload/ and are checked against the SHA-256 digests recorded in
edit_cubed/payload.py. Only Python's standard library is used.
"""

from __future__ import annotations

import io
import os
import stat
import sys
import tarfile
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from edit_cubed.payload import (  # noqa: E402
    MSEDIT_VERSION,
    PAYLOAD_SHA256,
    payload_dir,
    payload_filename,
    payload_sha256,
)

BASE_URL = "https://github.com/microsoft/edit/releases/download/v{version}/{asset}"

#: target file name -> (release asset, member inside the archive)
PAYLOADS = {
    "msedit-windows-x86_64.exe": ("edit-{v}-x86_64-windows.zip", "edit.exe"),
    "msedit-linux-x86_64": ("edit-{v}-x86_64-linux-gnu.tar.gz", "edit"),
}
LICENSE_MEMBER = "LICENSE"


def _download(url: str) -> bytes:
    print(f"GET {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "edit_cubed-fetch-payload"})
    with urllib.request.urlopen(req, timeout=180) as resp:
        return resp.read()


def _extract(asset_name: str, data: bytes) -> tuple[dict[str, bytes], dict[str, bytes]]:
    """Return ({basename: bytes} for the requested files, {name: bytes} for the license)."""
    wanted: dict[str, bytes] = {}
    license: dict[str, bytes] = {}
    if asset_name.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for name in zf.namelist():
                base = os.path.basename(name)
                if not base:
                    continue
                if base == "edit.exe":
                    wanted[base] = zf.read(name)
                elif base == LICENSE_MEMBER:
                    license[base] = zf.read(name)
    else:
        with tarfile.open(fileobj=io.BytesIO(data)) as tf:
            for member in tf.getmembers():
                base = os.path.basename(member.name)
                if not member.isfile() or not base:
                    continue
                if base == "edit":
                    wanted[base] = tf.extractfile(member).read()
                elif base == LICENSE_MEMBER:
                    license[base] = tf.extractfile(member).read()
    return wanted, license


def _atomic_write(path: str, data: bytes) -> None:
    tmp = path + ".download"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def fetch(target_name: str) -> None:
    asset_tpl, member = PAYLOADS[target_name]
    asset = asset_tpl.format(v=MSEDIT_VERSION)
    url = BASE_URL.format(version=MSEDIT_VERSION, asset=asset)
    blob = _download(url)
    files, license = _extract(asset, blob)
    data = files.get(member)
    if data is None:
        raise SystemExit(f"edit_cubed: {member!r} not found inside {asset}")
    digest = payload_sha256_bytes(data)
    expected = PAYLOAD_SHA256.get(target_name)
    if expected and digest != expected:
        raise SystemExit(
            f"edit_cubed: digest mismatch for {target_name}\n  expected {expected}\n  actual   {digest}"
        )
    out_dir = payload_dir()
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, target_name)
    _atomic_write(out_path, data)
    if target_name.startswith("msedit-linux"):
        mode = os.stat(out_path).st_mode
        os.chmod(out_path, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    for lname, ldata in license.items():
        _atomic_write(os.path.join(out_dir, "LICENSE-edit.txt"), ldata)
        break
    print(f"  -> {out_path} ({len(data)} bytes, sha256 {digest[:16]}...)")
    verify = payload_sha256(out_path)
    if verify != digest:
        raise SystemExit(f"edit_cubed: written file digest changed for {out_path}")


def payload_sha256_bytes(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


def main(argv: list[str]) -> int:
    if "--all" in argv:
        targets = list(PAYLOADS)
    else:
        try:
            targets = [payload_filename()]
        except Exception as err:  # unsupported platform
            print(f"edit_cubed: {err}", file=sys.stderr)
            return 1
    for target in targets:
        fetch(target)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
