"""Unit tests for the VT emulator (no third-party test framework required)."""

from __future__ import annotations

import os
import unittest

from edit_cubed.terminal import BASE16, DEFAULT_BG, DEFAULT_FG, Terminal, palette256

FIXTURE_INITIAL = os.path.join(os.path.dirname(__file__), "fixtures", "edit_win_initial.raw")
FIXTURE_TYPED = os.path.join(os.path.dirname(__file__), "fixtures", "edit_win_typed.raw")


def cell(term: Terminal, x: int, y: int) -> tuple[str, int, int]:
    s = term.screen
    return s.chars[y][x], s.fg[y][x], s.bg[y][x]


def line(term: Terminal, y: int) -> str:
    return "".join(term.screen.chars[y])


class CursorAndTextTests(unittest.TestCase):
    def test_plain_text(self):
        t = Terminal(10, 3)
        t.feed(b"abc")
        self.assertEqual(line(t, 0), "abc       ")
        self.assertEqual((t.screen.cx, t.screen.cy), (3, 0))

    def test_control_characters(self):
        t = Terminal(10, 3)
        t.feed(b"abc\r\ndef")
        self.assertEqual(line(t, 0), "abc       ")
        self.assertEqual(line(t, 1), "def       ")
        t.feed(b"\bX")
        self.assertEqual(line(t, 1), "deX       ")
        t.feed(b"\tY")
        self.assertEqual(line(t, 1), "deX     Y ")

    def test_autowrap_and_scroll(self):
        t = Terminal(5, 2)
        t.feed(b"abcdefg")
        self.assertEqual(line(t, 0), "abcde")
        self.assertEqual(line(t, 1), "fg   ")

    def test_wraps_only_on_next_char(self):
        t = Terminal(5, 2)
        t.feed(b"abcde")
        self.assertEqual((t.screen.cx, t.screen.cy), (4, 0))
        t.feed(b"X")
        self.assertEqual(line(t, 0), "abcde")
        self.assertEqual(line(t, 1), "X    ")

    def test_wide_character_occupies_two_cells(self):
        t = Terminal(6, 2)
        t.feed("a中b".encode())
        self.assertEqual(t.screen.chars[0][:4], ["a", "中", "", "b"])
        self.assertEqual((t.screen.cx, t.screen.cy), (4, 0))

    def test_wide_character_wraps_at_last_column(self):
        t = Terminal(3, 2)
        t.feed("ab中".encode())
        self.assertEqual(line(t, 0), "ab ")
        self.assertEqual(t.screen.chars[1][:2], ["中", ""])

    def test_combining_mark_attaches_to_previous_cell(self):
        t = Terminal(6, 2)
        t.feed("e\u0301x".encode())
        self.assertEqual(t.screen.chars[0][0], "e\u0301")
        self.assertEqual(t.screen.chars[0][1], "x")


class CsiTests(unittest.TestCase):
    def test_cursor_positioning(self):
        t = Terminal(10, 5)
        t.feed(b"\x1b[3;4HX")
        self.assertEqual(cell(t, 3, 2)[0], "X")
        t.feed(b"\x1b[AY")  # cursor up
        self.assertEqual(cell(t, 4, 1)[0], "Y")
        t.feed(b"\x1b[2DZ")  # cursor back 2 -> column 3
        self.assertEqual(cell(t, 3, 1)[0], "Z")
        t.feed(b"\x1b[5GQ")  # absolute column
        self.assertEqual(cell(t, 4, 1)[0], "Q")
        t.feed(b"\x1b[2dW")  # absolute row
        self.assertEqual(cell(t, 5, 1)[0], "W")

    def test_erase_line_and_display(self):
        t = Terminal(8, 3)
        t.feed(b"abcdefgh\r\n12345678\r\nABCDEFGH")
        t.feed(b"\x1b[2;4H\x1b[K")  # erase to end of line 2
        self.assertEqual(line(t, 1), "123     ")
        t.feed(b"\x1b[1;8H\x1b[1J")  # erase from start through column 7
        self.assertEqual(line(t, 0), "        ")
        t.feed(b"\x1b[2J")
        self.assertEqual([line(t, i).strip() for i in range(3)], ["", "", ""])

    def test_insert_delete_chars_and_lines(self):
        t = Terminal(8, 3)
        t.feed(b"abcdefgh\r\n12345678\r\nABCDEFGH")
        t.feed(b"\x1b[1;3H\x1b[2@")  # insert 2 blanks at column 2
        self.assertEqual(line(t, 0), "ab  cdef")
        t.feed(b"\x1b[1;3H\x1b[2P")  # delete the 2 inserted chars
        self.assertEqual(line(t, 0), "abcdef  ")
        t.feed(b"\x1b[2;1H\x1b[1L")  # insert a line at row 1
        self.assertEqual(line(t, 1), "        ")
        self.assertEqual(line(t, 2), "12345678")

    def test_scroll_region(self):
        t = Terminal(4, 5)
        t.feed(b"row0\r\nrow1\r\nrow2\r\nrow3\r\nrow4")
        t.feed(b"\x1b[2;4r")  # region rows 1..3, cursor homes
        t.feed(b"\x1b[4;1H\nnew")
        self.assertEqual(line(t, 0), "row0")
        self.assertEqual(line(t, 1), "row2")
        self.assertEqual(line(t, 2), "row3")
        self.assertEqual(line(t, 3), "new ")
        self.assertEqual(line(t, 4), "row4")

    def test_reverse_index_scrolls_region_down(self):
        t = Terminal(4, 4)
        t.feed(b"a\r\nb\r\nc\r\nd")
        t.feed(b"\x1b[2;4r\x1b[2;1H\x1bM")
        self.assertEqual(line(t, 0), "a   ")
        self.assertEqual(line(t, 1), "    ")
        self.assertEqual(line(t, 2), "b   ")
        self.assertEqual(line(t, 3), "c   ")


