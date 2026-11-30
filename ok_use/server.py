"""ok-use: a computer-use style MCP server for the Windows desktop.

It works on any app: screenshots,
mouse, keyboard, windows, clipboard, processes and shell commands. Window-targeted actions run in
the background by default (posted messages + PrintWindow), so the user's own mouse and keyboard
stay free. Run it elevated (--elevate, or the logon task) to control elevated apps and run admin
commands.

  ok-use setup            register the elevated task (one UAC prompt) and configure Claude Code / Codex
  ok-use uninstall        undo setup
  ok-use status           show what is installed and running
  ok-use                  stdio for an agent; relays to the elevated server when the task is installed
  ok-use --local          stdio, always in this process (the agent's own privileges)
  ok-use --http           HTTP on 127.0.0.1:8791 with a bearer token
  ok-use --elevate        HTTP, relaunched as administrator (UAC prompt)
  ok-use config           print an .mcp.json snippet
  ok-use browser ...      Playwright browser sessions: start | stop | status | env | install | delete
"""
from __future__ import annotations

import argparse
import asyncio
import functools
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

NAME = 'ok-use'
DEFAULT_PORT = 8791
Window = str | int | None  # hwnd, title substring, "pid:N" or "process:name.exe"; None = the screen

INSTRUCTIONS = """Computer use for Windows: see and control any application on this desktop.
Workflow: screenshot -> act -> screenshot to check. Coordinates are pixels of the latest screenshot of the \
same target (the screen, or one window), so take a screenshot of a target before acting on it.
Targets: omit `window` to act on the screen with real mouse/keyboard input (moves the user's cursor). Pass \
`window` (hwnd from list_windows, a title substring, "pid:1234" or "process:notepad.exe") to work inside that \
window; screenshots then show only its client area, even when it is covered by other windows. \
`mode` for window actions: "background" (default) posts messages to the window without focusing it or moving \
the cursor; "foreground" focuses it and sends real input. Background input works for most classic Win32/WinForms/\
WPF apps and many others but some apps (games, some Chromium/Electron widgets) ignore posted input: if an action \
has no visible effect, retry with mode="foreground". Keyboard shortcuts with modifiers are most reliable in \
foreground mode; for text boxes prefer type_text or set_text. \
list_controls shows a window's child controls with their rects (screenshot frame) and handles for `control`. \
Admin: get_status says whether the server is elevated. Windows whose `controllable` is false belong to elevated \
processes and need an elevated server. run_command and launch run with the server's privileges. \
Minimized windows cannot be captured; use window_action(action="show_noactivate"). Web pages: the preferred way is NOT these tools but a Playwright for Python script that you write and run yourself with this server's Python, connecting over CDP to a persistent browser session (`with ok_use.browser.session() as s:`) that stays open between scripts. Call playwright_env once for the interpreter path, running sessions and an example. Use the screen/window tools for native apps, and for browser UI Playwright cannot reach (permission prompts, file dialogs)."""


