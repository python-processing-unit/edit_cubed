"""Software renderer: maps Microsoft Edit's screen onto a spinning 3D cube.

The renderer ray-casts a cube for every character cell of the host terminal,
samples the editor's cell grid as a texture on each face, shades it with a
simple directional light and emits truecolor ANSI escape sequences.
"""

from __future__ import annotations

import math
from typing import Sequence

from .terminal import Terminal, char_width

#: Cell height in units of cell width (most monospace terminals are about 1:2).
CELL_ASPECT = 2.0

#: Camera distance from the cube centre, in cube side lengths.
CAMERA_DISTANCE = 3.0

#: Direction *towards* the light in world space (x right, y down, z into screen).
_LIGHT = (-0.42, -0.62, -0.66)
_LIGHT_LEN = math.sqrt(sum(v * v for v in _LIGHT))
_LIGHT = tuple(v / _LIGHT_LEN for v in _LIGHT)

#: Ambient plus diffuse light amounts.
AMBIENT = 0.34
DIFFUSE = 0.78

#: Background colours and star colour.
BG_TOP = (5, 6, 12)
BG_BOTTOM = (2, 3, 7)
STAR_COLOR = (92, 104, 128)

#: Default spin: radians per second around the vertical axis.
DEFAULT_SPIN_SPEED = 0.7


def _mul(a: Sequence[Sequence[float]], b: Sequence[Sequence[float]]) -> tuple[tuple[float, ...], ...]:
    return tuple(
        tuple(sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)) for i in range(3)
    )


def rotation_matrix(yaw: float, pitch: float) -> tuple[tuple[float, ...], ...]:
    """World-from-local rotation: yaw about Y, then pitch about X."""
    cy, sy = math.cos(yaw), math.sin(yaw)
    cp, sp = math.cos(pitch), math.sin(pitch)
    ry = ((cy, 0.0, sy), (0.0, 1.0, 0.0), (-sy, 0.0, cy))
    rx = ((1.0, 0.0, 0.0), (0.0, cp, -sp), (0.0, sp, cp))
    return _mul(rx, ry)


def transpose(m: Sequence[Sequence[float]]) -> tuple[tuple[float, ...], ...]:
    return tuple(tuple(m[j][i] for j in range(3)) for i in range(3))


def _shade(rgb: int, brightness: float) -> int:
    r = int(((rgb >> 16) & 0xFF) * brightness)
    g = int(((rgb >> 8) & 0xFF) * brightness)
    b = int((rgb & 0xFF) * brightness)
    if r > 255:
        r = 255
    if g > 255:
        g = 255
    if b > 255:
        b = 255
    return (r << 16) | (g << 8) | b


def sanitize_cell_char(text: str) -> str:
    """Reduce a screen-buffer cell to a single host-terminal cell character."""
    if not text:
        return " "
    ch = text[0]
    if ch == "" or ch == "\x00":
        return " "
    w = char_width(ch)
    if w == 1:
        return ch
    if w == 2:
        return "?"
    return " "


def prepare_texture(term: Terminal) -> tuple[list[list[str]], list[list[int]], list[list[int]]]:
    """Snapshot the terminal's active screen as (chars, fg, bg) grids."""
    screen = term.screen
    chars = [[sanitize_cell_char(ch) for ch in row] for row in screen.chars]
    fg = [list(row) for row in screen.fg]
    bg = [list(row) for row in screen.bg]
    return chars, fg, bg