class SgrTests(unittest.TestCase):
    def test_basic_colors(self):
        t = Terminal(10, 2)
        t.feed(b"\x1b[31;44mR\x1b[0mN")
        self.assertEqual(cell(t, 0, 0), ("R", BASE16[1], BASE16[4]))
        self.assertEqual(cell(t, 1, 0), ("N", DEFAULT_FG, DEFAULT_BG))

    def test_bright_and_bold(self):
        t = Terminal(10, 2)
        t.feed(b"\x1b[1;31mA\x1b[0;91mB\x1b[0m")
        self.assertEqual(cell(t, 0, 0)[1], BASE16[9])
        self.assertEqual(cell(t, 1, 0)[1], BASE16[9])

    def test_256_and_truecolor(self):
        t = Terminal(10, 2)
        t.feed(b"\x1b[38;5;196;48;5;21mA\x1b[0m")
        self.assertEqual(cell(t, 0, 0), ("A", palette256(196), palette256(21)))
        t.feed(b"\x1b[38;2;1;2;3;48;2;250;251;252mB\x1b[0m")
        self.assertEqual(cell(t, 1, 0), ("B", 0x010203, 0xFAFBFC))
        t.feed(b"\x1b[38:2::4:5:6mC\x1b[0m")
        self.assertEqual(cell(t, 2, 0)[1], 0x040506)

    def test_reverse_and_defaults(self):
        t = Terminal(10, 2)
        t.feed(b"\x1b[31;42;7mX\x1b[0m\x1b[39;49mY")
        self.assertEqual(cell(t, 0, 0), ("X", BASE16[2], BASE16[1]))
        self.assertEqual(cell(t, 1, 0), ("Y", DEFAULT_FG, DEFAULT_BG))

    def test_palette_256_reference_values(self):
        self.assertEqual(palette256(0), 0x000000)
        self.assertEqual(palette256(15), 0xFFFFFF)
        self.assertEqual(palette256(16), 0x000000)
        self.assertEqual(palette256(196), 0xFF0000)
        self.assertEqual(palette256(21), 0x0000FF)
        self.assertEqual(palette256(232), 0x080808)
        self.assertEqual(palette256(255), 0xEEEEEE)


class ScreenModeTests(unittest.TestCase):
    def test_alternate_screen_round_trip(self):
        t = Terminal(8, 3)
        t.feed(b"main\x1b[?1049hALT")
        self.assertEqual(line(t, 0), "ALT     ")
        self.assertIs(t.screen, t.alternate)
        t.feed(b"\x1b[?1049l")
        self.assertIs(t.screen, t.primary)
        self.assertEqual(line(t, 0), "main    ")
        self.assertEqual((t.screen.cx, t.screen.cy), (4, 0))

    def test_cursor_visibility_and_multi_param_modes(self):
        t = Terminal(8, 3)
        t.feed(b"\x1b[?25l\x1b[?1002;1006;2004h")
        self.assertFalse(t.cursor_visible)
        self.assertTrue({1002, 1006, 2004} <= t.modes)
        t.feed(b"\x1b[?1004;2004l\x1b[?25h")
        self.assertTrue(t.cursor_visible)
        self.assertNotIn(2004, t.modes)
        self.assertIn(1002, t.modes)

    def test_save_and_restore_cursor(self):
        t = Terminal(8, 3)
        t.feed(b"\x1b[31m\x1b[2;3H\x1b7\x1b[0m\x1b[H\x1b8X")
        ch, fg, _bg = cell(t, 2, 1)
        self.assertEqual(ch, "X")
        self.assertEqual(fg, BASE16[1])

    def test_sequences_split_across_feeds(self):
        t = Terminal(8, 3)
        for byte in b"\x1b[2;3H\x1b[38;2;9;8;7mQ":
            t.feed(bytes([byte]))
        self.assertEqual(cell(t, 2, 1), ("Q", 0x090807, DEFAULT_BG))

    def test_utf8_split_across_feeds(self):
        t = Terminal(8, 3)
        data = "é中".encode()
        t.feed(data[:1])
        t.feed(data[1:3])
        t.feed(data[3:])
        self.assertEqual(t.screen.chars[0][:3], ["é", "中", ""])

    def test_resize(self):
        t = Terminal(8, 3)
        t.feed(b"abcdefgh\r\nijklmnop")
        t.resize(4, 2)
        self.assertEqual(line(t, 0), "abcd")
        self.assertEqual(line(t, 1), "ijkl")
        t.resize(10, 4)
        self.assertEqual(len(t.screen.chars), 4)
        self.assertEqual(len(t.screen.chars[0]), 10)

    def test_full_reset(self):
        t = Terminal(8, 3)
        t.feed(b"\x1b[31mabc\x1b[?25l\x1bc")
        self.assertEqual(line(t, 0), "        ")
        self.assertTrue(t.cursor_visible)
        t.feed(b"Z")
        self.assertEqual(cell(t, 0, 0), ("Z", DEFAULT_FG, DEFAULT_BG))


