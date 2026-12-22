"""Control the host terminal: raw input, alternate screen, truecolor output."""

from __future__ import annotations

import os
import queue
import sys
import threading

#: Emergency quit sequence (F12) handled by the application, not forwarded.
QUIT_SEQUENCE = b"\x1b[24~"

_WIN_KEY_SEQUENCES = {
    "H": b"\x1b[A",  # up
    "P": b"\x1b[B",  # down
    "M": b"\x1b[C",  # right
    "K": b"\x1b[D",  # left
    "G": b"\x1b[H",  # home
    "O": b"\x1b[F",  # end
    "R": b"\x1b[2~",  # insert
    "S": b"\x1b[3~",  # delete
    "I": b"\x1b[5~",  # page up
    "Q": b"\x1b[6~",  # page down
    ";": b"\x1bOP",  # F1
    "<": b"\x1bOQ",  # F2
    "=": b"\x1bOR",  # F3
    ">": b"\x1bOS",  # F4
    "?": b"\x1b[15~",  # F5
    "@": b"\x1b[17~",  # F6
    "A": b"\x1b[18~",  # F7
    "B": b"\x1b[19~",  # F8
    "C": b"\x1b[20~",  # F9
    "D": b"\x1b[21~",  # F10
    "\x85": b"\x1b[23~",  # F11
    "\x86": b"\x1b[24~",  # F12
    "\x0f": b"\x1b[Z",  # shift+tab
}


def windows_key_bytes(ch: str) -> bytes:
    """Translate one ``msvcrt.getwch()`` character into terminal input bytes.

    Windows consoles report the Backspace key as ``^H`` (0x08) and
    Ctrl+Backspace as DEL (0x7f). VT terminals, and Microsoft Edit's input
    parser, use the opposite: 0x7f is Backspace (delete one grapheme) and
    ``^H`` is Ctrl+H (delete the previous word). Forwarding the console values
    unchanged made Backspace delete whole words, so swap the two here.
    """
    if ch == "\x08":
        return b"\x7f"
    if ch == "\x7f":
        return b"\x08"
    return ch.encode("utf-8", "replace")