def build_server(desktop=None):
    from mcp.server import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
    from mcp.server.mcpserver.utilities.types import Image

    from .control import Desktop

    desk = desktop or Desktop()
    mcp = MCPServer(NAME, instructions=INSTRUCTIONS)

    def tool():
        def deco(fn):
            if asyncio.iscoroutinefunction(fn):
                @functools.wraps(fn)
                async def wrapper(*args, **kwargs):
                    try:
                        return await fn(*args, **kwargs)
                    except ToolError:
                        raise
                    except Exception as e:  # noqa: BLE001
                        raise ToolError(f'{type(e).__name__}: {e}') from e
            else:
                @functools.wraps(fn)
                def wrapper(*args, **kwargs):
                    try:
                        return fn(*args, **kwargs)
                    except ToolError:
                        raise
                    except Exception as e:  # noqa: BLE001
                        raise ToolError(f'{type(e).__name__}: {e}') from e
            return mcp.tool()(wrapper)
        return deco

    def image_result(data: bytes, info: dict, fmt: str) -> list:
        return [Image(data=data, format='jpeg' if fmt.lower() in ('jpg', 'jpeg') else fmt.lower()),
                json.dumps(info)]

    # -- observe ---------------------------------------------------------------------
    @tool()
    def screenshot(window: Window = None, monitor: int | None = None, max_size: int = 1568,
                   format: str = 'png', method: str = 'auto') -> list:
        """Capture the screen (monitor index, -1 = all monitors; default primary) or a window's client area.

        Sets the coordinate frame for later actions on the same target. The image is scaled to fit
        max_size on its long edge (0 = full resolution). method for windows: auto | printwindow
        (works while covered) | screen (copies what is visible). format: png | jpeg | webp."""
        data, info = desk.screenshot(window, monitor, max_size, format, method)
        return image_result(data, info, format)

    @tool()
    def zoom(region: list[float], window: Window = None, max_size: int = 1568, format: str = 'png') -> list:
        """Look closer at [x, y, width, height] of the target's latest screenshot frame (full detail).
        Does not change the coordinate frame."""
        data, info = desk.zoom(region, window, max_size, format)
        return image_result(data, info, format)

    @tool()
    def list_windows(query: str | None = None, include_hidden: bool = False) -> dict:
        """Top-level windows in z-order (topmost first): hwnd, title, class, pid, process, rect, client,
        state, elevated/integrity and whether this server can control it. query filters by title,
        process or class name."""
        return {'windows': desk.list_windows(query, include_hidden)}

    @tool()
    def list_controls(window: str | int, max_items: int = 300) -> dict:
        """Child controls of a window (handle, class, text, rect in the window's screenshot frame).
        Pass a handle as `control` to type_text / key / set_text to aim at it directly."""
        return {'controls': desk.list_controls(window, max_items)}

    @tool()
    def list_monitors() -> dict:
        """Monitors in physical pixels; index 0 is the primary monitor."""
        from . import win32
        return {'monitors': [m.as_dict() for m in win32.monitors()]}

    @tool()
    def cursor_position(window: Window = None) -> dict:
        """Mouse cursor position in the target's screenshot frame (and in screen pixels)."""
        return desk.cursor_position(window)

    @tool()
    def get_status() -> dict:
        """Server privileges (elevated, integrity), user, session, monitors and the foreground window."""
        return desk.status()

    # -- mouse -------------------------------------------------------------------------
    @tool()
    def click(x: float | None = None, y: float | None = None, button: str = 'left', clicks: int = 1,
              window: Window = None, mode: str = 'auto', modifiers: str | None = None) -> dict:
        """Click at (x, y) in the target's frame (screen mode: current cursor position when omitted).
        button: left | right | middle. clicks: 2 = double click. modifiers e.g. "ctrl" or "shift+ctrl".
        With real input the cursor hovers briefly before the press and the button stays down 0.05 s,
        so apps that poll the mouse each frame (games) see the click."""
        return desk.click(x, y, button, clicks, window, mode, modifiers)

    @tool()
    def double_click(x: float, y: float, window: Window = None, mode: str = 'auto') -> dict:
        """Double left click at (x, y)."""
        return desk.click(x, y, 'left', 2, window, mode)

    @tool()
    def mouse_move(x: float, y: float, window: Window = None, mode: str = 'auto') -> dict:
        """Move the mouse to (x, y) (hover). Background mode sends WM_MOUSEMOVE without moving the cursor."""
        return desk.mouse_move(x, y, window, mode)

    @tool()
    def mouse_down(button: str = 'left', x: float | None = None, y: float | None = None,
                   window: Window = None, mode: str = 'auto') -> dict:
        """Press and hold a mouse button (optionally at x, y). Release it with mouse_up."""
        return desk.mouse_button('down', button, x, y, window, mode)

    @tool()
    def mouse_up(button: str = 'left', x: float | None = None, y: float | None = None,
                 window: Window = None, mode: str = 'auto') -> dict:
        """Release a mouse button (optionally at x, y)."""
        return desk.mouse_button('up', button, x, y, window, mode)

    @tool()
    def drag(start_x: float, start_y: float, x: float, y: float, button: str = 'left', window: Window = None,
             mode: str = 'auto', duration: float = 0.6, modifiers: str | None = None, hold: float = 0.15) -> dict:
        """Press at (start_x, start_y), hold `hold` seconds, glide to (x, y) over `duration` seconds,
        hover there briefly and release. modifiers (e.g. "ctrl" to copy, "shift") are held throughout.
        mode="auto" uses real input even with `window` (focuses it and moves the cursor), because drag
        and drop (OLE, Explorer, list reordering, Chromium) ignores posted messages. mode="background"
        posts the drag to the control under the start point without touching the real mouse; it works
        only where the app reads the button from the message itself (many games and custom-drawn views)
        and fails or stops early where it captures the mouse or checks the real button (common-control
        sliders, scroll bars, Tk, WinUI, Explorer). Check with a screenshot. For multi-stage drags use mouse_down, mouse_move (repeatable) and mouse_up."""
        return desk.drag(start_x, start_y, x, y, button, window, mode, duration, modifiers, hold)

    @tool()
    def scroll(x: float | None = None, y: float | None = None, direction: str = 'down', amount: int = 3,
               window: Window = None, mode: str = 'auto') -> dict:
        """Scroll the wheel at (x, y): direction up | down | left | right, amount in notches (one wheel
        event per notch)."""
        return desk.scroll(x, y, direction, amount, window, mode)

    # -- keyboard ----------------------------------------------------------------------
    @tool()
    def type_text(text: str, window: Window = None, mode: str = 'auto', control: int | None = None) -> dict:
        """Type text (any Unicode; newlines press Enter) into the focused control, or into `control`."""
        return desk.type_text(text, window, mode, control)

    @tool()
    def key(keys: str, repeat: int = 1, hold: float = 0.0, window: Window = None, mode: str = 'auto',
            control: int | None = None) -> dict:
        """Press a key or chord: "enter", "ctrl+s", "alt+f4", "win+r", "shift+tab", "f5", "a".
        repeat presses it again; hold keeps it down for that many seconds. With real input (foreground)
        each press lasts at least 0.05 s and chord keys go down 20 ms apart, so apps that poll the
        keyboard each frame (games) see it."""
        return desk.key(keys, repeat, hold, window, mode, control)

    @tool()
    def set_text(text: str, window: str | int, control: int | None = None) -> dict:
        """Replace the whole text of an edit control (the focused one, or `control`) without typing.
        Background-safe; the app may not see it as user input."""
        return desk.set_text(text, window, control)

    # -- windows ------------------------------------------------------------------------
    @tool()
    def window_action(window: str | int, action: str, x: int | None = None, y: int | None = None,
                      width: int | None = None, height: int | None = None) -> dict:
        """focus | minimize | maximize | restore | show | show_noactivate | hide | close | move | resize |
        move_resize | topmost | not_topmost. move/resize take screen pixels (x, y, width, height)."""
        return desk.window_action(window, action, x, y, width, height)

    # -- system ----------------------------------------------------------------------------
    @tool()
    def clipboard_read() -> dict:
        """The clipboard's text (and the file paths when files were copied)."""
        import win32clipboard as cb
        out: dict[str, Any] = {'text': None}
        cb.OpenClipboard()
        try:
            if cb.IsClipboardFormatAvailable(cb.CF_UNICODETEXT):
                out['text'] = cb.GetClipboardData(cb.CF_UNICODETEXT)
            if cb.IsClipboardFormatAvailable(cb.CF_HDROP):
                out['files'] = list(cb.GetClipboardData(cb.CF_HDROP))
        finally:
            cb.CloseClipboard()
        return out

    @tool()
    def clipboard_write(text: str) -> dict:
        """Put text on the clipboard."""
        import win32clipboard as cb
        cb.OpenClipboard()
        try:
            cb.EmptyClipboard()
            cb.SetClipboardData(cb.CF_UNICODETEXT, text)
        finally:
            cb.CloseClipboard()
        return {'ok': True, 'chars': len(text)}

    @tool()
    async def run_command(command: str, shell: str = 'powershell', cwd: str | None = None,
                          timeout: float = 120) -> dict:
        """Run a command with this server's privileges (admin when elevated) and return its output.
        shell: powershell | pwsh | cmd | none (command is an executable path with arguments)."""
        return await _run_command(command, shell, cwd, timeout)

    @tool()
    def launch(target: str, arguments: str = '', cwd: str | None = None, elevated: bool = False,
               show: str = 'normal') -> dict:
        """Open an app, file, folder or URL like the Run dialog. elevated=True asks for admin (no prompt when
        the server is already elevated). show: normal | minimized | maximized | hidden. Returns the windows
        that appear within a few seconds for follow-up actions."""
        return _launch(desk, target, arguments, cwd, elevated, show)

    @tool()
    def list_processes(query: str | None = None, limit: int = 200) -> dict:
        """Running processes (pid, name, exe, user, memory MB), filtered by name/exe substring."""
        return {'processes': _processes(query, limit)}

    @tool()
    def kill_process(pid: int, tree: bool = False) -> dict:
        """Terminate a process (and its children with tree=True). Elevated processes need an elevated server."""
        import psutil
        p = psutil.Process(pid)
        victims = (p.children(recursive=True) if tree else []) + [p]
        for v in victims:
            try:
                v.terminate()
            except psutil.NoSuchProcess:
                pass
        gone, alive = psutil.wait_procs(victims, timeout=3)
        for v in alive:
            v.kill()
        return {'terminated': [v.pid for v in victims]}

    @tool()
    def playwright_env() -> dict:
        """How to automate browsers with Playwright scripts (the preferred way for web pages): the Python
        interpreter to run them with, installed browsers, running persistent sessions (CDP URLs) and an example."""
        from . import browser
        return browser.playwright_env()

    @tool()
    async def wait(seconds: float = 1.0) -> dict:
        """Wait (up to 60 s), e.g. for an app to load before the next screenshot."""
        await asyncio.sleep(max(0.0, min(60.0, seconds)))
        return {'waited': seconds}

    return mcp


