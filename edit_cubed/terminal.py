"""A small VT100/xterm terminal emulator.

It consumes the byte stream that Microsoft Edit writes to its terminal and
maintains a cell grid (characters plus 24-bit foreground/background colours)
that the cube renderer samples as its texture.
"""

from __future__ import annotations

import codecs
import unicodedata

#: Default colours for cells that do not carry an explicit SGR colour.
DEFAULT_FG = 0xD2D6E0
DEFAULT_BG = 0x0B0B12

#: xterm's 16 base colours.
BASE16 = (
    0x000000, 0xCD0000, 0x00CD00, 0xCDCD00, 0x0000EE, 0xCD00CD, 0x00CDCD, 0xE5E5E5,
    0x7F7F7F, 0xFF0000, 0x00FF00, 0xFFFF00, 0x5C5CFF, 0xFF00FF, 0x00FFFF, 0xFFFFFF,
)


def palette256(idx: int) -> int:
    """xterm 256-colour palette entry as 0xRRGGBB."""
    if idx < 16:
        return BASE16[idx]
    if idx < 232:
        idx -= 16
        steps = (0, 95, 135, 175, 215, 255)
        return (steps[idx // 36] << 16) | (steps[(idx // 6) % 6] << 8) | steps[idx % 6]
    level = 8 + (idx - 232) * 10
    return (level << 16) | (level << 8) | level


def _scale(color: int, factor: float) -> int:
    r = min(255, int(((color >> 16) & 0xFF) * factor))
    g = min(255, int(((color >> 8) & 0xFF) * factor))
    b = min(255, int((color & 0xFF) * factor))
    return (r << 16) | (g << 8) | b


def _lighten(color: int, amount: float) -> int:
    r = (color >> 16) & 0xFF
    g = (color >> 8) & 0xFF
    b = color & 0xFF
    r = int(r + (255 - r) * amount)
    g = int(g + (255 - g) * amount)
    b = int(b + (255 - b) * amount)
    return (r << 16) | (g << 8) | b


def char_width(ch: str) -> int:
    """Terminal cell width of a single character (0, 1 or 2)."""
    if not ch:
        return 0
    o = ord(ch)
    if o < 0x20 or 0x7F <= o < 0xA0:
        return 0
    if o < 0x300:
        return 1
    cat = unicodedata.category(ch)
    if cat in ("Mn", "Me", "Cf"):
        return 0
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    return 1


class Pen:
    """Current SGR attributes."""

    __slots__ = ("fg_rgb", "fg_idx", "bg_rgb", "bg_idx", "bold", "dim", "italic", "underline", "reverse")

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.fg_rgb: int | None = None
        self.fg_idx: int | None = None
        self.bg_rgb: int | None = None
        self.bg_idx: int | None = None
        self.bold = False
        self.dim = False
        self.italic = False
        self.underline = False
        self.reverse = False

    def copy_from(self, other: "Pen") -> None:
        for name in Pen.__slots__:
            setattr(self, name, getattr(other, name))

    def colors(self, default_fg: int, default_bg: int) -> tuple[int, int]:
        if self.fg_rgb is not None:
            fg = self.fg_rgb
            if self.bold:
                fg = _lighten(fg, 0.22)
        elif self.fg_idx is not None:
            idx = self.fg_idx
            if self.bold and idx < 8:
                idx += 8
            fg = palette256(idx)
        else:
            fg = _lighten(default_fg, 0.18) if self.bold else default_fg
        if self.bg_rgb is not None:
            bg = self.bg_rgb
        elif self.bg_idx is not None:
            bg = palette256(self.bg_idx)
        else:
            bg = default_bg
        if self.dim:
            fg = _scale(fg, 0.6)
            bg = _scale(bg, 0.6)
        if self.reverse:
            fg, bg = bg, fg
        return fg, bg


class Screen:
    """One screen buffer: cell grid, cursor, scroll region and saved cursor."""

    def __init__(self, cols: int, rows: int, default_fg: int, default_bg: int) -> None:
        self.cols = cols
        self.rows = rows
        self.default_fg = default_fg
        self.default_bg = default_bg
        self.chars: list[list[str]] = []
        self.fg: list[list[int]] = []
        self.bg: list[list[int]] = []
        for _ in range(rows):
            self.chars.append([" "] * cols)
            self.fg.append([default_fg] * cols)
            self.bg.append([default_bg] * cols)
        self.cx = 0
        self.cy = 0
        self.top = 0
        self.bottom = rows - 1
        self.wrap = False
        self.saved: tuple[int, int, Pen] | None = None

    # -- grid helpers ------------------------------------------------------

    def blank_row_chars(self) -> list[str]:
        return [" "] * self.cols

    def blank_row_fg(self) -> list[int]:
        return [self.default_fg] * self.cols

    def blank_row_bg(self) -> list[int]:
        return [self.default_bg] * self.cols

    def clear_cells(self, row: int, start: int, end: int) -> None:
        """Reset cells [start, end) on *row* to blank defaults."""
        if start < 0:
            start = 0
        if end > self.cols:
            end = self.cols
        if start >= end:
            return
        n = end - start
        self.chars[row][start:end] = [" "] * n
        self.fg[row][start:end] = [self.default_fg] * n
        self.bg[row][start:end] = [self.default_bg] * n

    def clear_all(self) -> None:
        for row in range(self.rows):
            self.clear_cells(row, 0, self.cols)

    def scroll_up(self, top: int, bottom: int, count: int) -> None:
        count = max(0, min(count, bottom - top + 1))
        if count == 0:
            return
        for grid, blank in (
            (self.chars, self.blank_row_chars),
            (self.fg, self.blank_row_fg),
            (self.bg, self.blank_row_bg),
        ):
            segment = grid[top : bottom + 1]
            grid[top : bottom + 1] = segment[count:] + [blank() for _ in range(count)]

    def scroll_down(self, top: int, bottom: int, count: int) -> None:
        count = max(0, min(count, bottom - top + 1))
        if count == 0:
            return
        for grid, blank in (
            (self.chars, self.blank_row_chars),
            (self.fg, self.blank_row_fg),
            (self.bg, self.blank_row_bg),
        ):
            segment = grid[top : bottom + 1]
            grid[top : bottom + 1] = [blank() for _ in range(count)] + segment[: len(segment) - count]

    def resize(self, cols: int, rows: int) -> None:
        """Resize the buffer, keeping the top-left content."""
        cols = max(1, cols)
        rows = max(1, rows)
        if cols == self.cols and rows == self.rows:
            return
        for grid, fill in (
            (self.chars, " "),
            (self.fg, self.default_fg),
            (self.bg, self.default_bg),
        ):
            while len(grid) < rows:
                grid.append([fill] * cols)
            del grid[rows:]
            for row in grid:
                if len(row) < cols:
                    row.extend([fill] * (cols - len(row)))
                del row[cols:]
        self.cols = cols
        self.rows = rows
        self.top = 0
        self.bottom = rows - 1
        self.cx = min(self.cx, cols - 1)
        self.cy = min(self.cy, rows - 1)
        self.wrap = False


class Terminal:
    """VT parser feeding a pair of screen buffers (primary and alternate)."""

    def __init__(self, cols: int, rows: int, respond=None, default_fg: int = DEFAULT_FG, default_bg: int = DEFAULT_BG):
        self.default_fg = default_fg
        self.default_bg = default_bg
        self.primary = Screen(cols, rows, default_fg, default_bg)
        self.alternate = Screen(cols, rows, default_fg, default_bg)
        self.screen = self.primary
        self.pen = Pen()
        self.cursor_visible = True
        self.modes: set[int] = set()
        #: Callback for replies to queries the application makes (DSR, DA, ...).
        self.respond = respond
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._state = "ground"
        self._csi = ""
        self._osc = ""
        self._string = ""
        self._pending_wrap = False

    # -- public API --------------------------------------------------------

    @property
    def cols(self) -> int:
        return self.screen.cols

    @property
    def rows(self) -> int:
        return self.screen.rows

    def feed(self, data: bytes | str) -> None:
        text = self._decoder.decode(data) if isinstance(data, (bytes, bytearray)) else data
        i = 0
        n = len(text)
        while i < n:
            state = self._state
            ch = text[i]
            if state == "ground":
                if ch == "\x1b":
                    self._state = "esc"
                elif ch < " " or ch == "\x7f":
                    self._control(ch)
                else:
                    # Fast path: consume a run of plain printable characters.
                    j = i + 1
                    while j < n:
                        c = text[j]
                        if c < " " or c >= "\x7f":
                            break
                        j += 1
                    self._write_run(text[i:j])
                    i = j
                    continue
            elif state == "esc":
                self._esc(ch)
            elif state == "esc_skip":
                self._state = "ground"
            elif state == "csi":
                o = ord(ch)
                if 0x40 <= o <= 0x7E:
                    buf = self._csi
                    self._csi = ""
                    self._state = "ground"
                    self._dispatch_csi(buf, ch)
                elif 0x20 <= o <= 0x3F:
                    self._csi += ch
                elif ch == "\x1b":
                    self._csi = ""
                    self._state = "esc"
                elif ch < " ":
                    self._control(ch)
                else:
                    self._csi = ""
                    self._state = "ground"
            elif state == "osc":
                if ch == "\x07":
                    buf = self._osc
                    self._osc = ""
                    self._state = "ground"
                    self._dispatch_osc(buf)
                elif ch == "\x1b":
                    buf = self._osc
                    self._osc = ""
                    self._state = "esc"
                    self._dispatch_osc(buf)
                else:
                    self._osc += ch
            elif state == "string":
                if ch == "\x1b":
                    self._state = "esc"
                elif ch == "\x07":
                    self._state = "ground"
            i += 1

    def resize(self, cols: int, rows: int) -> None:
        self.primary.resize(cols, rows)
        self.alternate.resize(cols, rows)
        self._pending_wrap = False

    # -- screen access for renderers and tests -----------------------------

    def text_lines(self) -> list[str]:
        s = self.screen
        return ["".join(row).rstrip() for row in s.chars]

    # -- low level output --------------------------------------------------

    def _write_run(self, run: str) -> None:
        for ch in run:
            self._write_char(ch)

    def _write_char(self, ch: str) -> None:
        s = self.screen
        width = char_width(ch)
        if width == 0:
            # Combining mark: attach to the previous cell if there is one.
            px = s.cx - 1 if not self._pending_wrap else s.cx
            if 0 <= px < s.cols and s.chars[s.cy][px] != " ":
                s.chars[s.cy][px] += ch
            return
        if self._pending_wrap:
            self._pending_wrap = False
            s.wrap = False
            s.cx = 0
            self._index()
        if width == 2 and s.cx == s.cols - 1:
            # A wide character does not fit in the last column: wrap first.
            s.cx = 0
            self._index()
        fg, bg = self.pen.colors(self.default_fg, self.default_bg)
        s.chars[s.cy][s.cx] = ch
        s.fg[s.cy][s.cx] = fg
        s.bg[s.cy][s.cx] = bg
        if width == 2 and s.cx + 1 < s.cols:
            s.chars[s.cy][s.cx + 1] = ""
            s.fg[s.cy][s.cx + 1] = fg
            s.bg[s.cy][s.cx + 1] = bg
        new_cx = s.cx + width
        if new_cx >= s.cols:
            s.cx = s.cols - 1
            self._pending_wrap = True
            s.wrap = True
        else:
            s.cx = new_cx

    def _control(self, ch: str) -> None:
        s = self.screen
        if ch == "\r":
            s.cx = 0
            self._pending_wrap = False
            s.wrap = False
        elif ch == "\n" or ch == "\x0b" or ch == "\x0c":
            self._pending_wrap = False
            s.wrap = False
            self._index()
        elif ch == "\b":
            self._pending_wrap = False
            s.wrap = False
            if s.cx > 0:
                s.cx -= 1
        elif ch == "\t":
            self._pending_wrap = False
            s.wrap = False
            next_tab = (s.cx // 8 + 1) * 8
            s.cx = min(next_tab, s.cols - 1)
        # BEL, SO, SI, NUL ... are ignored.

    def _index(self) -> None:
        s = self.screen
        if s.cy == s.bottom:
            s.scroll_up(s.top, s.bottom, 1)
        elif s.cy < s.rows - 1:
            s.cy += 1

    def _reverse_index(self) -> None:
        s = self.screen
        if s.cy == s.top:
            s.scroll_down(s.top, s.bottom, 1)
        elif s.cy > 0:
            s.cy -= 1

    def _move(self, cx: int, cy: int) -> None:
        s = self.screen
        s.cx = max(0, min(s.cols - 1, cx))
        s.cy = max(0, min(s.rows - 1, cy))
        self._pending_wrap = False
        s.wrap = False

    # -- escape sequence handling ------------------------------------------

    def _esc(self, ch: str) -> None:
        s = self.screen
        self._state = "ground"
        if ch == "[":
            self._state = "csi"
            self._csi = ""
        elif ch == "]":
            self._state = "osc"
            self._osc = ""
        elif ch in "PX^_":
            self._state = "string"
        elif ch in "()*+-./#%":
            self._state = "esc_skip"
        elif ch == "7":
            self._save_cursor()
        elif ch == "8":
            self._restore_cursor()
        elif ch == "D":
            self._pending_wrap = False
            self._index()
        elif ch == "E":
            self._pending_wrap = False
            s.cx = 0
            self._index()
        elif ch == "M":
            self._pending_wrap = False
            self._reverse_index()
        elif ch == "c":
            self._full_reset()
        elif ch == "\x1b":
            self._state = "esc"
        # '=', '>', '\\' and anything else: ignored.

    def _save_cursor(self) -> None:
        s = self.screen
        pen = Pen()
        pen.copy_from(self.pen)
        s.saved = (s.cx, s.cy, pen)

    def _restore_cursor(self) -> None:
        s = self.screen
        if s.saved is not None:
            cx, cy, pen = s.saved
            self._move(cx, cy)
            self.pen.copy_from(pen)

    def _full_reset(self) -> None:
        self.pen.reset()
        self.primary = Screen(self.primary.cols, self.primary.rows, self.default_fg, self.default_bg)
        self.alternate = Screen(self.primary.cols, self.primary.rows, self.default_fg, self.default_bg)
        self.screen = self.primary
        self.cursor_visible = True
        self.modes.clear()

    def _dispatch_osc(self, buf: str) -> None:
        if "?" not in buf or self.respond is None:
            return
        head = buf.split(";", 1)[0]
        if head == "10":
            self.respond(f"\x1b]10;{_osc_rgb(self.default_fg)}\x1b\\")
        elif head == "11":
            self.respond(f"\x1b]11;{_osc_rgb(self.default_bg)}\x1b\\")

    def _dispatch_csi(self, raw: str, final: str) -> None:
        private = ""
        if raw and raw[0] in "?><=":
            private = raw[0]
            raw = raw[1:]
        # Keep only parameter bytes; drop intermediate bytes.
        params_text = "".join(c for c in raw if c.isdigit() or c in ";:")
        params: list[list[int]] = []
        if params_text:
            for chunk in params_text.split(";"):
                sub = []
                for piece in chunk.split(":"):
                    sub.append(int(piece) if piece else 0)
                params.append(sub)
        first = lambda i, default=0: params[i][0] if i < len(params) else default  # noqa: E731

        s = self.screen
        if final == "m" and not private:
            self._sgr(params)
        elif final in ("H", "f") and not private:
            self._move(first(1) - 1, first(0) - 1)
        elif final == "A":
            cy = s.cy
            cy = max(s.top if cy >= s.top else 0, cy - first(0, 1))
            self._move(s.cx, cy)
        elif final == "B":
            cy = s.cy
            cy = min(s.bottom if cy <= s.bottom else s.rows - 1, cy + first(0, 1))
            self._move(s.cx, cy)
        elif final == "C":
            self._move(s.cx + first(0, 1), s.cy)
        elif final == "D":
            self._move(s.cx - first(0, 1), s.cy)
        elif final == "E":
            self._move(0, min(s.bottom, s.cy + first(0, 1)))
        elif final == "F":
            self._move(0, max(s.top, s.cy - first(0, 1)))
        elif final in ("G", "`"):
            self._move(first(0, 1) - 1, s.cy)
        elif final == "d":
            self._move(s.cx, first(0, 1) - 1)
        elif final == "J":
            self._erase_display(first(0))
        elif final == "K":
            self._erase_line(first(0))
        elif final == "L":
            self._insert_lines(first(0, 1))
        elif final == "M":
            self._delete_lines(first(0, 1))
        elif final == "@":
            self._insert_chars(first(0, 1))
        elif final == "P":
            self._delete_chars(first(0, 1))
        elif final == "X":
            self._erase_chars(first(0, 1))
        elif final == "S":
            s.scroll_up(s.top, s.bottom, first(0, 1))
        elif final == "T":
            s.scroll_down(s.top, s.bottom, first(0, 1))
        elif final == "r" and not private:
            top = first(0, 1) - 1
            bottom = first(1, s.rows) - 1
            if 0 <= top < bottom < s.rows:
                s.top, s.bottom = top, bottom
                self._move(0, 0)
        elif final == "s" and not private:
            self._save_cursor()
        elif final == "u" and not private:
            self._restore_cursor()
        elif final in ("h", "l"):
            self._set_modes(params, final == "h", private)
        elif final == "n" and not private:
            kind = first(0)
            if self.respond is not None:
                if kind == 6:
                    self.respond(f"\x1b[{s.cy + 1};{s.cx + 1}R")
                elif kind == 5:
                    self.respond("\x1b[0n")
        elif final == "c" and not private:
            if self.respond is not None:
                self.respond("\x1b[?62;22c")
        elif final == "t" and not private:
            # Window size queries: report the grid as pixel size 8x16 cells.
            if self.respond is not None:
                kind = first(0)
                if kind == 18:
                    self.respond(f"\x1b[8;{s.rows};{s.cols}t")
                elif kind == 14:
                    self.respond(f"\x1b[4;{s.rows * 16};{s.cols * 8}t")
        # Everything else is deliberately ignored.

    def _set_modes(self, params: list[list[int]], enable: bool, private: str) -> None:
        for sub in params:
            mode = sub[0]
            if private == "?":
                if mode == 25:
                    self.cursor_visible = enable
                elif mode in (47, 1047, 1049):
                    self._alt_screen(enable, save_cursor=(mode == 1049))
                elif mode == 1048:
                    if enable:
                        self._save_cursor()
                    else:
                        self._restore_cursor()
                elif enable:
                    self.modes.add(mode)
                else:
                    self.modes.discard(mode)
            # Non-private modes (IRM, LNM, ...) are ignored.

    def _alt_screen(self, enable: bool, save_cursor: bool) -> None:
        if enable:
            if self.screen is self.alternate:
                return
            if save_cursor:
                self._save_cursor()
            self.alternate.clear_all()
            self.alternate.cx = 0
            self.alternate.cy = 0
            self.alternate.top = 0
            self.alternate.bottom = self.alternate.rows - 1
            self.screen = self.alternate
            self._pending_wrap = False
        else:
            if self.screen is self.primary:
                return
            self.screen = self.primary
            self._pending_wrap = False
            if save_cursor:
                self._restore_cursor()

    def _erase_display(self, kind: int) -> None:
        s = self.screen
        if kind == 0:
            s.clear_cells(s.cy, s.cx, s.cols)
            for row in range(s.cy + 1, s.rows):
                s.clear_cells(row, 0, s.cols)
        elif kind == 1:
            for row in range(0, s.cy):
                s.clear_cells(row, 0, s.cols)
            s.clear_cells(s.cy, 0, s.cx + 1)
        else:
            s.clear_all()

    def _erase_line(self, kind: int) -> None:
        s = self.screen
        if kind == 0:
            s.clear_cells(s.cy, s.cx, s.cols)
        elif kind == 1:
            s.clear_cells(s.cy, 0, s.cx + 1)
        else:
            s.clear_cells(s.cy, 0, s.cols)

    def _insert_lines(self, count: int) -> None:
        s = self.screen
        if not (s.top <= s.cy <= s.bottom):
            return
        count = min(count, s.bottom - s.cy + 1)
        for grid, blank in (
            (s.chars, s.blank_row_chars),
            (s.fg, s.blank_row_fg),
            (s.bg, s.blank_row_bg),
        ):
            segment = grid[s.cy : s.bottom + 1]
            grid[s.cy : s.bottom + 1] = [blank() for _ in range(count)] + segment[: len(segment) - count]

    def _delete_lines(self, count: int) -> None:
        s = self.screen
        if not (s.top <= s.cy <= s.bottom):
            return
        count = min(count, s.bottom - s.cy + 1)
        for grid, blank in (
            (s.chars, s.blank_row_chars),
            (s.fg, s.blank_row_fg),
            (s.bg, s.blank_row_bg),
        ):
            segment = grid[s.cy : s.bottom + 1]
            grid[s.cy : s.bottom + 1] = segment[count:] + [blank() for _ in range(count)]

    def _insert_chars(self, count: int) -> None:
        s = self.screen
        count = min(count, s.cols - s.cx)
        for grid, fill in ((s.chars, " "), (s.fg, self.default_fg), (s.bg, self.default_bg)):
            row = grid[s.cy]
            row[s.cx : s.cx] = [fill] * count
            del row[s.cols :]
        self._pending_wrap = False

    def _delete_chars(self, count: int) -> None:
        s = self.screen
        count = min(count, s.cols - s.cx)
        for grid, fill in ((s.chars, " "), (s.fg, self.default_fg), (s.bg, self.default_bg)):
            row = grid[s.cy]
            del row[s.cx : s.cx + count]
            row.extend([fill] * count)
        self._pending_wrap = False

    def _erase_chars(self, count: int) -> None:
        s = self.screen
        s.clear_cells(s.cy, s.cx, min(s.cols, s.cx + count))

    # -- SGR ---------------------------------------------------------------

    def _sgr(self, params: list[list[int]]) -> None:
        pen = self.pen
        if not params:
            pen.reset()
            return
        i = 0
        n = len(params)
        while i < n:
            sub = params[i]
            code = sub[0] if sub else 0
            if code == 0:
                pen.reset()
            elif code == 1:
                pen.bold = True
            elif code == 2:
                pen.dim = True
            elif code == 3:
                pen.italic = True
            elif code == 4:
                pen.underline = True
            elif code in (21, 22):
                pen.bold = False
                pen.dim = False
            elif code == 23:
                pen.italic = False
            elif code == 24:
                pen.underline = False
            elif code == 7:
                pen.reverse = True
            elif code == 27:
                pen.reverse = False
            elif 30 <= code <= 37:
                pen.fg_idx = code - 30
                pen.fg_rgb = None
            elif code == 39:
                pen.fg_idx = None
                pen.fg_rgb = None
            elif 40 <= code <= 47:
                pen.bg_idx = code - 40
                pen.bg_rgb = None
            elif code == 49:
                pen.bg_idx = None
                pen.bg_rgb = None
            elif 90 <= code <= 97:
                pen.fg_idx = code - 90 + 8
                pen.fg_rgb = None
            elif 100 <= code <= 107:
                pen.bg_idx = code - 100 + 8
                pen.bg_rgb = None
            elif code in (38, 48):
                target = "fg" if code == 38 else "bg"
                if len(sub) > 1:
                    # Colon form: 38:5:n or 38:2:cs:r:g:b (colour space optional).
                    mode = sub[1]
                    if mode == 5 and len(sub) >= 3:
                        setattr(pen, f"{target}_idx", sub[2] & 0xFF)
                        setattr(pen, f"{target}_rgb", None)
                    elif mode == 2 and len(sub) >= 3:
                        parts = sub[2:]
                        if len(parts) >= 4:
                            parts = parts[1:]  # skip colour space id
                        if len(parts) >= 3:
                            setattr(pen, f"{target}_rgb", _rgb(parts[0], parts[1], parts[2]))
                            setattr(pen, f"{target}_idx", None)
                else:
                    mode = params[i + 1][0] if i + 1 < n else 0
                    if mode == 5:
                        idx = params[i + 2][0] if i + 2 < n else 0
                        setattr(pen, f"{target}_idx", idx & 0xFF)
                        setattr(pen, f"{target}_rgb", None)
                        i += 2
                    elif mode == 2:
                        r = params[i + 2][0] if i + 2 < n else 0
                        g = params[i + 3][0] if i + 3 < n else 0
                        b = params[i + 4][0] if i + 4 < n else 0
                        setattr(pen, f"{target}_rgb", _rgb(r, g, b))
                        setattr(pen, f"{target}_idx", None)
                        i += 4
            i += 1


def _rgb(r: int, g: int, b: int) -> int:
    return (max(0, min(255, r)) << 16) | (max(0, min(255, g)) << 8) | max(0, min(255, b))


def _osc_rgb(color: int) -> str:
    """0xRRGGBB as the X11 'rgb:rrrr/gggg/bbbb' form used by OSC colour replies."""
    r = (color >> 16) & 0xFF
    g = (color >> 8) & 0xFF
    b = color & 0xFF
    return f"rgb:{r:02x}{r:02x}/{g:02x}{g:02x}/{b:02x}{b:02x}"
