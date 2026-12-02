"""stdio <-> elevated HTTP bridge.

The agent launches `ok-use` over stdio as with any MCP server. When the scheduled task is installed and
this process is not elevated, the bridge starts the elevated HTTP server through the task (no UAC
prompt), then relays each JSON-RPC message to it with the bearer token. The server is stateless, so if
it has exited (idle timeout) or crashed, the bridge starts it again and resends the message.
"""
from __future__ import annotations

import json
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

START_TIMEOUT = 30.0


def _log(*parts):
    print('[ok-use bridge]', *parts, file=sys.stderr, flush=True)


def live_server() -> dict | None:
    """The connection record of a running server, if its process and port are alive."""
    from .server import _state_path
    try:
        info = json.loads(_state_path().read_text(encoding='utf-8'))
        import psutil
        if not psutil.pid_exists(int(info['pid'])):
            return None
        parts = urlsplit(info['url'])
        with socket.create_connection((parts.hostname, parts.port), timeout=1):
            return info
    except (OSError, ValueError, KeyError, TypeError):
        return None


def stop_server(timeout: float = 15) -> tuple[bool, str]:
    """Ask the running HTTP server to exit (`ok-use stop`), e.g. before `uv tool install --force`: Windows
    keeps a running Python environment's files locked, and uv then leaves the tool half-removed."""
    import urllib.request
    import psutil
    info = live_server()
    if not info:
        return True, 'no ok-use server is running'
    parts = urlsplit(info['url'])
    req = urllib.request.Request(f'{parts.scheme}://{parts.netloc}/shutdown', data=b'', method='POST',
                                 headers={'Authorization': f'Bearer {info["token"]}'})
    try:
        urllib.request.urlopen(req, timeout=5).read()
    except Exception as e:  # noqa: BLE001
        return False, (f'the server (pid {info["pid"]}) did not accept the stop request ({e}); a server from an older '
                'version has no stop command: it exits after 30 minutes without requests')
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and psutil.pid_exists(int(info['pid'])):
        time.sleep(0.2)
    if psutil.pid_exists(int(info['pid'])):
        return False, f'asked the server (pid {info["pid"]}) to stop; it is still running'
    return True, f'stopped the ok-use server (pid {info["pid"]})'


def env_processes(env: str | None = None) -> list:
    """Processes running from ok-use's environment, other than this one and its ancestors: agents' stdio
    bridges, scripts using ok_use.client, the Playwright driver. A venv's Scripts\\python.exe is a launcher
    that starts the base interpreter, so the child is matched by its command line, not its exe."""
    import os
    import psutil
    root = os.path.normcase(os.path.abspath(env or sys.prefix)).rstrip('\\/') + os.sep
    me = psutil.Process()
    skip = {me.pid} | {p.pid for p in me.parents()}

    def inside(path: str | None) -> bool:
        return bool(path) and os.path.normcase(os.path.abspath(path)).startswith(root)

    found = []
    for p in psutil.process_iter(['pid', 'exe', 'cmdline']):
        if p.info['pid'] in skip:
            continue
        cmd = p.info['cmdline'] or []
        if inside(p.info['exe']) or (cmd and inside(cmd[0])):
            found.append(p)
    return found


def stop_all(timeout: float = 15, env: str | None = None) -> tuple[bool, list[str]]:
    """`ok-use stop`: the server, then every other process running from ok-use's environment. Windows keeps a
    running environment's files locked, so `uv tool install --force` fails with "Access is denied" while any
    agent's bridge is alive, and leaves the tool half-removed (ok-use.exe deleted)."""
    import psutil
    ok, msg = stop_server(timeout)
    lines = [msg]
    if env is None and sys.prefix == sys.base_prefix:
        return ok, lines  # not a virtual environment: its interpreter is shared with unrelated programs
    procs = env_processes(env)
    if not procs:
        return ok, lines
    for p in procs:
        try:
            p.terminate()
        except psutil.NoSuchProcess:
            pass
        except psutil.AccessDenied:
            pass  # reported below if it survives
    gone, alive = psutil.wait_procs(procs, timeout=5)
    for p in alive:
        try:
            p.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    gone2, alive = psutil.wait_procs(alive, timeout=3)
    stopped = len(gone) + len(gone2)
    if stopped:
        lines.append(f'stopped {stopped} other ok-use process(es) (agents\' bridges, scripts); agents using '
                     'ok-use reconnect when restarted')
    for p in alive:
        lines.append(f'could not stop pid {p.pid} ({_describe(p)}): end it as administrator, or close the '
                     'agent that started it')
        ok = False
    return ok, lines


