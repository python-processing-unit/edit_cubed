"""Tests for the application wiring, using a fake host terminal and fake editor session."""

from __future__ import annotations

import io
import queue
import sys
import time
import unittest
from contextlib import redirect_stderr
from unittest import mock

from edit_cubed import app as app_module
from edit_cubed.app import App, main, parse_args, parse_screen_size
from edit_cubed.hostterm import QUIT_SEQUENCE


class FakeHost:
    def __init__(self, cols=100, rows=30):
        self.dims = (cols, rows)
        self.input_queue: queue.Queue = queue.Queue()
        self.output: list[bytes] = []
        self.started = 0
        self.stopped = 0
        self.on_write = None

    def size(self):
        return self.dims

    def start(self):
        self.started += 1

    def stop(self):
        self.stopped += 1

    def write(self, data: bytes):
        self.output.append(data)
        if self.on_write:
            self.on_write(data)


class FakeSession:
    instances: list["FakeSession"] = []
    write_hook = None

    def __init__(self, argv, cols, rows):
        self.argv = list(argv)
        self.cols = cols
        self.rows = rows
        self.writes: list[bytes] = []
        self.resized: list[tuple[int, int]] = []
        self.closed = False
        self.rc = None
        self.on_output = None
        FakeSession.instances.append(self)

    def write(self, data: bytes):
        self.writes.append(data)
        if FakeSession.write_hook is not None:
            FakeSession.write_hook(self, data)

    def poll(self):
        return self.rc

    def resize(self, cols, rows):
        self.resized.append((cols, rows))
        self.cols, self.rows = cols, rows

    def close(self):
        self.closed = True

    def emit(self, data: bytes):
        if self.on_output:
            self.on_output(data)


class ParseTests(unittest.TestCase):
    def test_defaults(self):
        args = parse_args([])
        self.assertEqual(args.files, [])
        self.assertEqual(args.fps, 30.0)
        self.assertIsNone(args.screen)
        self.assertGreater(args.speed, 0.0)

    def test_files_and_options(self):
        args = parse_args(["--fps", "12", "--speed", "1.5", "--screen", "90x30", "a.txt", "b.txt"])
        self.assertEqual(args.files, ["a.txt", "b.txt"])
        self.assertEqual(args.fps, 12.0)
        self.assertEqual(args.speed, 1.5)
        self.assertEqual(parse_screen_size(args.screen), (90, 30))

    def test_screen_size_forms(self):
        self.assertIsNone(parse_screen_size(None))
        self.assertEqual(parse_screen_size("80x24"), (80, 24))
        self.assertEqual(parse_screen_size("80X24"), (80, 24))
        with self.assertRaises(SystemExit):
            parse_screen_size("80")
        with self.assertRaises(SystemExit):
            parse_screen_size("abcxdef")
        with self.assertRaises(SystemExit):
            parse_screen_size("2x2")


