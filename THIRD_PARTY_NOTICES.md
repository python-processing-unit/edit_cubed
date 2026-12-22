# Third-party notices

## Microsoft Edit 2.0.0

`edit_cubed` bundles the unmodified release binaries of
[Microsoft Edit](https://github.com/microsoft/edit) v2.0.0 (`payload/`), so the
cube has something to run inside.

- License: MIT (full text in `payload/LICENSE-edit.txt`)
- Sources:
  - `payload/msedit-windows-x86_64.exe`, from `edit-2.0.0-x86_64-windows.zip` (`edit.exe`), SHA-256 `a04779216412e551ee1de3b3506e45b2fbae71d4f201468161009c0de54387ad`
  - `payload/msedit-linux-x86_64`, from `edit-2.0.0-x86_64-linux-gnu.tar.gz` (`edit`), SHA-256 `ff7600a8ce7d4f4e8c1470461d04965e31933a1de1983c0223b27d01d3beca5d`

The binaries are redistributed byte-for-byte as published on the release page;
`tools/fetch_payload.py` re-downloads and verifies them against the digests
recorded in `edit_cubed/payload.py`.

## Python standard library

The application code uses only the Python standard library. No third-party
Python packages are required at runtime.

## Build-time tools (not redistributed)

- [PyInstaller](https://pyinstaller.org/) (GPLv2 with bootloader exception), optional, for `tools/build_exe.py`.
- [Rust](https://www.rust-lang.org/) was used during development only, to compile small ConPTY probe programs under `.scratch/`, which is not part of the repository.