async def _run_command(command: str, shell: str, cwd: str | None, timeout: float) -> dict:
    if shell in ('powershell', 'pwsh'):
        exe = 'powershell.exe' if shell == 'powershell' else 'pwsh.exe'
        args = [exe, '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command',
                '[Console]::OutputEncoding=[Text.Encoding]::UTF8; ' + command]
        proc = await asyncio.create_subprocess_exec(*args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                                    stdin=subprocess.DEVNULL, creationflags=0x08000000)
    elif shell == 'cmd':
        proc = await asyncio.create_subprocess_shell(command, cwd=cwd, stdout=subprocess.PIPE,
                                                     stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                                                     creationflags=0x08000000)
    elif shell == 'none':
        proc = await asyncio.create_subprocess_exec(*_split(command), cwd=cwd, stdout=subprocess.PIPE,
                                                    stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                                                    creationflags=0x08000000)
    else:
        raise ValueError('shell must be powershell, pwsh, cmd or none')
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        import psutil
        try:
            for c in psutil.Process(proc.pid).children(recursive=True):
                c.kill()
        except psutil.Error:
            pass
        proc.kill()
        out, err = await proc.communicate()
        return {'exit_code': None, 'timed_out': True, 'stdout': _decode(out)[-20000:], 'stderr': _decode(err)[-5000:]}
    return {'exit_code': proc.returncode, 'stdout': _decode(out)[-20000:], 'stderr': _decode(err)[-5000:]}