class HostTerminal:
    """Puts the host terminal into full-screen raw mode and feeds input via a queue."""

    def __init__(self) -> None:
        self.input_queue: queue.Queue[bytes | None] = queue.Queue()
        self._is_windows = os.name == "nt"
        self._started = False
        self._saved_attr = None
        self._saved_out_mode = None
        self._win_out = None
        self._win_write_console = None
        self._reader: threading.Thread | None = None

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        if self._started:
            return
        if self._is_windows:
            self._start_windows()
        else:
            self._start_posix()
        self._started = True
        self._reader = threading.Thread(target=self._read_input, name="host-input", daemon=True)
        self._reader.start()
        self.write(b"\x1b[?1049h\x1b[?25l\x1b[2J\x1b[H\x1b[0m")

    def stop(self) -> None:
        if not self._started:
            return
        self._started = False
        try:
            self.write(b"\x1b[0m\x1b[?25h\x1b[?1049l")
        except Exception:
            pass
        if self._is_windows:
            self._stop_windows()
        else:
            self._stop_posix()

    # -- Windows -----------------------------------------------------------

    def _start_windows(self) -> None:
        import ctypes
        import ctypes.wintypes as wt

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        h_in = k.GetStdHandle(-10)  # STD_INPUT_HANDLE
        h_out = k.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        self._win_out = h_out
        self._win_write_console = k.WriteConsoleW
        self._win_write_console.argtypes = [wt.HANDLE, wt.LPCWSTR, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
        self._win_write_console.restype = wt.BOOL
        mode = wt.DWORD()
        if k.GetConsoleMode(h_out, ctypes.byref(mode)):
            self._saved_out_mode = mode.value
            # ENABLE_VIRTUAL_TERMINAL_PROCESSING | ENABLE_PROCESSED_OUTPUT
            k.SetConsoleMode(h_out, mode.value | 0x0004 | 0x0001)
        k.SetConsoleOutputCP(65001)

    def _stop_windows(self) -> None:
        if self._saved_out_mode is not None:
            try:
                import ctypes
                import ctypes.wintypes as wt

                k = ctypes.WinDLL("kernel32", use_last_error=True)
                k.SetConsoleMode(wt.HANDLE(self._win_out), wt.DWORD(self._saved_out_mode))
            except Exception:
                pass
            self._saved_out_mode = None

    def _windows_write(self, data: bytes) -> bool:
        if not self._win_write_console or not self._win_out:
            return False
        text = data.decode("utf-8", "replace")
        if not text:
            return True
        import ctypes
        import ctypes.wintypes as wt

        written = wt.DWORD(0)
        pos = 0
        n = len(text)
        while pos < n:
            chunk = text[pos : pos + 8192]
            buf = ctypes.create_unicode_buffer(chunk)
            ok = self._win_write_console(
                wt.HANDLE(self._win_out), buf, len(chunk), ctypes.byref(written), None
            )
            if not ok or written.value == 0:
                return False
            pos += written.value
        return True

    def _read_input_windows(self) -> None:
        import msvcrt

        while self._started:
            try:
                ch = msvcrt.getwch()
            except Exception:
                break
            if ch in ("\x00", "\xe0"):
                try:
                    second = msvcrt.getwch()
                except Exception:
                    break
                seq = _WIN_KEY_SEQUENCES.get(second)
                if seq is None:
                    continue
                self.input_queue.put(seq)
            else:
                self.input_queue.put(windows_key_bytes(ch))

    # -- POSIX -------------------------------------------------------------

    def _start_posix(self) -> None:
        import termios
        import tty

        try:
            self._saved_attr = termios.tcgetattr(0)
            tty.setraw(0, termios.TCSANOW)
        except Exception:
            self._saved_attr = None

    def _stop_posix(self) -> None:
        if self._saved_attr is not None:
            try:
                import termios

                termios.tcsetattr(0, termios.TCSADRAIN, self._saved_attr)
            except Exception:
                pass
            self._saved_attr = None

    def _read_input_posix(self) -> None:
        while self._started:
            try:
                data = os.read(0, 4096)
            except OSError:
                break
            if not data:
                break
            self.input_queue.put(data)

    def _read_input(self) -> None:
        if self._is_windows:
            self._read_input_windows()
        else:
            self._read_input_posix()
        self.input_queue.put(None)

    # -- common ------------------------------------------------------------

    def size(self) -> tuple[int, int]:
        """Current host terminal size as (cols, rows)."""
        if self._is_windows:
            cols, rows = self._win_size()
            if cols and rows:
                return cols, rows
            try:
                sz = os.get_terminal_size(1)
                return max(2, sz.columns), max(2, sz.lines)
            except OSError:
                return 80, 24
        try:
            sz = os.get_terminal_size(0)
            return max(2, sz.columns), max(2, sz.lines)
        except OSError:
            return 80, 24

    def _win_size(self) -> tuple[int, int]:
        try:
            import ctypes
            import ctypes.wintypes as wt

            class COORD(ctypes.Structure):
                _fields_ = [("X", wt.SHORT), ("Y", wt.SHORT)]

            class SMALL_RECT(ctypes.Structure):
                _fields_ = [
                    ("Left", wt.SHORT),
                    ("Top", wt.SHORT),
                    ("Right", wt.SHORT),
                    ("Bottom", wt.SHORT),
                ]

            class CONSOLE_SCREEN_BUFFER_INFO(ctypes.Structure):
                _fields_ = [
                    ("dwSize", COORD),
                    ("dwCursorPosition", COORD),
                    ("wAttributes", wt.WORD),
                    ("srWindow", SMALL_RECT),
                    ("dwMaximumWindowSize", COORD),
                ]

            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.GetStdHandle.restype = wt.HANDLE
            k.GetStdHandle.argtypes = [wt.DWORD]
            k.GetConsoleScreenBufferInfo.argtypes = [wt.HANDLE, ctypes.POINTER(CONSOLE_SCREEN_BUFFER_INFO)]
            k.GetConsoleScreenBufferInfo.restype = wt.BOOL
            handle = k.GetStdHandle(0xFFFFFFF5)  # STD_OUTPUT_HANDLE (-11)
            info = CONSOLE_SCREEN_BUFFER_INFO()
            if k.GetConsoleScreenBufferInfo(handle, ctypes.byref(info)):
                cols = info.srWindow.Right - info.srWindow.Left + 1
                rows = info.srWindow.Bottom - info.srWindow.Top + 1
                if cols > 1 and rows > 1:
                    return cols, rows
        except Exception:
            pass
        return 0, 0

    def write(self, data: bytes) -> None:
        if self._is_windows:
            if not self._windows_write(data):
                try:
                    sys.stdout.buffer.write(data)
                    sys.stdout.buffer.flush()
                except Exception:
                    pass
            return
        try:
            view = memoryview(data)
            while view:
                n = os.write(1, view)
                view = view[n:]
        except OSError:
            pass
