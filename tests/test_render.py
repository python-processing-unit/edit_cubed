"""Tests for the cube renderer and ANSI frame encoder."""

from __future__ import annotations

import math
import unittest

from edit_cubed.render import (
    CubeRenderer,
    encode_frame,
    prepare_texture,
    rotation_matrix,
    sanitize_cell_char,
    transpose,
)
from edit_cubed.terminal import DEFAULT_BG, Terminal


def make_terminal(cols: int, rows: int) -> Terminal:
    """Terminal whose every cell holds a distinct, identifiable pattern."""
    t = Terminal(cols, rows)
    for r in range(rows):
        text = "".join(chr(ord("A") + (r * 7 + c) % 26) for c in range(cols))
        t.feed(f"\x1b[{r + 1};1H".encode() + text.encode())
    return t


class RotationTests(unittest.TestCase):
    def test_identity(self):
        m = rotation_matrix(0.0, 0.0)
        for i in range(3):
            for j in range(3):
                self.assertAlmostEqual(m[i][j], 1.0 if i == j else 0.0)

    def test_rotation_is_orthonormal(self):
        for yaw in (0.1, 0.9, 2.3, -1.2):
            for pitch in (0.2, 0.45, -0.3):
                m = rotation_matrix(yaw, pitch)
                mt = transpose(m)
                prod = [[sum(m[i][k] * m[j][k] for k in range(3)) for j in range(3)] for i in range(3)]
                for i in range(3):
                    for j in range(3):
                        self.assertAlmostEqual(prod[i][j], 1.0 if i == j else 0.0, places=9)
                self.assertAlmostEqual(mt[0][0], m[0][0])

    def test_yaw_quarter_turn(self):
        m = rotation_matrix(math.pi / 2, 0.0)
        # local +x should rotate onto world -z (towards the viewer)
        self.assertAlmostEqual(m[0][0], 0.0, places=9)
        self.assertAlmostEqual(m[2][0], -1.0, places=9)


class TextureTests(unittest.TestCase):
    def test_sanitize(self):
        self.assertEqual(sanitize_cell_char(""), " ")
        self.assertEqual(sanitize_cell_char("A"), "A")
        self.assertEqual(sanitize_cell_char("\u4e2d"), "?")  # wide character
        self.assertEqual(sanitize_cell_char("e\u0301"), "e")  # combining mark dropped
        self.assertEqual(sanitize_cell_char("\x1b"), " ")

    def test_prepare_texture_copies_and_sanitizes(self):
        t = Terminal(6, 2)
        t.feed("\x1b[31mAB\u4e2dD\x1b[0m".encode())
        chars, fg, bg = prepare_texture(t)
        self.assertEqual(chars[0], ["A", "B", "?", " ", "D", " "])
        self.assertEqual(fg[0][0], 0xCD0000)
        self.assertEqual(bg[0][0], DEFAULT_BG)
        # Mutating the terminal afterwards must not affect the snapshot.
        t.feed(b"\x1b[1;1HZ")
        self.assertEqual(chars[0][0], "A")


