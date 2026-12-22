"""edit_cubed application: wire host terminal, pseudo terminal, emulator and renderer."""

from __future__ import annotations

import argparse
import queue
import sys
import threading
import time

from . import __version__
from .hostterm import QUIT_SEQUENCE, HostTerminal
from .render import DEFAULT_SPIN_SPEED, CubeRenderer, prepare_texture
from .session import create_session
from .terminal import Terminal


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="edit_cubed",
        description="Microsoft Edit rendered on a spinning 3D cube, for no reason.",
    )
    parser.add_argument("files", nargs="*", help="files (or directories) to open in Microsoft Edit")
    parser.add_argument(
        "--screen",
        metavar="COLSxROWS",
        help="editor screen size mapped onto each cube face (default: fit the spinning cube)",
    )
    parser.add_argument("--fps", type=float, default=30.0, help="frames per second (default 30)")
    parser.add_argument(
        "--speed",
        type=float,
        default=DEFAULT_SPIN_SPEED,
        help=f"spin speed in radians per second (default {DEFAULT_SPIN_SPEED})",
    )
    parser.add_argument("--version", action="version", version=f"edit_cubed {__version__}")
    return parser.parse_args(argv)


def parse_screen_size(text: str | None) -> tuple[int, int] | None:
    if not text:
        return None
    sep = "x" if "x" in text else ("X" if "X" in text else None)
    if sep is None:
        raise SystemExit(f"edit_cubed: --screen expects COLSxROWS, got {text!r}")
    left, right = text.split(sep, 1)
    try:
        cols, rows = int(left), int(right)
    except ValueError:
        raise SystemExit(f"edit_cubed: --screen expects COLSxROWS, got {text!r}") from None
    if cols < 4 or rows < 2:
        raise SystemExit("edit_cubed: --screen needs at least 4x2")
    return cols, rows


class App:
    def __init__(
        self,
        args: argparse.Namespace,
        host: HostTerminal | None = None,
        edit_argv: list[str] | None = None,
    ) -> None:
        self.args = args
        self.host = host or HostTerminal()
        self.edit_argv = edit_argv
        self.screen_size = parse_screen_size(args.screen)
        self.fps = max(1.0, float(args.fps))
        self.speed = float(args.speed)
        self.terminal: Terminal | None = None
        self.session = None
        self.renderer: CubeRenderer | None = None
        self._tree_lock = threading.Lock()
        self._host_size = (0, 0)

    # -- helpers -----------------------------------------------------------

    def _make_renderer(self, cols: int, rows: int) -> CubeRenderer:
        return CubeRenderer(cols, rows, screen_size=self.screen_size)

    # -- main loop ---------------------------------------------------------

    def run(self) -> int:
        host = self.host
        cols, rows = host.size()
        self._host_size = (cols, rows)
        self.renderer = self._make_renderer(cols, rows)
        tex_cols, tex_rows = self.renderer.texture_size

        argv = list(self.edit_argv) if self.edit_argv is not None else None
        if argv is None:
            from . import payload

            argv = [payload.payload_path(), *self.args.files]

        self.terminal = Terminal(tex_cols, tex_rows, respond=None)
        self.session = create_session(argv, tex_cols, tex_rows)
        terminal = self.terminal
        session = self.session
        terminal.respond = session.write

        def on_output(chunk: bytes) -> None:
            with self._tree_lock:
                terminal.feed(chunk)

        session.on_output = on_output

        host.start()
        exit_code: int | None = None
        next_frame = time.monotonic()
        last_size_check = 0.0
        try:
            while True:
                # 1. Input from the host terminal goes to the editor.
                while True:
                    try:
                        item = host.input_queue.get_nowait()
                    except queue.Empty:
                        break
                    if item is None:
                        # stdin closed: leave.
                        exit_code = session.poll() or 0
                        break
                    if item == QUIT_SEQUENCE:
                        session.close()
                        exit_code = 0
                        break
                    session.write(item)
                if exit_code is not None:
                    break

                # 2. Terminal resize?
                now = time.monotonic()
                if now - last_size_check > 0.2:
                    last_size_check = now
                    new_cols, new_rows = host.size()
                    if (new_cols, new_rows) != self._host_size and new_cols >= 8 and new_rows >= 4:
                        self._host_size = (new_cols, new_rows)
                        self.renderer = self._make_renderer(new_cols, new_rows)
                        new_tex = self.renderer.texture_size
                        if new_tex != (tex_cols, tex_rows):
                            tex_cols, tex_rows = new_tex
                            with self._tree_lock:
                                terminal.resize(tex_cols, tex_rows)
                            session.resize(tex_cols, tex_rows)

                # 2b. Did the session's output callback fail?
                err = getattr(session, "callback_error", None)
                if err is not None:
                    raise err

                # 3. Editor exited?
                rc = session.poll()
                if rc is not None:
                    # Drain any output that arrived together with the exit.
                    time.sleep(0.05)
                    exit_code = rc
                    break

                # 4. Draw the next cube frame.
                if now >= next_frame:
                    with self._tree_lock:
                        texture = prepare_texture(terminal)
                    t = now
                    yaw = t * self.speed
                    pitch = self.renderer.pitch_at(t)
                    host.write(self.renderer.render_ansi(texture, yaw, pitch))
                    interval = 1.0 / self.fps
                    next_frame += interval
                    if next_frame < time.monotonic() - interval:
                        next_frame = time.monotonic()

                # 5. Nap briefly.
                time.sleep(0.003)
        finally:
            host.stop()
            session.close()

        if exit_code not in (0, None):
            lines = [ln for ln in terminal.text_lines() if ln.strip()]
            print(f"edit_cubed: Microsoft Edit exited with code {exit_code}", file=sys.stderr)
            for ln in lines[-6:]:
                print("  " + ln, file=sys.stderr)
        return int(exit_code or 0)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if not sys.stdout.isatty() or not sys.stdin.isatty():
        print("edit_cubed: needs an interactive terminal (stdin and stdout must be TTYs)", file=sys.stderr)
        return 2
    app = App(args)
    try:
        return app.run()
    except KeyboardInterrupt:
        return 130
