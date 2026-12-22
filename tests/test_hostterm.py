"""Tests for host terminal input translation (no third-party framework)."""

from __future__ import annotations

import sys
import types
import unittest

from edit_cubed import hostterm
from edit_cubed.hostterm import HostTerminal, windows_key_bytes


class WindowsKeyBytesTests(unittest.TestCase):
    def test_backspace_becomes_del(self):
        # Windows consoles report the Backspace key as ^H, while terminals send
        # DEL; Microsoft Edit deletes a character only for DEL.
        self.assertEqual(windows_key_bytes("\x08"), b"\x7f")

    def test_ctrl_backspace_becomes_ctrl_h(self):
        # Ctrl+Backspace arrives as DEL and becomes ^H, which Edit binds to
        # deleting the previous word.
        self.assertEqual(windows_key_bytes("\x7f"), b"\x08")

    def test_other_characters_pass_through(self):
        cases = {
            "a": b"a",
            " ": b" ",
            "\r": b"\r",
            "\t": b"\t",
            "\x1b": b"\x1b",
            "\x01": b"\x01",
            "\u00e9": "\u00e9".encode("utf-8"),
            "\u4e2d": "\u4e2d".encode("utf-8"),
        }
        for ch, expected in cases.items():
            with self.subTest(ch=ch):
                self.assertEqual(windows_key_bytes(ch), expected)

    def test_shift_tab_has_a_sequence(self):
        self.assertEqual(hostterm._WIN_KEY_SEQUENCES.get("\x0f"), b"\x1b[Z")


class _FakeMsvcrt(types.ModuleType):
    def __init__(self, chars: list[str]) -> None:
        super().__init__("msvcrt")
        self._chars = list(chars)

    def getwch(self) -> str:
        if not self._chars:
            raise EOFError("no more input")
        return self._chars.pop(0)


class WindowsReadLoopTests(unittest.TestCase):
    def test_keys_are_translated_into_queue(self):
        fake = _FakeMsvcrt(["h", "i", "\x08", "\xe0", "K", "\xe0", "S", "\x7f"])
        previous = sys.modules.get("msvcrt")
        sys.modules["msvcrt"] = fake
        try:
            term = HostTerminal()
            term._started = True
            term._read_input_windows()
        finally:
            if previous is None:
                sys.modules.pop("msvcrt", None)
            else:
                sys.modules["msvcrt"] = previous
        got = []
        while not term.input_queue.empty():
            got.append(term.input_queue.get_nowait())
        self.assertEqual(
            got,
            [b"h", b"i", b"\x7f", b"\x1b[D", b"\x1b[3~", b"\x08"],
        )


if __name__ == "__main__":
    unittest.main()