class FaceOnTests(unittest.TestCase):
    def setUp(self):
        self.term = make_terminal(24, 12)
        self.tex = prepare_texture(self.term)
        self.renderer = CubeRenderer(120, 40, screen_size=(24, 12))
        self.renderer.pitch_cos = 1.0
        self.renderer.side = min(self.renderer.fit_side, 24 / CubeRenderer.FACE_MAGNIFICATION)
        self.chars, self.fg, self.bg = self.renderer.frame_cells(self.tex, 0.0, 0.0)

    def test_front_face_shows_texture_unmirrored(self):
        # Find the bounding box of cube cells (those that differ from the star field).
        rows = [r for r in range(40) if any(self.chars[r][c] == self.tex[0][0][0] for c in range(120))]
        self.assertTrue(rows, "texture row 0 not found on screen")
        # Locate the first texture row exactly and compare its characters to the texture.
        hit_row = None
        for r in rows:
            row = self.chars[r]
            for start in range(120 - 24 + 1):
                if row[start : start + 24] == self.tex[0][0]:
                    hit_row = (r, start)
                    break
            if hit_row:
                break
        self.assertIsNotNone(hit_row, "no screen row reproduces texture row 0 in order")
        r0, start0 = hit_row
        # The row below should be texture row 1 at the same columns (perspective
        # makes rows slightly wider, but the left edge stays within one cell).
        self.assertTrue(any(
            self.chars[r][c : c + 24] == self.tex[0][1] for r in (r0 + 1,) for c in range(start0 - 1, start0 + 2)
        ), "texture row 1 missing below row 0")

    def test_cube_covers_a_sane_fraction_of_the_screen(self):
        covered = 0
        for r in range(40):
            for c in range(120):
                if (self.chars[r][c], self.bg[r][c]) != self._background_cell(r, c):
                    covered += 1
        self.assertGreater(covered, 120)
        self.assertLess(covered, 120 * 40 * 0.6)

    def _background_cell(self, r, c):
        return self.renderer._bg_rows[r][0][c], self.renderer._bg_rows[r][2][c]

    def _mean_cube_luma(self, renderer, yaw, pitch):
        chars, fg, bg = renderer.frame_cells(self.tex, yaw, pitch)
        bg_cells = {
            (renderer._bg_rows[r][0][c], renderer._bg_rows[r][2][c])
            for r in range(renderer.rows)
            for c in range(renderer.cols)
        }
        total = 0
        n = 0
        for r in range(renderer.rows):
            for c in range(renderer.cols):
                if (chars[r][c], bg[r][c]) in bg_cells:
                    continue
                # Only count textured cells (exclude star glyphs left visible
                # through... nothing: cube cells always overwrite the star field).
                f = fg[r][c]
                total += ((f >> 16) & 0xFF) + ((f >> 8) & 0xFF) + (f & 0xFF)
                n += 1
        return total / max(1, n)

    def test_faces_towards_the_light_are_brighter(self):
        renderer = CubeRenderer(120, 40, screen_size=(24, 12))
        face_on = self._mean_cube_luma(renderer, 0.0, 0.0)
        angled = self._mean_cube_luma(renderer, 0.9, 0.0)
        self.assertGreater(face_on, angled * 1.1)

    def test_back_face_reads_left_to_right_from_behind(self):
        renderer = CubeRenderer(120, 40, screen_size=(24, 12))
        chars, _fg, _bg = renderer.frame_cells(self.tex, math.pi, 0.0)
        # After half a turn the back face shows the texture unmirrored: text
        # on every face reads correctly when that face looks at the viewer.
        row = "".join("".join(r) for r in chars)
        self.assertIn("".join(self.tex[0][0]), row)


class FrameSweepTests(unittest.TestCase):
    def test_cube_stays_inside_the_screen_while_spinning(self):
        tex = prepare_texture(make_terminal(20, 10))
        for cols, rows in ((80, 24), (120, 40), (200, 55)):
            renderer = CubeRenderer(cols, rows)
            bg_cells = {
                (renderer._bg_rows[r][0][c], renderer._bg_rows[r][2][c]) for r in range(rows) for c in range(cols)
            }
            for i in range(24):
                yaw = 2 * math.pi * i / 24
                pitch = renderer.pitch_at(i * 0.9)
                chars, fg, bg = renderer.frame_cells(tex, yaw, pitch)
                # No cube cell may touch the outermost row/column.
                for c in range(cols):
                    self.assertIn((chars[0][c], bg[0][c]), bg_cells, f"top edge hit yaw={yaw:.2f} {cols}x{rows}")
                    self.assertIn((chars[rows - 1][c], bg[rows - 1][c]), bg_cells, f"bottom edge hit yaw={yaw:.2f}")
                for r in range(rows):
                    self.assertIn((chars[r][0], bg[r][0]), bg_cells, f"left edge hit yaw={yaw:.2f}")
                    self.assertIn((chars[r][cols - 1], bg[r][cols - 1]), bg_cells, f"right edge hit yaw={yaw:.2f}")
                # The cube covers a substantial part of the screen at every angle.
                covered = sum(
                    1
                    for r in range(rows)
                    for c in range(cols)
                    if (chars[r][c], bg[r][c]) not in bg_cells
                )
                self.assertGreater(covered, cols * rows * 0.08)

    def test_screen_size_override(self):
        renderer = CubeRenderer(120, 40, screen_size=(80, 24))
        self.assertEqual(renderer.texture_size, (80, 24))
        self.assertLessEqual(renderer.side, renderer.fit_side)

    def test_default_texture_size_is_usable(self):
        renderer = CubeRenderer(120, 40)
        tw, tr = renderer.texture_size
        self.assertGreaterEqual(tw, 16)
        self.assertGreaterEqual(tr, 4)
        self.assertTrue(renderer.side > 10)

    def test_pitch_oscillates_within_bounds(self):
        r = CubeRenderer(80, 24)
        values = [r.pitch_at(t / 10.0) for t in range(0, 2000)]
        self.assertAlmostEqual(min(values), r.pitch_base - r.pitch_amp, places=4)
        self.assertAlmostEqual(max(values), r.pitch_base + r.pitch_amp, places=4)