def _split(command: str) -> list[str]:
    import ctypes
    argc = ctypes.c_int()
    fn = ctypes.windll.shell32.CommandLineToArgvW
    fn.restype = ctypes.POINTER(ctypes.c_wchar_p)
    argv = fn(command, ctypes.byref(argc))
    try:
        return [argv[i] for i in range(argc.value)]
    finally:
        ctypes.windll.kernel32.LocalFree(argv)


def _decode(data: bytes) -> str:
    for enc in ('utf-8', 'mbcs'):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode('utf-8', 'replace')


def _launch(desk, target: str, arguments: str, cwd: str | None, elevated: bool, show: str) -> dict:
    import time

    from . import win32
    shows = {'normal': 1, 'minimized': 7, 'maximized': 3, 'hidden': 0}
    if show not in shows:
        raise ValueError(f'show must be one of {list(shows)}')
    before = set(win32.enum_windows())
    win32.shell_execute(target, arguments, cwd, 'runas' if elevated and not win32.is_admin() else 'open',
                        shows[show])
    new: list[int] = []
    for _ in range(30):
        time.sleep(0.2)
        new = [h for h in win32.enum_windows() if h not in before and win32.window_text(h)]
        if new:
            time.sleep(0.3)
            new = [h for h in win32.enum_windows() if h not in before and win32.window_text(h)]
            break
    return {'launched': target, 'elevated': elevated or win32.is_admin(),
            'new_windows': [desk.describe(h) for h in new]}


