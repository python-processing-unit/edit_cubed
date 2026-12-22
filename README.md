# edit_cubed

[Microsoft Edit](https://github.com/microsoft/edit) rendered on a spinning 3D cube, for no reason.

Inspired by [oakes/vim_cubed](https://github.com/oakes/vim_cubed).

Microsoft Edit 2.0.0 is a real, working terminal editor; `edit_cubed` captures its
screen through a pseudo terminal and maps every cell of the editor's UI onto the
faces of a rotating, shaded cube drawn with truecolor ANSI blocks and characters
in *your* terminal. All keys go straight to Edit, so you can actually edit files
on the cube, badly.

What it looks like (plain-text approximation of one frame; the real thing is
24-bit colour with shading, and it spins):

```text
                                      .                  .
    File  Edit  View  Help                    debuc_tide  │ 2  .
 1 │ hello from edit_cubed                                        .
 2 │ second line                                       █
 3 │                                                   █
   │                                                  ██
   │                                                  █  .
   │                                                  █
   │                                                  █  *
   │                                                 █
   │                                                 █
```

The top face shows the editor screen rotated with the cube (upside down when the
cube has turned half way), which is half the joke.

## Quick start

Requires a terminal with truecolor support and ConPTY (Windows 10 1809+ or
Windows Terminal) or a POSIX pseudo terminal (Linux, WSL), plus Python 3.10 or
newer. The checkout pins 3.13 in `.python-version` and uses
[uv](https://docs.astral.sh/uv/) for its environment and lockfile.

```powershell
uv sync                                # creates .venv (Python 3.13) and uv.lock
uv run edit_cubed                      # a scratch buffer
uv run edit_cubed README.md            # open files
uv run edit_cubed --screen 80x24 main.py
```

```bash
# Linux / WSL, from a checkout (needs the Linux payload: tools/fetch_payload.py --all)
uv run edit_cubed main.py              # or python3 -m edit_cubed main.py
```

Without uv, `py -3.13 -m edit_cubed` works from a checkout too, as does
`pip install -e .`, which adds an `edit_cubed` console script. To build a
single-file executable (PyInstaller lives in the optional `build` group):

```powershell
uv run --group build python tools/build_exe.py   # -> dist/edit_cubed.exe
```

## Options

| Option | Meaning |
| --- | --- |
| `FILE...` | files or directories to open in Microsoft Edit |
| `--screen COLSxROWS` | editor screen size mapped onto each cube face (default: sized to fit the spinning cube) |
| `--fps N` | frames per second (default 30) |
| `--speed RAD_PER_SEC` | spin speed in radians per second (default 0.7); `0` stops the cube |
| `--version` | print the version and exit |

## Controls

Every key goes to Microsoft Edit: type, move around with the arrow keys, use
`Ctrl+S` to save and `Ctrl+Q` to quit (when Edit exits, `edit_cubed` exits with
its exit code). `F12` is reserved as an emergency exit from the cube itself.

Because the editor screen has to fit on a cube face, the default editor screen
is whatever fits on one face at 1:1 text scale: 32x15 cells on an 80x24
terminal, 53x26 on a 120x40 one. Use `--screen` if you want a different editor
screen size squashed onto the face instead.

## How it works

```mermaid
flowchart LR
    subgraph HostTerm["host terminal (your window)"]
        keys([keyboard bytes])
        screen[[ANSI frames]]
    end
    keys --> hostterm
    subgraph edit_cubed
        hostterm[hostterm.py<br/>raw mode, alt screen, input queue] -->|VT input| pty
        pty[pty_win.py / pty_posix.py<br/>pseudo terminal + edit.exe] -->|VT output bytes| terminal
        terminal[terminal.py<br/>VT100/xterm emulator -> cell grid] -->|texture snapshot| render
        render[render.py<br/>ray-cast cube, shade, encode] --> screen
    end
    pty -.->|"runs"| edit[(Microsoft Edit 2.0.0)]
```

- `edit_cubed/pty_win.py` creates a Windows pseudo console (ConPTY) and starts the
  bundled `edit.exe` inside it; `edit_cubed/pty_posix.py` does the same with a
  POSIX `pty`. Edit sees a normal terminal; we get its VT output byte stream.
- `edit_cubed/terminal.py` is a small VT100/xterm emulator (cursor movement,
  erase/insert/delete, scroll regions, alternate screen, SGR 16/256/truecolor,
  wide and combining characters, replies to device status, window size and OSC
  colour queries) that turns that byte stream into a cell grid with colours.
- `edit_cubed/render.py` ray-casts a cube for every character cell of your
  terminal, samples the editor's cell grid as the texture on each face (text
  reads left to right on every face when that face looks at you), lights faces
  with a directional light, shades their foreground and background colours,
  draws a dark star field behind, and encodes the frame as truecolor ANSI
  (`SGR 38;2 / 48;2`) with synchronized output markers.
- `edit_cubed/app.py` wires it together: input forwarding, resize handling,
  30 fps frame pacing, and exit.
- On resize the cube is re-fitted to the new terminal size, the virtual editor
  screen is resized, and Microsoft Edit is told to reflow.

Rendering is pure Python; it renders at roughly 210 fps on a 120x40 terminal
and 90 fps at 200x55 on the development machine, so the 30 fps default has
plenty of headroom.

## Repository layout

```text
edit_cubed/            the Python package
  app.py               CLI and main loop
  hostterm.py          host terminal control (Windows console + POSIX termios)
  pty_win.py           ConPTY session (Windows)
  pty_posix.py         pty session (POSIX)
  session.py           picks the session backend for the platform
  terminal.py          VT emulator -> cell grid
  render.py            cube ray caster + ANSI encoder
  payload.py           locates the bundled Microsoft Edit and holds its digests
payload/               Microsoft Edit 2.0.0 binaries (unmodified) + its MIT licence
tests/                 unittest suite and raw ConPTY capture fixtures
tools/fetch_payload.py download/verify the Microsoft Edit payloads
tools/make_fixtures.py re-record the raw output fixtures from real Edit
tools/build_exe.py     PyInstaller single-file build
tools/launcher.py      entry point used by the build
.python-version        interpreter uv creates the virtual environment with (3.13)
uv.lock                locked install set for uv (the project and the build group)
```

## Development

```powershell
uv run python -m unittest discover -s tests -t . # 80 tests, no third-party deps
uv run python tools/fetch_payload.py --all       # Windows + Linux payloads
uv run python tools/make_fixtures.py             # re-record Edit output fixtures (Windows)
uv run --group build python tools/build_exe.py   # single-file executable in dist/
uv lock --upgrade                                # refresh uv.lock
```

On Linux or WSL, `uv run python -m unittest discover -s tests -t .` (or plain
`python3 -m unittest discover -s tests -t .`) runs the POSIX pseudo terminal
tests instead of the ConPTY ones; either way 5 platform-specific tests are
skipped.

The tests cover the VT emulator (including parsing real captures of Microsoft
Edit 2.0.0 recorded through ConPTY), the renderer (orientation of all six faces,
shading, fit-to-screen during a full spin, ANSI round trip through the
emulator), the app loop with a fake host/session, the PTY backends, and the
payload digests.

## Troubleshooting

**Microsoft Edit reports "Access is denied. (os error 5)" when saving, and it
cannot open some files.** On Windows, a process starts at the integrity level
stamped on its executable. If `payload/msedit-windows-x86_64.exe` carries a
`Low Mandatory Level` label (for example because a sandboxed downloader
extracted it), Edit runs at low integrity and can only write low-integrity
files. Check with `icacls payload\msedit-windows-x86_64.exe`; if you see a
`Mandatory Label\Low Mandatory Level` line, recreate the payload so it gets the
default label:

```powershell
uv run python tools/fetch_payload.py
```

The same applies to the file you want to edit: it must be writable by a
normal-integrity process.

**The cube looks like mush.** The editor screen has to fit on a cube face.
Use a bigger terminal window, lower `--speed`, or set `--screen` to something
smaller than the face so the text is enlarged rather than sampled.

**No colour / escape codes everywhere.** You need a truecolor terminal
(Windows Terminal, modern conhost, most Linux terminals). If your console output
code page garbles the box-drawing characters, `edit_cubed` already switches the
Windows console output code page to UTF-8 for the duration of the session.

**It will not start in a pipe.** `edit_cubed` insists on interactive stdin and
stdout, because editing a cube in a log file helps nobody.

**Unsupported platform.** The bundled payloads cover x86_64 Windows and x86_64
Linux. Other platforms fail with a clear message from `payload.py`.

## Prior art and notes

- [oakes/vim_cubed](https://github.com/oakes/vim_cubed) renders Vim on an
  OpenGL cube; this is the same idea for a terminal-only editor, rendered with
  ANSI cells instead of OpenGL, and it runs the real Microsoft Edit binary
  rather than reimplementing an editor.
- Microsoft Edit is MIT licensed and unmodified in `payload/`; see
  `THIRD_PARTY_NOTICES.md`.

## Provenance

This repository was built autonomously by [an agent](https://min-agent.com) from a loose, one-line spec. It is not a port of vim_cubed's code; only the idea was borrowed.

The repository owner did **not** architect this project, has not reviewed its design, and has no idea how it works. Do not ask the owner technical questions about it, because the owner cannot answer them. Bug reports and pull requests are welcome, but expect no technical guidance from the owner.

## License

[The Unlicense](UNLICENSE). See `THIRD_PARTY_NOTICES.md` for third-party components.