class AppLoopTests(unittest.TestCase):
    def setUp(self):
        FakeSession.instances.clear()
        FakeSession.write_hook = None
        self.addCleanup(setattr, FakeSession, "write_hook", None)
        self.host = FakeHost(100, 30)
        self.patcher = mock.patch.object(
            app_module,
            "create_session",
            side_effect=lambda argv, cols, rows, **kwargs: FakeSession(argv, cols, rows),
        )
        self.addCleanup(self.patcher.stop)
        self.patcher.start()

    def test_input_is_forwarded_and_exit_code_propagates(self):
        host = self.host
        app = App(parse_args(["--fps", "60", "doc.txt"]), host=host, edit_argv=["edit", "doc.txt"])

        def on_write(session, data):
            if data == b"hi":
                session.emit(b"\x1b[2J\x1b[1;1Hhello from edit")
                session.rc = 7

        FakeSession.write_hook = on_write
        host.input_queue.put(b"hi")
        with mock.patch.object(app_module.time, "sleep", lambda _s: None):
            rc = app.run()
        session = FakeSession.instances[0]
        self.assertEqual(rc, 7)
        self.assertEqual(host.started, 1)
        self.assertEqual(host.stopped, 1)
        self.assertEqual(session.argv, ["edit", "doc.txt"])
        self.assertTrue(session.closed)
        self.assertEqual(session.writes, [b"hi"])

    def test_first_frame_is_rendered(self):
        host = self.host
        app = App(parse_args(["--fps", "60"]), host=host, edit_argv=["edit"])

        def on_write(session, data):
            session.emit(b"\x1b[2J\x1b[1;1HFile Edit")

        def on_frame(data):
            if data.startswith(b"\x1b[?2026h"):
                FakeSession.instances[0].rc = 0

        FakeSession.write_hook = on_write
        host.on_write = on_frame
        host.input_queue.put(b"x")
        with mock.patch.object(app_module.time, "sleep", lambda _s: None):
            rc = app.run()
        self.assertEqual(rc, 0)
        frames = [o for o in host.output if o.startswith(b"\x1b[?2026h")]
        self.assertGreaterEqual(len(frames), 1)
        self.assertEqual(host.started, 1)
        self.assertEqual(host.stopped, 1)
        self.assertTrue(FakeSession.instances[0].closed)

    def test_emergency_quit_sequence_is_not_forwarded(self):
        host = self.host
        app = App(parse_args([]), host=host, edit_argv=["edit"])
        host.input_queue.put(b"abc")
        host.input_queue.put(QUIT_SEQUENCE)
        with mock.patch.object(app_module.time, "sleep", lambda _s: None):
            rc = app.run()
        session = FakeSession.instances[0]
        self.assertEqual(rc, 0)
        self.assertEqual(session.writes, [b"abc"])
        self.assertTrue(session.closed)

    def test_session_uses_renderer_texture_size(self):
        host = self.host
        app = App(parse_args(["--screen", "70x20"]), host=host, edit_argv=["edit"])

        def on_write(session, data):
            session.emit(b"\x1b[2J")
            session.rc = 0

        FakeSession.write_hook = on_write
        host.input_queue.put(b"a")
        with mock.patch.object(app_module.time, "sleep", lambda _s: None):
            app.run()
        session = FakeSession.instances[0]
        self.assertEqual((session.cols, session.rows), (70, 20))

    def test_resize_rebuilds_renderer_and_resizes_editor(self):
        host = self.host
        app = App(parse_args(["--fps", "240"]), host=host, edit_argv=["edit"])
        state = {"changed": False}

        def on_write(session, data):
            if not state["changed"]:
                state["changed"] = True
                host.dims = (80, 24)

        FakeSession.write_hook = on_write
        host.input_queue.put(b"z")

        real_sleep = time.sleep

        def fake_sleep(_s):
            real_sleep(0.001)
            sessions = FakeSession.instances
            if sessions and sessions[0].resized:
                sessions[0].rc = 0

        with mock.patch.object(app_module.time, "sleep", fake_sleep):
            rc = app.run()
        session = FakeSession.instances[0]
        self.assertEqual(rc, 0)
        self.assertTrue(session.resized, "session was never resized after host resize")
        cols, rows = session.resized[-1]
        self.assertLess(cols, 70)  # 80x24 host yields a smaller texture than 100x30
        self.assertGreaterEqual(cols, 16)
        self.assertGreaterEqual(rows, 4)

    def test_exit_code_is_returned(self):
        host = self.host
        app = App(parse_args([]), host=host, edit_argv=["edit"])

        def on_write(session, data):
            session.rc = 3

        FakeSession.write_hook = on_write
        host.input_queue.put(b"x")
        with mock.patch.object(app_module.time, "sleep", lambda _s: None):
            rc = app.run()
        self.assertEqual(rc, 3)


class MainTests(unittest.TestCase):
    def test_refuses_non_tty(self):
        err = io.StringIO()
        with mock.patch.object(sys.stdout, "isatty", return_value=False), redirect_stderr(err):
            rc = main([])
        self.assertEqual(rc, 2)
        self.assertIn("interactive terminal", err.getvalue())

    def test_needs_stdin_tty_too(self):
        err = io.StringIO()
        with mock.patch.object(sys.stdout, "isatty", return_value=True), mock.patch.object(
            sys.stdin, "isatty", return_value=False
        ), redirect_stderr(err):
            rc = main([])
        self.assertEqual(rc, 2)
        self.assertIn("interactive terminal", err.getvalue())

    def test_version_flag(self):
        with self.assertRaises(SystemExit) as cm:
            parse_args(["--version"])
        self.assertEqual(cm.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