class AllFacesTests(unittest.TestCase):
    """Each of the six faces must show the editor screen unmirrored."""

    ORIENTATIONS = {
        "front": (0.0, 0.0),
        "back": (math.pi, 0.0),
        "right": (math.pi / 2, 0.0),
        "left": (-math.pi / 2, 0.0),
        "top": (0.0, math.pi / 2),
        "bottom": (0.0, -math.pi / 2),
    }

    def test_every_face_reads_left_to_right_when_facing_viewer(self):
        term = make_terminal(24, 12)
        tex = prepare_texture(term)
        renderer = CubeRenderer(120, 40, screen_size=(24, 12))
        first = "".join(tex[0][0])
        last = "".join(tex[0][11])
        for name, (yaw, pitch) in self.ORIENTATIONS.items():
            chars, _fg, _bg = renderer.frame_cells(tex, yaw, pitch)
            flat = ["".join(row) for row in chars]
            with self.subTest(face=name):
                self.assertTrue(any(first in f for f in flat), f"{name}: first texture row missing")
                self.assertFalse(any(first[::-1] in f for f in flat), f"{name}: first texture row mirrored")
                self.assertTrue(any(last in f for f in flat), f"{name}: last texture row missing")


class EncodeTests(unittest.TestCase):
    def test_encode_frame_round_trips_through_the_terminal(self):
        tex = prepare_texture(make_terminal(20, 10))
        renderer = CubeRenderer(100, 30)
        chars, fg, bg = renderer.frame_cells(tex, 0.7, 0.3)
        data = encode_frame(chars, fg, bg)
        t = Terminal(100, 30)
        t.feed(data)
        for r in range(30):
            for c in range(100):
                self.assertEqual(t.screen.chars[r][c], chars[r][c], f"char {r},{c}")
                self.assertEqual(t.screen.fg[r][c], fg[r][c], f"fg {r},{c}")
                self.assertEqual(t.screen.bg[r][c], bg[r][c], f"bg {r},{c}")

    def test_encode_is_compact_for_repeated_colors(self):
        chars = [[" "] * 40 for _ in range(5)]
        fg = [[0] * 40 for _ in range(5)]
        bg = [[0] * 40 for _ in range(5)]
        data = encode_frame(chars, fg, bg)
        # One SGR sequence per row plus cursor moves; far less than one per cell.
        self.assertLess(data.count(b"\x1b[38;2;"), 40 * 5)

    def test_synchronized_output_markers(self):
        chars = [["x"]]
        fg = [[0xFFFFFF]]
        bg = [[0]]
        data = encode_frame(chars, fg, bg)
        self.assertTrue(data.startswith(b"\x1b[?2026h"))
        self.assertTrue(data.endswith(b"\x1b[?2026l"))


if __name__ == "__main__":
    unittest.main()