def _processes(query: str | None, limit: int) -> list[dict]:
    import psutil
    q = (query or '').lower()
    out = []
    for p in psutil.process_iter(['pid', 'name', 'exe', 'username', 'memory_info']):
        i = p.info
        name, exe = i.get('name') or '', i.get('exe') or ''
        if q and q not in name.lower() and q not in exe.lower():
            continue
        mem = i.get('memory_info')
        out.append({'pid': i['pid'], 'name': name, 'exe': exe, 'user': i.get('username'),
                    'memory_mb': round(mem.rss / 2**20, 1) if mem else None})
        if len(out) >= limit:
            break
    return out


# -- transports / CLI -----------------------------------------------------------------------
def _state_path() -> Path:
    from . import settings
    return settings.PATH.parent / 'server.json'


def _token(cli_token: str | None) -> str:
    if cli_token:
        return cli_token
    if os.environ.get('OKUSE_TOKEN'):
        return os.environ['OKUSE_TOKEN']
    import secrets

    from . import settings
    cfg = settings.load()
    if not cfg.get('token'):
        cfg['token'] = secrets.token_urlsafe(32)
        settings.save(cfg)
    return cfg['token']


def _log(*parts):
    stream = sys.stderr or sys.stdout
    if stream:
        print(*parts, file=stream, flush=True)


class _Activity:
    """ASGI middleware that tracks in-flight requests and the time of the last one (for idle shutdown)."""

    def __init__(self, app):
        import time
        self.app, self.inflight, self.last = app, 0, time.monotonic()

    async def __call__(self, scope, receive, send):
        import time
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        self.inflight += 1
        try:
            await self.app(scope, receive, send)
        finally:
            self.inflight -= 1
            self.last = time.monotonic()


def serve_http(port: int, token: str, idle_timeout: float = 0):
    import time

    import uvicorn
    from mcp.server.transport_security import TransportSecuritySettings

    from .http import BearerAuth, bind
    from . import win32

    sock = bind(port)
    port = sock.getsockname()[1]
    mcp = build_server()
    import logging
    logging.getLogger('mcp').setLevel(logging.WARNING)  # stateless mode logs every request at INFO
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[f'127.0.0.1:{port}', f'localhost:{port}'],
        allowed_origins=[f'http://127.0.0.1:{port}', f'http://localhost:{port}'])
    # Stateless: every request stands alone, so the stdio bridge survives a server restart.
    activity = _Activity(mcp.streamable_http_app(json_response=True, stateless_http=True,
                                                 transport_security=security))
    app = BearerAuth(activity, token)
    url = f'http://127.0.0.1:{port}/mcp'
    record = _state_path()
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps({'url': url, 'token': token, 'pid': os.getpid(), 'elevated': win32.is_admin()},
                                 indent=2), encoding='utf-8')
    _log(f'{NAME} MCP listening on {url} ({"elevated" if win32.is_admin() else "not elevated"}); '
         f'connection record: {record}' + (f'; exits after {idle_timeout:.0f}s idle' if idle_timeout else ''))
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_level='warning',
                                           access_log=False, log_config=None))

    async def watch_idle():
        while not server.should_exit:
            await asyncio.sleep(min(30.0, idle_timeout / 4))
            if activity.inflight == 0 and time.monotonic() - activity.last > idle_timeout:
                _log(f'idle for {idle_timeout:.0f}s, exiting')
                server.should_exit = True

    async def main():
        watcher = asyncio.create_task(watch_idle()) if idle_timeout > 0 else None
        try:
            await server.serve(sockets=[sock])
        finally:
            if watcher:
                watcher.cancel()

    try:
        asyncio.run(main())
    finally:
        try:
            if json.loads(record.read_text(encoding='utf-8')).get('pid') == os.getpid():
                record.unlink()
        except (OSError, ValueError):
            pass