class CubeRenderer:
    """Renders the editor screen as a textured, lit, spinning cube."""

    #: Projected size of a face-on face relative to the cube side (perspective).
    FACE_MAGNIFICATION = CAMERA_DISTANCE / (CAMERA_DISTANCE - 0.5)

    def __init__(
        self,
        cols: int,
        rows: int,
        cell_aspect: float = CELL_ASPECT,
        pitch_base: float = 0.26,
        pitch_amp: float = 0.12,
        pitch_speed: float = 0.33,
        screen_size: tuple[int, int] | None = None,
    ) -> None:
        self.cols = cols
        self.rows = rows
        self.cell_aspect = cell_aspect
        self.pitch_base = pitch_base
        self.pitch_amp = pitch_amp
        self.pitch_speed = pitch_speed
        self.camera_distance = CAMERA_DISTANCE
        self.fit_side = self._fit_side()
        # The front face is foreshortened vertically by cos(pitch); sizing the
        # texture for the mean pitch keeps the default view close to 1:1.
        self.pitch_cos = max(0.2, math.cos(pitch_base))
        if screen_size is not None:
            tw, tr = max(4, int(screen_size[0])), max(2, int(screen_size[1]))
            self.texture_size = (tw, tr)
            # Match the cube side to the requested editor screen, but never
            # let it grow past what fits on screen at every orientation.
            needed = max(tw, tr * cell_aspect / self.pitch_cos)
            self.side = min(self.fit_side, needed / self.FACE_MAGNIFICATION)
        else:
            self.side = self.fit_side
            projected = self.side * self.FACE_MAGNIFICATION
            self.texture_size = (
                max(16, int(round(projected))),
                max(4, int(round(projected * self.pitch_cos / cell_aspect))),
            )
        self._bg_rows = [self._background_row(r) for r in range(rows)]
        #: Optional debug grid that records which face (-1 or 0..5) was hit per cell.
        self.trace_faces: list[list[int]] | None = None

    # -- geometry ----------------------------------------------------------

    def pitch_at(self, t: float) -> float:
        return self.pitch_base + self.pitch_amp * math.sin(self.pitch_speed * t)

    def _fit_side(self) -> float:
        """Largest cube side (in cell widths) that stays on screen while spinning."""
        half = 0.5
        d = self.camera_distance
        max_x = 0.0
        max_y = 0.0
        corners = [
            (sx * half, sy * half, sz * half)
            for sx in (-1, 1)
            for sy in (-1, 1)
            for sz in (-1, 1)
        ]
        for i in range(24):
            yaw = 2.0 * math.pi * i / 24.0
            for j in range(5):
                pitch = self.pitch_base - self.pitch_amp + 2.0 * self.pitch_amp * j / 4.0
                m = rotation_matrix(yaw, pitch)
                for x, y, z in corners:
                    wx = m[0][0] * x + m[0][1] * y + m[0][2] * z
                    wy = m[1][0] * x + m[1][1] * y + m[1][2] * z
                    wz = m[2][0] * x + m[2][1] * y + m[2][2] * z
                    scale = d / (wz + d)
                    px = abs(wx * scale)
                    py = abs(wy * scale)
                    if px > max_x:
                        max_x = px
                    if py > max_y:
                        max_y = py
        avail_x = (self.cols / 2.0) * 0.96
        avail_y = (self.rows * self.cell_aspect / 2.0) * 0.96
        return min(avail_x / max_x, avail_y / max_y)

    # -- background --------------------------------------------------------

    def _background_row(self, r: int) -> tuple[list[str], list[int], list[int]]:
        rows = self.rows
        t = r / max(1, rows - 1)
        br = int(BG_TOP[0] + (BG_BOTTOM[0] - BG_TOP[0]) * t)
        bg = int(BG_TOP[1] + (BG_BOTTOM[1] - BG_TOP[1]) * t)
        bb = int(BG_TOP[2] + (BG_BOTTOM[2] - BG_TOP[2]) * t)
        bg_color = (br << 16) | (bg << 8) | bb
        star_fg = (STAR_COLOR[0] << 16) | (STAR_COLOR[1] << 8) | STAR_COLOR[2]
        chars = [" "] * self.cols
        fg = [star_fg] * self.cols
        bgs = [bg_color] * self.cols
        for c in range(self.cols):
            # Deterministic, sparse star field.
            h = (c * 73856093) ^ (r * 19349663) ^ ((c + r) * 83492791)
            h &= 0xFFFFFF
            if h % 97 == 0:
                chars[c] = "*" if (h >> 8) % 5 == 0 else "."
            elif h % 31 == 0:
                chars[c] = "."
        return chars, fg, bgs

    # -- rendering ---------------------------------------------------------

    def frame_cells(self, texture, yaw: float, pitch: float):
        """Return (chars, fg, bg) 2D grids for one frame of the spinning cube."""
        tex_chars, tex_fg, tex_bg = texture
        tex_h = len(tex_chars)
        tex_w = len(tex_chars[0]) if tex_h else 0

        cols = self.cols
        rows = self.rows
        aspect = self.cell_aspect
        half = self.side / 2.0
        d = self.camera_distance * self.side

        rot = rotation_matrix(yaw, pitch)
        # Local-from-world transform (transpose of the rotation).
        m00, m01, m02 = rot[0][0], rot[1][0], rot[2][0]
        m10, m11, m12 = rot[0][1], rot[1][1], rot[2][1]
        m20, m21, m22 = rot[0][2], rot[1][2], rot[2][2]

        # Camera origin in local coordinates: M @ (0, 0, -d).
        ox = -d * m02
        oy = -d * m12
        oz = -d * m22

        # World-space normal of each local axis is the matching column of rot.
        normals = (
            (rot[0][0], rot[1][0], rot[2][0]),
            (rot[0][1], rot[1][1], rot[2][1]),
            (rot[0][2], rot[1][2], rot[2][2]),
        )
        lx, ly, lz = _LIGHT
        # Brightness per (axis, sign): sign +1 means the positive face of that axis.
        face_bright = []
        for axis in range(3):
            nx, ny, nz = normals[axis]
            for sign in (-1, 1):
                dot = (nx * sign) * lx + (ny * sign) * ly + (nz * sign) * lz
                if dot < 0.0:
                    dot = 0.0
                face_bright.append(AMBIENT + DIFFUSE * dot)
        # index: axis * 2 + (0 if sign < 0 else 1)

        out_chars: list[list[str]] = []
        out_fg: list[list[int]] = []
        out_bg: list[list[int]] = []
        trace = self.trace_faces
        inv_2h = 0.5 / half
        neg_h = -half

        for r in range(rows):
            bg_chars, bg_fg, bg_colors = self._bg_rows[r]
            row_chars = bg_chars[:]
            row_fg = bg_fg[:]
            row_bg = bg_colors[:]
            row_faces = [-1] * cols if trace is not None else None
            y = (r + 0.5 - rows / 2.0) * aspect
            # Direction contribution of y to the local ray.
            dyx = m01 * y
            dyy = m11 * y
            dyy2 = m21 * y
            for c in range(cols):
                x = c + 0.5 - cols / 2.0
                dx = m00 * x + dyx + m02 * d
                dy = m10 * x + dyy + m12 * d
                dz = m20 * x + dyy2 + m22 * d

                # Slab test against [-half, half]^3.
                tmin = -1e30
                tmax = 1e30
                face = -1
                if dx > -1e-12 and dx < 1e-12:
                    if ox < neg_h or ox > half:
                        continue
                else:
                    inv = 1.0 / dx
                    t1 = (neg_h - ox) * inv
                    t2 = (half - ox) * inv
                    if t1 > t2:
                        t1, t2 = t2, t1
                    if t1 > tmin:
                        tmin = t1
                        face = 0
                    if t2 < tmax:
                        tmax = t2
                if dy > -1e-12 and dy < 1e-12:
                    if oy < neg_h or oy > half:
                        continue
                else:
                    inv = 1.0 / dy
                    t1 = (neg_h - oy) * inv
                    t2 = (half - oy) * inv
                    if t1 > t2:
                        t1, t2 = t2, t1
                    if t1 > tmin:
                        tmin = t1
                        face = 1
                    if t2 < tmax:
                        tmax = t2
                if dz > -1e-12 and dz < 1e-12:
                    if oz < neg_h or oz > half:
                        continue
                else:
                    inv = 1.0 / dz
                    t1 = (neg_h - oz) * inv
                    t2 = (half - oz) * inv
                    if t1 > t2:
                        t1, t2 = t2, t1
                    if t1 > tmin:
                        tmin = t1
                        face = 2
                    if t2 < tmax:
                        tmax = t2
                if tmin > tmax or tmax <= 0.0 or tmin <= 0.0 or face < 0:
                    continue

                px = ox + tmin * dx
                py = oy + tmin * dy
                pz = oz + tmin * dz

                if face == 2:
                    if dz > 0.0:  # entered the front face (z = -half)
                        u = px + half
                        v = py + half
                        b_index = 4
                    else:  # entered the back face (z = +half)
                        u = half - px
                        v = py + half
                        b_index = 5
                elif face == 0:
                    if dx < 0.0:  # entered the right face (x = +half)
                        u = pz + half
                        v = py + half
                        b_index = 1
                    else:  # entered the left face (x = -half)
                        u = half - pz
                        v = py + half
                        b_index = 0
                else:
                    if dy > 0.0:  # entered the top face (y = -half)
                        u = px + half
                        v = half - pz
                        b_index = 2
                    else:  # entered the bottom face (y = +half)
                        u = px + half
                        v = pz + half
                        b_index = 3

                tc = int(u * inv_2h * tex_w)
                tr = int(v * inv_2h * tex_h)
                if tc < 0:
                    tc = 0
                elif tc >= tex_w:
                    tc = tex_w - 1
                if tr < 0:
                    tr = 0
                elif tr >= tex_h:
                    tr = tex_h - 1

                brightness = face_bright[b_index]
                row_chars[c] = tex_chars[tr][tc]
                row_fg[c] = _shade(tex_fg[tr][tc], brightness)
                row_bg[c] = _shade(tex_bg[tr][tc], brightness)
                if row_faces is not None:
                    row_faces[c] = b_index

            out_chars.append(row_chars)
            out_fg.append(row_fg)
            out_bg.append(row_bg)
            if row_faces is not None and trace is not None:
                trace.append(row_faces)
        return out_chars, out_fg, out_bg

    # -- ANSI encoding -----------------------------------------------------

    def render_ansi(self, texture, yaw: float, pitch: float) -> bytes:
        """Render one frame as ANSI escape sequences ready to write to a terminal."""
        chars, fg, bg = self.frame_cells(texture, yaw, pitch)
        return encode_frame(chars, fg, bg)


def encode_frame(chars: list[list[str]], fg: list[list[int]], bg: list[list[int]]) -> bytes:
    """Encode a cell grid as truecolor ANSI: one cursor jump per row, colours memoised."""
    out: list[str] = ["\x1b[?2026h"]
    cache: dict[tuple[int, int], str] = {}
    rows = len(chars)
    for r in range(rows):
        out.append(f"\x1b[{r + 1};1H")
        row_chars = chars[r]
        row_fg = fg[r]
        row_bg = bg[r]
        last = None
        for c in range(len(row_chars)):
            key = (row_fg[c], row_bg[c])
            if key != last:
                seq = cache.get(key)
                if seq is None:
                    f = key[0]
                    b = key[1]
                    seq = f"\x1b[38;2;{(f >> 16) & 0xFF};{(f >> 8) & 0xFF};{f & 0xFF};48;2;{(b >> 16) & 0xFF};{(b >> 8) & 0xFF};{b & 0xFF}m"
                    cache[key] = seq
                out.append(seq)
                last = key
            out.append(row_chars[c])
    out.append("\x1b[?2026l")
    return "".join(out).encode("utf-8", "replace")
