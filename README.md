# ok-use

An MCP server that gives a coding agent (Claude Code, Codex, …) computer use on Windows. It replaces
the built-in computer-use tool with one that works on **any app**, without per-app permission tiers.
The workflow is the same (screenshot → act → screenshot), and it adds per-window **background** control
(the user keeps their mouse and keyboard) and an **elevated (admin)** mode.

## Install

```powershell
uv venv --python 3.12; uv pip install -e .
```

## Run

```powershell
.\.venv\Scripts\python.exe -m ok_use                 # stdio, for an agent that launches it
.\.venv\Scripts\python.exe -m ok_use --http          # HTTP on 127.0.0.1:8791 + bearer token
.\.venv\Scripts\python.exe -m ok_use --elevate       # HTTP, relaunched as administrator (UAC)
.\.venv\Scripts\python.exe -m ok_use config          # print .mcp.json snippets (stdio + admin HTTP)
.\.venv\Scripts\python.exe -m ok_use install-task    # elevated at every logon, no UAC prompt (run as admin)
.\.venv\Scripts\python.exe -m ok_use uninstall-task
```

For example `claude mcp add ok-use -- E:\projects\ok-use\.venv\Scripts\python.exe -m ok_use`.
The HTTP token is generated once and kept in `%APPDATA%\ok-use\settings.json` (or pass `--token`, or
set `OKUSE_TOKEN`). A running HTTP server writes its URL and token to `%APPDATA%\ok-use\server.json`.

## Tools

| Group | Tools |
| --- | --- |
| Observe | `screenshot`, `zoom`, `list_windows`, `list_controls`, `list_monitors`, `cursor_position`, `get_status` |
| Mouse | `click`, `double_click`, `mouse_move`, `mouse_down`, `mouse_up`, `drag`, `scroll` |
| Keyboard | `type_text`, `key`, `set_text` |
| Windows | `window_action` (focus, minimize, maximize, restore, show_noactivate, close, move, resize, topmost, …) |
| System | `clipboard_read`, `clipboard_write`, `run_command`, `launch`, `list_processes`, `kill_process`, `wait` |

**Targets and coordinates.** Without `window`, actions use the screen and real input (`SendInput`), and
`x, y` are pixels of the latest screen screenshot (scaled to `max_size`, default 1568 on the long edge).
With `window` (an hwnd, a title substring, `pid:1234` or `process:notepad.exe`), the screenshot is that
window's client area and coordinates are relative to it. DPI-unaware windows are handled in their own
logical pixels.

**Background mode** (the default when `window` is given) captures with `PrintWindow` (the window may be
covered) and posts mouse/keyboard messages to the control under the point, so the user's cursor, focus
and keyboard are untouched. It works for classic Win32, WinForms, WPF and many other apps. Games and
some Chromium/Electron content read raw input and ignore posted messages; use `mode="foreground"` for
those. Modifier chords (ctrl+s) are reliable only in foreground mode. Minimized windows cannot be captured.

**Admin level.** Windows blocks input from a normal process into an elevated one (UIPI). `list_windows`
marks those windows `controllable: false`. Start the server with `--elevate` (or `install-task`, which
registers a logon task with highest privileges) to drive elevated apps, and so that `run_command`,
`launch` and `kill_process` run as administrator. A stdio server inherits the agent's privileges, so the
elevated server is HTTP-only. UAC prompts on the secure desktop can't be automated.

## Layout

| File | Contents |
| --- | --- |
| `ok_use/win32.py` | ctypes layer: DPI awareness, windows, capture, `SendInput`, posted messages, elevation |
| `ok_use/control.py` | `Desktop`: targets, coordinate frames, background/foreground actions |
| `ok_use/server.py` | MCP tools, stdio/HTTP transports, elevation, logon task, CLI |
| `ok_use/http.py` | Bearer-token middleware and loopback socket binding |
