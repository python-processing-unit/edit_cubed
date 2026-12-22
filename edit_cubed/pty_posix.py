"""POSIX pseudo terminal backend (Linux): run a program on a fresh pty."""

from __future__ import annotations

import errno
import fcntl
import os
import pty
import signal
import struct
import subprocess
import termios
import threading


class PosixPtySession:
    """Runs a command on a new pseudo terminal, exposing its byte stream."""

    def __init__(self, argv: list[str], cols: int, rows: int, cwd: str | None = None, env: dict | None = None):
        self._argv = list(argv)
        self._master: int | None = None
        self._proc: subprocess.Popen | None = None
        self._reader: threading.Thread | None = None
        self._closed = False
        #: Called from the reader thread with each chunk of terminal output.
        self.on_output = None
        #: Set if the output callback raised; the app loop re-raises it.
        self.callback_error: BaseException | None = None
        self.output_eof = threading.Event()
        self._start(max(1, int(cols)), max(1, int(rows)), cwd, env)

    def _start(self, cols: int, rows: int, cwd: str | None, env: dict | None) -> None:
        master, slave = pty.openpty()
        try:
            self._set_winsize(master, cols, rows)
            child_env = dict(os.environ if env is None else env)
            child_env.setdefault("TERM", "xterm-256color")
            child_env["COLORTERM"] = "truecolor"
            self._proc = subprocess.Popen(
                self._argv,
                stdin=slave,
                stdout=slave,
                stderr=slave,
                cwd=cwd,
                env=child_env,
                start_new_session=True,
                close_fds=True,
            )
        except BaseException:
            os.close(master)
            os.close(slave)
            raise
        os.close(slave)
        self._master = master
        self._reader = threading.Thread(target=self._read_loop, name="pty-reader", daemon=True)
        self._reader.start()

    @staticmethod
    def _set_winsize(fd: int, cols: int, rows: int) -> None:
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def _read_loop(self) -> None:
        fd = self._master
        try:
            while True:
                try:
                    chunk = os.read(fd, 65536)
                except OSError as err:
                    if err.errno in (errno.EIO, errno.EBADF):
                        break
                    if err.errno == errno.EINTR:
                        continue
                    break
                if not chunk:
                    break
                cb = self.on_output
                if cb is not None:
                    try:
                        cb(chunk)
                    except BaseException as err:  # surfaced again by the app loop
                        self.callback_error = err
                        break
        finally:
            self.output_eof.set()

    def write(self, data: bytes) -> None:
        if isinstance(data, str):
            data = data.encode("utf-8")
        fd = self._master
        if not data or fd is None:
            return
        view = memoryview(data)
        while view:
            try:
                n = os.write(fd, view)
            except OSError:
                return
            view = view[n:]

    def resize(self, cols: int, rows: int) -> None:
        cols = max(1, int(cols))
        rows = max(1, int(rows))
        fd = self._master
        if fd is None:
            return
        try:
            self._set_winsize(fd, cols, rows)
            if self._proc is not None:
                os.killpg(self._proc.pid, signal.SIGWINCH)
        except OSError:
            pass

    def poll(self) -> int | None:
        if self._proc is None:
            return -1
        return self._proc.poll()

    def wait(self, timeout: float | None = None) -> int | None:
        if self._proc is None:
            return -1
        try:
            return self._proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return None

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        proc, self._proc = self._proc, None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=2.0)
                except Exception:
                    pass
        reader = self._reader
        if reader is not None and reader is not threading.current_thread():
            reader.join(timeout=2.0)
        fd, self._master = self._master, None
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
