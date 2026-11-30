"""Browser automation with Playwright (Python) over a persistent CDP connection.

The preferred way for an agent to automate a browser: write an ordinary Playwright script and run it
with this environment's Python. Scripts don't launch a fresh browser each time. They connect over the
Chrome DevTools Protocol to one long-lived browser session, so tabs, logins and page state carry over
from one script to the next:

    from ok_use.browser import session

    with session() as s:          # starts the "default" browser once, then reuses it
        s.page.goto("https://example.com")
        print(s.page.title())
    # leaving the block only disconnects; the browser and its tabs stay open

A session is a Chromium-family browser (installed Edge or Chrome, or Playwright's bundled Chromium) started with
--remote-debugging-port and its own persistent profile in %LOCALAPPDATA%\\ok-use\\browsers\\<name>.
session(cdp_url=...) attaches to any other browser that already has a debugging port open.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

ROOT = Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'ok-use' / 'browsers'
DEFAULT = 'default'

EXAMPLE = '''from ok_use.browser import session

with session() as s:                      # reuses the running "default" browser, or starts it
    page = s.page                         # the last tab; s.new_page() opens another
    page.goto("https://example.com")
    print(page.title())
    page.screenshot(path="example.png")
# the browser keeps running for the next script; `ok-use browser stop` closes it
'''


# -- environment -------------------------------------------------------------------------
def _browsers_path() -> Path:
    env = os.environ.get('PLAYWRIGHT_BROWSERS_PATH')
    if env and env != '0':
        return Path(env)
    return Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'ms-playwright'


def _python() -> Path:
    python = Path(sys.executable)
    if python.name.lower() == 'pythonw.exe':  # the logon task runs pythonw; scripts want console output
        python = python.with_name('python.exe')
    return python


def channels() -> dict[str, str]:
    """Installed branded browsers that can be used as a session's channel."""
    roots = [os.environ.get(k) for k in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA')]
    candidates = {'msedge': r'Microsoft\Edge\Application\msedge.exe',
                  'chrome': r'Google\Chrome\Application\chrome.exe',
                  'msedge-beta': r'Microsoft\Edge Beta\Application\msedge.exe',
                  'chrome-beta': r'Google\Chrome Beta\Application\chrome.exe'}
    found = {}
    for channel, rel in candidates.items():
        for root in filter(None, roots):
            exe = Path(root) / rel
            if exe.exists():
                found[channel] = str(exe)
                break
    return found


def bundled_chromium() -> str | None:
    """Playwright's own Chromium (installed with `python -m playwright install chromium`)."""
    base = _browsers_path()
    builds = sorted(base.glob('chromium-*'), key=lambda p: int(p.name.split('-')[-1]) if p.name.split('-')[-1]
                    .isdigit() else 0, reverse=True)
    for build in builds:
        for rel in ('chrome-win64/chrome.exe', 'chrome-win/chrome.exe'):
            exe = build / rel
            if exe.exists():
                return str(exe)
    return None


def playwright_env() -> dict:
    try:
        from importlib.metadata import version
        pw_version = version('playwright')
    except Exception:  # noqa: BLE001
        pw_version = None
    python = _python()
    browsers_dir = _browsers_path()
    return {
        'python': str(python),
        'playwright_version': pw_version,
        'browsers_path': str(browsers_dir),
        'installed_browsers': sorted(p.name for p in browsers_dir.iterdir() if p.is_dir() and not p.name.startswith('.'))
        if browsers_dir.is_dir() else [],
        'bundled_chromium': bundled_chromium(),
        'channels': channels(),
        'sessions': list_sessions(),
        'run': f'"{python}" path\\to\\script.py',
        'cli': {
            'start': f'"{python}" -m ok_use browser start [--name NAME] [--channel auto|msedge|chrome|chromium] '
                     '[--headless] [--url URL]',
            'status': f'"{python}" -m ok_use browser status',
            'stop': f'"{python}" -m ok_use browser stop [--name NAME]',
            'install_chromium': f'"{python}" -m playwright install chromium',
        },
        'how_to': [
            'For web tasks that do not need the user\'s own browser: write a Playwright for Python script and run '
            'it with `python` above from your shell (no MCP calls).',
            'Use `with ok_use.browser.session(name=...) as s:` to connect over CDP to a persistent browser. '
            'It is started on first use and kept running, so tabs, cookies and logins persist between scripts. '
            's.browser, s.context and s.page are ordinary Playwright objects; s.find_page(text) picks a tab by URL '
            'or title (tab order is not stable between scripts) and s.new_page(url) opens one.',
            'The user\'s own browser (their tabs, logins): do not attach Playwright to it. That needs it restarted '
            'with a remote-debugging port and the user approving the connection every time. Use the MCP tools on '
            'its window instead: element_text (page text), find_elements, element_action, or screenshot + click. '
            'Only if the user already runs a browser with --remote-debugging-port=N and asks for it: '
            'session(cdp_url="http://127.0.0.1:N").',
            'Do not call browser.close() in scripts; it would close a browser that other scripts reuse. '
            'Stop a session with `ok-use browser stop`.',
            'Session browsers run with the privileges of the script that started them; start them from your '
            'normal shell, not from an elevated one.',
            'The session browser is a normal window: ok-use window tools can screenshot or drive it too '
            '(e.g. native dialogs Playwright cannot reach).',
        ],
        'example': EXAMPLE,
    }


def install(browsers: list[str] | None = None) -> int:
    return subprocess.call([str(_python()), '-m', 'playwright', 'install', *(browsers or ['chromium'])])


# -- sessions ------------------------------------------------------------------------------
def _dir(name: str) -> Path:
    if not name or any(c in name for c in '\\/:*?"<>|') or name in ('.', '..'):
        raise ValueError(f'invalid session name {name!r}')
    return ROOT / name


def _record_path(name: str) -> Path:
    return _dir(name) / 'session.json'


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def _version_info(cdp_url: str, timeout: float = 1.0) -> dict | None:
    try:
        with urllib.request.urlopen(cdp_url.rstrip('/') + '/json/version', timeout=timeout) as r:
            return json.loads(r.read().decode('utf-8'))
    except (OSError, ValueError):
        return None


def _resolve_exe(channel: str) -> str:
    if channel in ('auto', '', None):
        found = channels()
        for preferred in ('msedge', 'chrome'):
            if preferred in found:
                return found[preferred]
        channel = 'chromium'
    if channel == 'chromium':
        exe = bundled_chromium()
        if not exe:
            raise RuntimeError('Playwright Chromium is not installed: run '
                               f'"{_python()}" -m playwright install chromium, or use channel="msedge"')
        return exe
    found = channels()
    if channel in found:
        return found[channel]
    if os.path.isfile(channel):
        return channel
    raise RuntimeError(f'browser channel {channel!r} not found; available: chromium, {", ".join(found) or "-"}')


def status(name: str = DEFAULT) -> dict | None:
    """The running session's record (cdp_url, pid, channel, ...) or None when it is not running."""
    try:
        rec = json.loads(_record_path(name).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    info = _version_info(rec.get('cdp_url', ''))
    if not info:
        return None
    rec['browser_version'] = info.get('Browser')
    rec['running'] = True
    return rec


def list_sessions() -> list[dict]:
    out = []
    if ROOT.is_dir():
        for d in sorted(ROOT.iterdir()):
            if (d / 'session.json').exists():
                rec = status(d.name)
                out.append(rec or {'name': d.name, 'running': False, 'profile': str(d / 'profile')})
    return out


def start(name: str = DEFAULT, channel: str = 'auto', headless: bool = False, port: int | None = None,
          url: str | None = None, args: list[str] | None = None, timeout: float = 20.0) -> dict:
    """Start the named session's browser (or return it when already running).

    The browser is detached from the caller, so it outlives the script or shell that started it."""
    running = status(name)
    if running:
        return running
    exe = _resolve_exe(channel)
    profile = _dir(name) / 'profile'
    profile.mkdir(parents=True, exist_ok=True)
    port = port or _free_port()
    cmd = [exe, f'--remote-debugging-port={port}', '--remote-debugging-address=127.0.0.1',
           f'--user-data-dir={profile}', '--no-first-run', '--no-default-browser-check',
           '--disable-sync', '--disable-features=Translate', *(args or [])]
    if headless:
        cmd.append('--headless=new')
    cmd.append(url or 'about:blank')
    detached = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    try:
        proc = subprocess.Popen(cmd, creationflags=detached | 0x01000000,  # CREATE_BREAKAWAY_FROM_JOB
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                close_fds=True)
    except OSError:  # the caller's job does not allow breakaway
        proc = subprocess.Popen(cmd, creationflags=detached, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    cdp_url = f'http://127.0.0.1:{port}'
    deadline = time.monotonic() + timeout
    info = None
    while time.monotonic() < deadline:
        info = _version_info(cdp_url, 0.5)
        if info:
            break
        if proc.poll() is not None:
            raise RuntimeError(f'the browser exited with code {proc.returncode}; is the profile {profile} '
                               'already open in another browser window without a debugging port?')
        time.sleep(0.2)
    if not info:
        raise RuntimeError(f'the browser did not open its debugging port {port} within {timeout:.0f}s')
    rec = {'name': name, 'channel': channel, 'exe': exe, 'pid': proc.pid, 'port': port, 'cdp_url': cdp_url,
           'ws_url': info.get('webSocketDebuggerUrl'), 'profile': str(profile), 'headless': headless,
           'started_at': time.strftime('%Y-%m-%dT%H:%M:%S')}
    _record_path(name).write_text(json.dumps(rec, indent=2), encoding='utf-8')
    rec['browser_version'] = info.get('Browser')
    rec['running'] = True
    return rec


def stop(name: str = DEFAULT, timeout: float = 5.0) -> bool:
    """Close the named session's browser (gracefully over CDP, then by killing its process tree)."""
    rec = status(name)
    if not rec:
        return False
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            # Browser.close shuts the browser down cleanly (cookies flushed); Playwright's close() would only
            # disconnect from a browser it did not launch.
            p.chromium.connect_over_cdp(rec['cdp_url']).new_browser_cdp_session().send('Browser.close')
    except Exception:  # noqa: BLE001
        pass
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and _version_info(rec['cdp_url'], 0.3):
        time.sleep(0.2)
    if _version_info(rec['cdp_url'], 0.3):
        import psutil
        try:
            root = psutil.Process(int(rec['pid']))
            for p in root.children(recursive=True) + [root]:
                p.kill()
        except psutil.Error:
            pass
    return True


def delete_profile(name: str) -> None:
    """Stop the session and remove its profile (cookies, logins, history)."""
    stop(name)
    shutil.rmtree(_dir(name), ignore_errors=True)


@dataclass
class Session:
    playwright: Any
    browser: Any
    context: Any
    page: Any
    info: dict

    def find_page(self, text: str):
        """The first open tab whose URL or title contains text (tab order is not stable between scripts)."""
        for page in self.context.pages:
            if text in page.url or text in page.title():
                self.page = page
                return page
        raise LookupError(f'no open tab matches {text!r}: {[p.url for p in self.context.pages]}')

    def new_page(self, url: str | None = None):
        page = self.context.new_page()
        if url:
            page.goto(url)
        self.page = page
        return page


@contextmanager
def session(name: str = DEFAULT, *, cdp_url: str | None = None, channel: str = 'auto',
            headless: bool = False, new_page: bool = False, url: str | None = None) -> Iterator[Session]:
    """Connect to a persistent browser over CDP (starting the named session first if needed).

    Yields a Session with .browser, .context (the profile's default context), .page (an open tab, or a new
    one with new_page=True), .find_page(text) and .new_page(url). Exiting only disconnects; the browser
    stays open."""
    from playwright.sync_api import sync_playwright

    info = {'cdp_url': cdp_url} if cdp_url else start(name, channel=channel, headless=headless)
    pw = sync_playwright().start()
    try:
        browser = pw.chromium.connect_over_cdp(info['cdp_url'])
        context = browser.contexts[0] if browser.contexts else browser.new_context()
        pages = [p for p in context.pages if not p.url.startswith(('devtools://', 'chrome-extension://', 'edge://', 'chrome://'))]
        page = context.new_page() if new_page or not pages else pages[-1]
        if url:
            page.goto(url)
        yield Session(pw, browser, context, page, info)
    finally:
        pw.stop()  # drops the connection; the browser process keeps running


def main(argv: list[str]) -> int:
    import argparse
    parser = argparse.ArgumentParser(prog='ok-use browser', description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('action', choices=['start', 'stop', 'status', 'env', 'install', 'delete'])
    parser.add_argument('--name', default=DEFAULT, help='session name (one profile and port per name)')
    parser.add_argument('--channel', default='auto',
                        help='auto (Edge, else Chrome, else bundled Chromium), msedge, chrome, chromium, or an exe path')
    parser.add_argument('--headless', action='store_true')
    parser.add_argument('--port', type=int, help='remote debugging port (default: a free port)')
    parser.add_argument('--url', help='page to open when starting')
    a = parser.parse_args(argv)
    if a.action == 'start':
        print(json.dumps(start(a.name, a.channel, a.headless, a.port, a.url), indent=2))
    elif a.action == 'stop':
        print('stopped' if stop(a.name) else f'session {a.name!r} is not running')
    elif a.action == 'status':
        print(json.dumps(list_sessions(), indent=2))
    elif a.action == 'env':
        print(json.dumps(playwright_env(), indent=2))
    elif a.action == 'install':
        return install()
    elif a.action == 'delete':
        delete_profile(a.name)
        print(f'deleted session {a.name!r} and its profile')
    return 0