def _describe(p) -> str:
    try:
        return ' '.join(p.cmdline())[:120]
    except Exception:  # noqa: BLE001
        return 'unknown'


def start_server(timeout: float = START_TIMEOUT) -> dict:
    """Start the elevated server through the scheduled task and wait for it to listen."""
    from . import task
    info = live_server()
    if info and info.get('elevated'):
        return info
    task.run()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        info = live_server()
        if info and info.get('elevated'):
            return info
        time.sleep(0.2)
    raise RuntimeError(f'the elevated server did not start within {timeout:.0f}s '
                       '(see %APPDATA%\\ok-use\\server.log)')


class Bridge:
    def __init__(self, info: dict):
        self.info = info
        self.lock = threading.Lock()
        self.out_lock = threading.Lock()
        self.protocol: str | None = None

    def _server(self, stale: dict | None = None) -> dict:
        with self.lock:
            if stale is not None and self.info is stale:
                _log('server is gone, restarting it')
                self.info = start_server()
            return self.info

    def write(self, msg):
        data = json.dumps(msg, ensure_ascii=False, separators=(',', ':')).encode('utf-8') + b'\n'
        with self.out_lock:
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()

    def error(self, msg: dict, text: str):
        if isinstance(msg, dict) and 'id' in msg and 'method' in msg:
            self.write({'jsonrpc': '2.0', 'id': msg['id'], 'error': {'code': -32603, 'message': text}})

    def _post(self, info: dict, body: bytes):
        headers = {'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream',
                   'Authorization': f'Bearer {info["token"]}'}
        if self.protocol:
            headers['MCP-Protocol-Version'] = self.protocol
        req = urllib.request.Request(info['url'], data=body, headers=headers, method='POST')
        with urllib.request.urlopen(req, timeout=None) as resp:
            return resp.headers.get('Content-Type', ''), resp.read()

    def forward(self, msg: dict, body: bytes):
        try:
            info = self._server()
            try:
                ctype, data = self._post(info, body)
            except urllib.error.URLError as e:
                # Only a refused connection is safe to resend: the server never saw the message.
                if isinstance(e, urllib.error.HTTPError) or not isinstance(e.reason, ConnectionRefusedError):
                    raise
                ctype, data = self._post(self._server(stale=info), body)
        except urllib.error.HTTPError as e:
            detail = e.read().decode('utf-8', 'replace')[:500]
            try:
                self.write(json.loads(detail))  # a JSON-RPC error from the server
            except ValueError:
                self.error(msg, f'ok-use server returned HTTP {e.code}: {detail}')
            return
        except Exception as e:  # noqa: BLE001
            _log(f'{type(e).__name__}: {e}')
            self.error(msg, f'ok-use bridge: {type(e).__name__}: {e}')
            return
        for reply in self._messages(ctype, data):
            if isinstance(reply, dict) and msg.get('method') == 'initialize':
                self.protocol = (reply.get('result') or {}).get('protocolVersion') or self.protocol
            self.write(reply)

    @staticmethod
    def _messages(ctype: str, data: bytes):
        if not data.strip():
            return []
        if 'text/event-stream' in ctype:
            out = []
            for event in data.decode('utf-8').replace('\r\n', '\n').split('\n\n'):
                payload = '\n'.join(l[5:].lstrip() for l in event.split('\n') if l.startswith('data:'))
                if payload:
                    out.append(json.loads(payload))
            return out
        return [json.loads(data)]

    def serve(self):
        for line in sys.stdin.buffer:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                self.write({'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': 'Parse error'}})
                continue
            threading.Thread(target=self.forward, args=(msg, line), daemon=True).start()


def run_stdio(local: bool = False):
    """The stdio entry point: bridge to the elevated server when possible, otherwise serve in-process."""
    from . import task, updates, win32
    # Daily update check, opted-in patch install and skill sync: never delays or blocks the agent.
    threading.Thread(target=updates.on_start, kwargs={'log': _log}, daemon=True, name='ok-use-updates').start()
    if not local and not win32.is_admin() and task.exists():
        try:
            info = start_server()
        except Exception as e:  # noqa: BLE001
            _log(f'could not start the elevated server ({e}); running without admin rights')
        else:
            _log(f'relaying to the elevated server at {info["url"]}')
            Bridge(info).serve()
            return
    from .server import build_server
    build_server().run('stdio')
