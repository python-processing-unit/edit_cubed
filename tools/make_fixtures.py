"""Record real Microsoft Edit output as test fixtures (Windows, ConPTY).

Writes tests/fixtures/edit_win_initial.raw and edit_win_typed.raw, captured at
80x24 while Edit 2.0.0 opens a small file and receives some typed text.
Run this from the repository root with the bundled payload in place:

    py -3.13 tools/make_fixtures.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from edit_cubed import payload  # noqa: E402
from edit_cubed.session import create_session  # noqa: E402

SAMPLE_TEXT = "hello from edit_cubed\nsecond line\n\tindented\n"
FIXTURES = os.path.join(ROOT, "tests", "fixtures")


def main() -> int:
    os.makedirs(FIXTURES, exist_ok=True)
    tmpdir = tempfile.mkdtemp(prefix="edit_cubed_fixture_")
    sample = os.path.join(tmpdir, "edit_cubed_fixture.txt")
    with open(sample, "w", encoding="utf-8", newline="") as f:
        f.write(SAMPLE_TEXT)

    phases: list[list[bytes]] = [[], [], []]
    phase = 0

    def on_output(chunk: bytes) -> None:
        phases[phase].append(chunk)

    s = create_session([payload.payload_path(), sample], 80, 24)
    s.on_output = on_output
    time.sleep(1.5)
    phase = 1
    s.write(b"typed text ")
    time.sleep(0.7)
    phase = 2
    s.close()

    initial = b"".join(phases[0])
    typed = b"".join(phases[1])
    with open(os.path.join(FIXTURES, "edit_win_initial.raw"), "wb") as f:
        f.write(initial)
    with open(os.path.join(FIXTURES, "edit_win_typed.raw"), "wb") as f:
        f.write(typed)
    print(f"initial: {len(initial)} bytes, typed: {len(typed)} bytes")
    try:
        os.remove(sample)
        os.rmdir(tmpdir)
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
