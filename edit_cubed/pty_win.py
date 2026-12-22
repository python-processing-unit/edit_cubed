"""Windows ConPTY backend: run a console program inside a pseudo console.

The child (Microsoft Edit) believes it is attached to a normal console; its
output becomes a VT byte stream that we read from a pipe, and anything we write
to the input pipe is delivered to the child as if typed.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import threading
import msvcrt
from ctypes import wintypes as wt

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)

_PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE = 0x00020016
_EXTENDED_STARTUPINFO_PRESENT = 0x00080000
_STARTF_USESTDHANDLES = 0x00000100
_HANDLE_FLAG_INHERIT = 0x00000001
_WAIT_OBJECT_0 = 0x00000000
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_STILL_ACTIVE = 259

_HANDLE = ctypes.c_void_p
_PHANDLE = ctypes.POINTER(ctypes.c_void_p)


class COORD(ctypes.Structure):
    _fields_ = [("X", wt.SHORT), ("Y", wt.SHORT)]


class _SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("nLength", wt.DWORD),
        ("lpSecurityDescriptor", ctypes.c_void_p),
        ("bInheritHandle", wt.BOOL),
    ]


class _STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wt.DWORD),
        ("lpReserved", wt.LPWSTR),
        ("lpDesktop", wt.LPWSTR),
        ("lpTitle", wt.LPWSTR),
        ("dwX", wt.DWORD),
        ("dwY", wt.DWORD),
        ("dwXSize", wt.DWORD),
        ("dwYSize", wt.DWORD),
        ("dwXCountChars", wt.DWORD),
        ("dwYCountChars", wt.DWORD),
        ("dwFillAttribute", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("wShowWindow", wt.WORD),
        ("cbReserved2", wt.WORD),
        ("lpReserved2", ctypes.c_void_p),
        ("hStdInput", _HANDLE),
        ("hStdOutput", _HANDLE),
        ("hStdError", _HANDLE),
    ]


class _STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [("StartupInfo", _STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]


class _PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", _HANDLE),
        ("hThread", _HANDLE),
        ("dwProcessId", wt.DWORD),
        ("dwThreadId", wt.DWORD),
    ]


def _bind(name, restype, *argtypes):
    fn = getattr(_k32, name)
    fn.restype = restype
    fn.argtypes = list(argtypes)
    return fn


_CreatePipe = _bind(
    "CreatePipe", wt.BOOL, _PHANDLE, _PHANDLE, ctypes.POINTER(_SECURITY_ATTRIBUTES), wt.DWORD
)
_CloseHandle = _bind("CloseHandle", wt.BOOL, _HANDLE)
_SetHandleInformation = _bind("SetHandleInformation", wt.BOOL, _HANDLE, wt.DWORD, wt.DWORD)
_CreateProcessW = _bind(
    "CreateProcessW",
    wt.BOOL,
    wt.LPCWSTR,
    wt.LPWSTR,
    ctypes.c_void_p,
    ctypes.c_void_p,
    wt.BOOL,
    wt.DWORD,
    ctypes.c_void_p,
    wt.LPCWSTR,
    ctypes.POINTER(_STARTUPINFOEXW),
    ctypes.POINTER(_PROCESS_INFORMATION),
)
_InitializeProcThreadAttributeList = _bind(
    "InitializeProcThreadAttributeList", wt.BOOL, ctypes.c_void_p, wt.DWORD, wt.DWORD, ctypes.POINTER(ctypes.c_size_t)
)
_UpdateProcThreadAttribute = _bind(
    "UpdateProcThreadAttribute",
    wt.BOOL,
    ctypes.c_void_p,
    wt.DWORD,
    ctypes.c_size_t,
    ctypes.c_void_p,
    ctypes.c_size_t,
    ctypes.c_void_p,
    ctypes.c_void_p,
)
_DeleteProcThreadAttributeList = _bind("DeleteProcThreadAttributeList", None, ctypes.c_void_p)
_WaitForSingleObject = _bind("WaitForSingleObject", wt.DWORD, _HANDLE, wt.DWORD)
_GetExitCodeProcess = _bind("GetExitCodeProcess", wt.BOOL, _HANDLE, ctypes.POINTER(wt.DWORD))
_TerminateProcess = _bind("TerminateProcess", wt.BOOL, _HANDLE, wt.UINT)
_WriteFile = _bind(
    "WriteFile", wt.BOOL, _HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p
)

if hasattr(_k32, "CreatePseudoConsole"):
    _CreatePseudoConsole = _bind(
        "CreatePseudoConsole", ctypes.c_long, COORD, _HANDLE, _HANDLE, wt.DWORD, _PHANDLE
    )
    _ResizePseudoConsole = _bind("ResizePseudoConsole", ctypes.c_long, _HANDLE, COORD)
    _ClosePseudoConsole = _bind("ClosePseudoConsole", None, _HANDLE)
else:  # pragma: no cover - very old Windows 10
    _CreatePseudoConsole = _ResizePseudoConsole = _ClosePseudoConsole = None


def conpty_available() -> bool:
    """True when this Windows build provides the ConPTY API."""
    return _CreatePseudoConsole is not None


def _winerr(what: str) -> OSError:
    err = ctypes.get_last_error()
    return OSError(err, f"{what} failed: {ctypes.FormatError(err).strip()}")


def _make_pipe() -> tuple[int, int]:
    """Create an anonymous pipe; the read end is inheritable, the write end is not."""
    sa = _SECURITY_ATTRIBUTES()
    sa.nLength = ctypes.sizeof(_SECURITY_ATTRIBUTES)
    sa.bInheritHandle = True
    r = ctypes.c_void_p()
    w = ctypes.c_void_p()
    if not _CreatePipe(ctypes.byref(r), ctypes.byref(w), ctypes.byref(sa), 0):
        raise _winerr("CreatePipe")
    # Only the ends handed to the child/pseudo console may be inherited.
    if not _SetHandleInformation(r, _HANDLE_FLAG_INHERIT, _HANDLE_FLAG_INHERIT):
        raise _winerr("SetHandleInformation(read)")
    if not _SetHandleInformation(w, _HANDLE_FLAG_INHERIT, 0):
        raise _winerr("SetHandleInformation(write)")
    return r.value, w.value


class WinPtySession:
    """Runs a command inside a Windows pseudo console for the current process."""

    def __init__(self, argv: list[str], cols: int, rows: int, cwd: str | None = None):
        if not conpty_available():
            raise OSError("ConPTY is not available on this version of Windows")
        self._argv = list(argv)
        self._cols = cols
        self._rows = rows
        self._cwd = cwd
        self._lock = threading.Lock()
        self._hpc = None
        self._in_write = None
        self._client_ends: tuple[int, ...] = ()
        self._out_fd: int | None = None
        self._hprocess = None
        self._hthread = None
        self._attr_buf = None
        self._reader: threading.Thread | None = None
        self._closed = False
        #: Called from the reader thread with each chunk of terminal output.
        self.on_output = None
        #: Set if the output callback raised; the app loop re-raises it.
        self.callback_error: BaseException | None = None
        #: Set (thread safely enough for CPython) once the output pipe reaches EOF.
        self.output_eof = threading.Event()
        self._start()

    # -- lifecycle ---------------------------------------------------------

    def _start(self) -> None:
        in_read, in_write = _make_pipe()
        out_read, out_write = _make_pipe()
        try:
            hpc = ctypes.c_void_p()
            hr = _CreatePseudoConsole(
                COORD(self._cols, self._rows),
                ctypes.c_void_p(in_read),
                ctypes.c_void_p(out_write),
                0,
                ctypes.byref(hpc),
            )
            if hr != 0:
                raise OSError(f"CreatePseudoConsole failed: HRESULT 0x{hr & 0xFFFFFFFF:08X}")
        except BaseException:
            _CloseHandle(ctypes.c_void_p(in_write))
            _CloseHandle(ctypes.c_void_p(out_read))
            raise
        self._hpc = hpc
        self._in_write = in_write
        # The pseudo console's ends of the pipes must stay open until the
        # client process has connected; they are closed after CreateProcess.
        self._client_ends = (in_read, out_write)

        # Attribute list carrying the pseudo console handle.
        size = ctypes.c_size_t(0)
        _InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
        attr_buf = ctypes.create_string_buffer(size.value)
        if not _InitializeProcThreadAttributeList(attr_buf, 1, 0, ctypes.byref(size)):
            raise _winerr("InitializeProcThreadAttributeList")
        self._attr_buf = attr_buf
        if not _UpdateProcThreadAttribute(
            attr_buf, 0, _PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE, self._hpc, ctypes.sizeof(_HANDLE), None, None
        ):
            raise _winerr("UpdateProcThreadAttribute")

        siex = _STARTUPINFOEXW()
        siex.StartupInfo.cb = ctypes.sizeof(_STARTUPINFOEXW)
        # STARTF_USESTDHANDLES with three NULL handles is what Microsoft
        # Terminal's own ConPTY connection does (ConptyConnection.cpp). Without
        # the flag, CreateProcessW copies the parent's std handles into the
        # child regardless of bInheritHandles, and the child writes its output
        # to the parent's console instead of to the pseudoconsole. With the
        # flag and NULL handles, the child's console initialization opens fresh
        # ConIn/ConOut handles against the pseudoconsole instead.
        siex.StartupInfo.dwFlags = _STARTF_USESTDHANDLES
        siex.lpAttributeList = ctypes.cast(attr_buf, ctypes.c_void_p)

        cmdline = ctypes.create_unicode_buffer(subprocess.list2cmdline(self._argv))
        pi = _PROCESS_INFORMATION()
        ok = _CreateProcessW(
            self._argv[0],
            cmdline,
            None,
            None,
            False,
            _EXTENDED_STARTUPINFO_PRESENT,
            None,
            self._cwd,
            ctypes.byref(siex),
            ctypes.byref(pi),
        )
        _DeleteProcThreadAttributeList(attr_buf)
        self._attr_buf = None
        # Only now may the pseudo console's pipe ends be closed (see docs).
        for h in self._client_ends:
            _CloseHandle(ctypes.c_void_p(h))
        self._client_ends = ()
        if not ok:
            err = _winerr("CreateProcessW")
            self._destroy_conpty()
            raise err
        self._hprocess = pi.hProcess
        self._hthread = pi.hThread

        # Read the pseudo console's output pipe through a Python file descriptor.
        self._out_fd = msvcrt.open_osfhandle(out_read, os.O_RDONLY)
        self._reader = threading.Thread(target=self._read_loop, name="conpty-reader", daemon=True)
        self._reader.start()

    def _read_loop(self) -> None:
        fd = self._out_fd
        try:
            while True:
                try:
                    chunk = os.read(fd, 65536)
                except OSError:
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

    # -- io ----------------------------------------------------------------

    def write(self, data: bytes) -> None:
        if isinstance(data, str):
            data = data.encode("utf-8")
        if not data or self._in_write is None:
            return
        with self._lock:
            written = 0
            buf = ctypes.create_string_buffer(data, len(data))
            while written < len(data):
                n = wt.DWORD(0)
                ok = _WriteFile(
                    ctypes.c_void_p(self._in_write),
                    ctypes.byref(buf, written),
                    len(data) - written,
                    ctypes.byref(n),
                    None,
                )
                if not ok or n.value == 0:
                    return
                written += n.value

    def resize(self, cols: int, rows: int) -> None:
        cols = max(1, int(cols))
        rows = max(1, int(rows))
        with self._lock:
            if self._hpc is None:
                return
            self._cols, self._rows = cols, rows
            _ResizePseudoConsole(self._hpc, COORD(cols, rows))

    # -- status ------------------------------------------------------------

    def poll(self) -> int | None:
        """Exit code if the child has exited, else None."""
        if self._hprocess is None:
            return -1
        if _WaitForSingleObject(self._hprocess, 0) != _WAIT_OBJECT_0:
            return None
        code = wt.DWORD(0)
        _GetExitCodeProcess(self._hprocess, ctypes.byref(code))
        return int(code.value)

    def wait(self, timeout: float | None = None) -> int | None:
        """Wait for the child to exit; returns the exit code or None on timeout."""
        if self._hprocess is None:
            return -1
        ms = 0xFFFFFFFF if timeout is None else max(0, int(timeout * 1000))
        if _WaitForSingleObject(self._hprocess, ms) != _WAIT_OBJECT_0:
            return None
        return self.poll()

    def _destroy_conpty(self) -> None:
        hpc, self._hpc = self._hpc, None
        if hpc:
            try:
                _ClosePseudoConsole(hpc)
            except Exception:
                pass

    def close(self) -> None:
        """Tear everything down. Safe to call more than once."""
        if self._closed:
            return
        self._closed = True
        proc, self._hprocess = self._hprocess, None
        if proc:
            if _WaitForSingleObject(proc, 0) != _WAIT_OBJECT_0:
                _TerminateProcess(proc, 1)
            _WaitForSingleObject(proc, 5000)
            _CloseHandle(proc)
        thread, self._hthread = self._hthread, None
        if thread:
            _CloseHandle(thread)
        ends, self._client_ends = self._client_ends, ()
        for h in ends:
            _CloseHandle(ctypes.c_void_p(h))
        self._destroy_conpty()
        reader = self._reader
        if reader is not None and reader is not threading.current_thread():
            reader.join(timeout=2.0)
        fd, self._out_fd = self._out_fd, None
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        with self._lock:
            hw, self._in_write = self._in_write, None
            if hw:
                _CloseHandle(ctypes.c_void_p(hw))