class ReplyTests(unittest.TestCase):
    def test_device_status_report(self):
        replies: list[str] = []
        t = Terminal(20, 5, respond=replies.append)
        t.feed(b"\x1b[3;7H\x1b[6n")
        self.assertEqual(replies, ["\x1b[3;7R"])
        t.feed(b"\x1b[5n")
        self.assertEqual(replies[-1], "\x1b[0n")

    def test_window_size_queries(self):
        replies: list[str] = []
        t = Terminal(20, 5, respond=replies.append)
        t.feed(b"\x1b[18t\x1b[14t")
        self.assertEqual(replies, ["\x1b[8;5;20t", "\x1b[4;80;160t"])

    def test_osc_color_queries(self):
        replies: list[str] = []
        t = Terminal(20, 5, respond=replies.append)
        t.feed(b"\x1b]11;?\x07")
        self.assertEqual(len(replies), 1)
        self.assertTrue(replies[0].startswith("\x1b]11;rgb:"))
        t.feed(b"\x1b]10;?\x1b\\")
        self.assertEqual(len(replies), 2)
        self.assertTrue(replies[1].startswith("\x1b]10;rgb:"))

    def test_palette_query_is_not_answered(self):
        replies: list[str] = []
        t = Terminal(20, 5, respond=replies.append)
        t.feed(b"\x1b]4;0;?;1;?\x07")
        self.assertEqual(replies, [])


@unittest.skipUnless(
    os.path.exists(FIXTURE_INITIAL) and os.path.exists(FIXTURE_TYPED), "real Edit capture fixtures missing"
)
class RealEditOutputTests(unittest.TestCase):
    """Parses raw captures of Microsoft Edit 2.0.0 (Windows ConPTY, 80x24)."""

    @classmethod
    def setUpClass(cls):
        with open(FIXTURE_INITIAL, "rb") as f:
            cls.initial = f.read()
        with open(FIXTURE_TYPED, "rb") as f:
            cls.typed = f.read()
        cls.term = Terminal(80, 24)
        cls.term.feed(cls.initial)

    def test_initial_screen_shows_editor_chrome(self):
        text = "\n".join(self.term.text_lines())
        self.assertTrue(text.startswith(" File  Edit  View  Help"), text[:80])
        self.assertIn("hello from edit_cubed", text)
        self.assertIn("second line", text)
        self.assertIn("indented", text)
        self.assertIn("[Plain Text]  [LF]  [UTF-8]  [Tabs:4]  1:1", text)
        self.assertIn("[edit_cubed_fixture.txt]", text)
        self.assertIs(self.term.screen, self.term.alternate)

    def test_gutter_is_box_drawing(self):
        self.assertEqual(self.term.screen.chars[1][2], "\u2502")
        self.assertEqual(self.term.screen.chars[22][2], "\u2502")

    def test_menu_bar_and_status_colors(self):
        # Row 0 carries the menu bar with an accent background.
        bg0 = self.term.screen.bg[0][0]
        self.assertNotEqual(bg0, DEFAULT_BG)
        # Text cells use the editor's foreground colour.
        fg_text = self.term.screen.fg[1][6]
        self.assertNotEqual(fg_text, bg0)

    def test_typing_updates_buffer_and_status(self):
        self.term.feed(self.typed)
        text = "\n".join(self.term.text_lines())
        self.assertIn("typed text hello from edit_cubed", text)
        self.assertIn("1:12  *", text)
        self.assertIn("4 │", text)


if __name__ == "__main__":
    unittest.main()
