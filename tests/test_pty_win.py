"""Tests for the Windows ConPTY backend (run on Windows)."""

from __future__ import annotations

import os
import sys
import time
import unittest

if os.name == "nt":
    from edit_cubed.pty_win import WinPtySession
else:  # pragma: no cover - Windows only
    WinPtySession = None  # type: ignore[assignment]

CHILD = r"""
import sys
print("READY", flush=True)
line = sys.stdin.readline().strip()
print("GOT:" + line, flush=True)
"""


@unittest.skipUnless(os.name == "nt", "ConPTY pseudo consoles only")
class WinPtySessionTests(unittest.TestCase):
    def _session(self) -> "WinPtySession":
        return WinPtySession([sys.executable, "-u", "-c", CHILD], 60, 10)

    def _wait_for(self, chunks: list[bytes], needle: bytes, timeout: float = 10.0) -> bytes:
        end = time.time() + timeout
        while time.time() < end:
            data = b"".join(chunks)
            if needle in data:
                return data
            time.sleep(0.02)
        self.fail(f"timed out waiting for {needle!r}; got {b''.join(chunks)[-400:]!r}")

    def test_round_trip_and_exit_code(self):
        chunks: list[bytes] = []
        session = self._session()
        session.on_output = chunks.append
        try:
            self._wait_for(chunks, b"READY")
            session.write(b"hello\r\n")
            self._wait_for(chunks, b"GOT:hello")
            deadline = time.time() + 10.0
            while session.poll() is None and time.time() < deadline:
                time.sleep(0.02)
            self.assertEqual(session.poll(), 0)
        finally:
            session.close()

    def test_write_accepts_str(self):
        chunks: list[bytes] = []
        session = self._session()
        session.on_output = chunks.append
        try:
            self._wait_for(chunks, b"READY")
            session.write("text reply\r\n")  # terminal replies are str in the app
            self._wait_for(chunks, b"GOT:text reply")
        finally:
            session.close()

    def test_resize_is_applied(self):
        session = self._session()
        try:
            session.resize(40, 12)
            session.resize(1, 1)
            self.assertIsNone(session.poll())
        finally:
            session.close()

    def test_close_terminates_the_child(self):
        session = self._session()
        time.sleep(0.3)
        session.close()
        self.assertIsNotNone(session.poll())

    def test_callback_error_is_recorded(self):
        session = self._session()
        session.on_output = lambda chunk: (_ for _ in ()).throw(RuntimeError("boom"))
        try:
            end = time.time() + 10.0
            while session.callback_error is None and time.time() < end:
                time.sleep(0.02)
            self.assertIsInstance(session.callback_error, RuntimeError)
        finally:
            session.close()


if __name__ == "__main__":
    unittest.main()