def client_config() -> dict:
    from .install import server_entry
    command, args = server_entry()
    return {'mcpServers': {NAME: {'command': command, 'args': args}}}


def _relaunch_elevated(argv: list[str]):
    from . import win32
    args = [a for a in argv if a != '--elevate']
    if '--http' not in args:
        args.append('--http')
    params = subprocess.list2cmdline(['-m', 'ok_use', *args])
    win32.shell_execute(sys.executable, params, str(Path.home()), 'runas', 1)
    _log(f'Started an elevated {NAME} server in a new console window. Its URL and token are written to '
         f'{_state_path()}.')


def _log_to_file():
    """pythonw (the scheduled task) has no console: send stdout/stderr to %APPDATA%\\ok-use\\server.log."""
    if sys.stderr is not None and sys.stdout is not None:
        return
    path = _state_path().with_name('server.log')
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > 1_000_000:
            path.replace(path.with_suffix('.log.1'))
        f = open(path, 'a', encoding='utf-8', buffering=1)
    except OSError:
        return
    sys.stderr = sys.stderr or f
    sys.stdout = sys.stdout or f


COMMANDS = ['serve', 'setup', 'uninstall', 'status', 'config', 'install-task', 'uninstall-task']


def main(argv: list[str] | None = None) -> int:
    _log_to_file()
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ['browser']:
        from . import browser
        return browser.main(argv[1:])
    parser = argparse.ArgumentParser(prog='ok-use', description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('command', nargs='?', choices=COMMANDS, default='serve')
    parser.add_argument('--local', action='store_true',
                        help='stdio: serve in this process even when the elevated task is installed')
    parser.add_argument('--http', action='store_true', help='serve streamable HTTP instead of stdio')
    parser.add_argument('--port', type=int, default=DEFAULT_PORT, help=f'HTTP port (default {DEFAULT_PORT})')
    parser.add_argument('--token', help='bearer token (default: generated once and kept in the settings)')
    parser.add_argument('--elevate', action='store_true', help='relaunch as administrator (implies --http)')
    parser.add_argument('--idle-timeout', type=int, default=None,
                        help='HTTP: exit after this many idle seconds (0 = never; the task uses 1800)')
    parser.add_argument('--no-admin', action='store_true', help='setup: skip the elevated task (no UAC prompt)')
    parser.add_argument('--at-logon', action='store_true', help='setup: also start the elevated server at logon')
    parser.add_argument('--agent', action='append', choices=['claude', 'codex'],
                        help='setup: configure only this agent (repeatable; default: every one found)')
    parser.add_argument('--keep-builtin', action='store_true',
                        help='setup: do not deny the built-in computer-use tools in Claude Code')
    parser.add_argument('--user', help=argparse.SUPPRESS)
    parser.add_argument('--result', help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    idle = 1800 if args.idle_timeout is None else args.idle_timeout

    from . import install
    if args.command == 'setup':
        return install.setup(args.port, idle, not args.no_admin, args.at_logon, args.agent, not args.keep_builtin)
    if args.command == 'uninstall':
        return install.uninstall()
    if args.command == 'status':
        return install.status()
    if args.command == 'config':
        print(json.dumps(client_config(), indent=2))
        return 0
    if args.command == 'install-task':
        return install.install_task(args.port, idle, args.user, args.at_logon, args.result)
    if args.command == 'uninstall-task':
        return install.uninstall_task(args.result)
    from . import win32
    if args.elevate and not win32.is_admin():
        _relaunch_elevated(argv)
        return 0
    if args.http or args.elevate:
        serve_http(args.port, _token(args.token), args.idle_timeout or 0)
    else:
        from .bridge import run_stdio
        run_stdio(local=args.local)
    return 0
