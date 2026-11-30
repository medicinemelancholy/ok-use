"""Update policy: users stay on the version they installed; bug fixes can arrive automatically if they opt in.

Releases follow semantic versioning:
  patch (1.0.0 -> 1.0.3)  bug fixes only. Installed automatically when the user chose `--auto-update fixes`.
  minor (1.0 -> 1.1)      new features or tool changes. Only reported; the user decides.
  major (1.x -> 2.0)      breaking changes. Only reported.
While the version is 0.y.z, each 0.y counts as a minor line: only 0.y.z patches install automatically.

The check runs at most once a day, in the background when an agent starts ok-use. It reads PyPI and an optional
`updates.json` in the repository, where a maintainer can mark a release as important:
    {"important": {"0.1.3": "fixes clicks landing in the wrong window"}}
Important releases add a note to get_status and inspect_window so the agent tells the user.

A patch is installed with `uv tool install --force ok-use==X.Y.Z` by a small detached PowerShell helper that waits
until no process runs from ok-use's environment (Windows locks the files of a running Python). Development
checkouts (not a uv tool install) never update themselves.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from . import settings

PYPI_URL = 'https://pypi.org/pypi/ok-use/json'
ADVISORY_URL = 'https://raw.githubusercontent.com/ok-oldking/ok-use/main/updates.json'
CHECK_INTERVAL = 24 * 3600
MODES = ('off', 'fixes')
NO_WINDOW, NEW_GROUP, BREAKAWAY = 0x08000000, 0x00000200, 0x01000000


def current_version() -> str:
    try:
        from importlib.metadata import version
        return version('ok-use')
    except Exception:  # noqa: BLE001
        return '0.0.0'


def parse(v: str) -> tuple[int, int, int] | None:
    """(major, minor, patch) of a final release; None for pre-releases, dev builds and anything odd."""
    m = re.fullmatch(r'(\d+)\.(\d+)(?:\.(\d+))?', v.strip())
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)) if m else None


def mode() -> str:
    m = settings.load().get('auto_update', 'off')
    return m if m in MODES else 'off'


def set_mode(m: str):
    if m not in MODES:
        raise ValueError(f'auto-update must be one of {MODES}')
    data = settings.load()
    data['auto_update'] = m
    settings.save(data)


# -- checking ------------------------------------------------------------------------------
def _get_json(url: str, timeout: float = 6.0):
    req = urllib.request.Request(url, headers={'User-Agent': f'ok-use/{current_version()}'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def check(force: bool = False) -> dict:
    """Latest releases and advisories, cached for a day in the settings file."""
    data = settings.load()
    cached = data.get('update_check') or {}
    if not force and cached and time.time() - cached.get('at', 0) < CHECK_INTERVAL:
        return cached
    result = {'at': time.time(), 'releases': [], 'important': {}}
    try:
        pypi = _get_json(PYPI_URL)
        result['releases'] = sorted(
            (v for v, files in pypi.get('releases', {}).items()
             if parse(v) and files and not all(f.get('yanked') for f in files)), key=parse)
    except Exception as e:  # noqa: BLE001
        result['error'] = f'PyPI: {e}'
    try:
        adv = _get_json(ADVISORY_URL)
        if isinstance(adv.get('important'), dict):
            result['important'] = {str(k): str(v) for k, v in adv['important'].items()}
    except Exception:  # noqa: BLE001  (the advisory file is optional)
        pass
    if 'error' in result and cached:
        cached = dict(cached, at=time.time(), error=result['error'])  # keep the last good answer, retry tomorrow
        result = cached
    data = settings.load()
    data['update_check'] = result
    settings.save(data)
    return result


def status(info: dict | None = None) -> dict:
    """What is available relative to the running version (no network: uses the cached check)."""
    info = info if info is not None else (settings.load().get('update_check') or {})
    cur = current_version()
    cv = parse(cur)
    out = {'current': cur, 'auto_update': mode()}
    if not cv or not info.get('releases'):
        return out
    newer = [v for v in info['releases'] if parse(v) > cv]
    patch = [v for v in newer if parse(v)[:2] == cv[:2]]
    if not newer:
        out['up_to_date'] = True
        return out
    out['latest'] = newer[-1]
    if patch:
        out['patch'] = patch[-1]
    feature = [v for v in newer if parse(v)[:2] != cv[:2]]
    if feature:
        out['feature_release'] = feature[-1]
    important = {v: info.get('important', {}).get(v) for v in newer if info.get('important', {}).get(v)}
    if important:
        out['important'] = important
    pending = settings.load().get('update_pending')
    if pending:
        out['pending_install'] = pending.get('version')
    return out


def notice() -> str | None:
    """A one-line note for tool results when an important release is out and not yet installed."""
    s = status()
    if not s.get('important'):
        return None
    v, why = sorted(s['important'].items(), key=lambda kv: parse(kv[0]))[-1]
    if s.get('pending_install') == v:
        return None
    how = ('it installs automatically once no agent is using ok-use' if s.get('patch') == v and s['auto_update'] == 'fixes'
           else 'tell the user; they can run: uv tool upgrade ok-use' if s.get('patch') == v else
           f'tell the user; it is a feature release, install with: uv tool install --force ok-use=={v}')
    return f'ok-use {v} is available ({why}); {how}.'


# -- installing ----------------------------------------------------------------------------
def tool_env() -> Path | None:
    """ok-use's environment when it is a `uv tool install`, else None (a development checkout)."""
    prefix = Path(sys.prefix)
    tool_dir = os.environ.get('UV_TOOL_DIR')
    if not tool_dir:
        uv = shutil.which('uv')
        if not uv:
            return None
        try:
            tool_dir = subprocess.run([uv, 'tool', 'dir'], capture_output=True, text=True, timeout=10,
                                      creationflags=NO_WINDOW).stdout.strip()
        except Exception:  # noqa: BLE001
            return None
    try:
        return prefix if prefix.parent.resolve() == Path(tool_dir).resolve() else None
    except OSError:
        return None


def schedule_install(version: str) -> str:
    """Start a detached helper that installs `version` once nothing runs from ok-use's environment."""
    env = tool_env()
    uv = shutil.which('uv')
    if not env or not uv:
        return 'not a uv tool install (or uv not found): update it yourself'
    data = settings.load()
    pending = data.get('update_pending') or {}
    if pending.get('version') == version and _alive(pending.get('pid')):
        return f'install of {version} already waiting (helper pid {pending["pid"]})'
    from .server import _state_path
    log = _state_path().with_name('update.log')
    def q(text: str) -> str:  # a PowerShell single-quoted string
        return "'" + str(text).replace("'", "''") + "'"

    script = f'''
$ErrorActionPreference = 'Continue'
$envDir = {q(env)}
$record = {q(_state_path())}
$log = {q(log)}
"$(Get-Date -Format s) waiting to install ok-use=={version} (helper $PID)" | Out-File -Append -Encoding utf8 $log
$deadline = (Get-Date).AddHours(24)
while ((Get-Date) -lt $deadline) {{
    $busy = @(Get-Process | Where-Object {{ $_.Path -and $_.Path.StartsWith($envDir, [StringComparison]::OrdinalIgnoreCase) }})
    if (Test-Path $record) {{
        $srv = (Get-Content $record -Raw | ConvertFrom-Json).pid
        if ($srv -and (Get-Process -Id $srv -ErrorAction SilentlyContinue)) {{ $busy += $srv }}
    }}
    if ($busy.Count -eq 0) {{
        "$(Get-Date -Format s) installing" | Out-File -Append -Encoding utf8 $log
        & {q(uv)} tool install --force {q('ok-use==' + version)} 2>&1 | Out-File -Append -Encoding utf8 $log
        "$(Get-Date -Format s) exit $LASTEXITCODE" | Out-File -Append -Encoding utf8 $log
        break
    }}
    Start-Sleep -Seconds 30
}}
'''
    import base64
    encoded = base64.b64encode(script.encode('utf-16-le')).decode('ascii')
    # -EncodedCommand: Windows PowerShell 5.1 mangles double quotes inside a -Command argument
    cmd = ['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', encoded]
    # A hidden console (PowerShell does not start without one), its own process group, and out of the caller's
    # job when allowed, so it outlives the agent session that scheduled it.
    for flags in (NO_WINDOW | NEW_GROUP | BREAKAWAY, NO_WINDOW | NEW_GROUP):
        try:
            proc = subprocess.Popen(cmd, creationflags=flags, close_fds=True, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            break
        except OSError:
            continue
    data = settings.load()
    data['update_pending'] = {'version': version, 'pid': proc.pid, 'since': time.time()}
    settings.save(data)
    return f'ok-use {version} will be installed once no agent is using ok-use (log: {log})'


def _alive(pid) -> bool:
    try:
        import psutil
        return bool(pid) and psutil.pid_exists(int(pid))
    except Exception:  # noqa: BLE001
        return False


def on_start(log=None):
    """Run by the stdio bridge in a background thread: daily check, patch install if opted in, skill sync."""
    log = log or (lambda *a: None)
    try:
        from .install import sync_skill
        msg = sync_skill()
        if msg:
            log(msg)
    except Exception as e:  # noqa: BLE001
        log(f'skill sync failed: {e}')
    try:
        data = settings.load()
        pending = data.get('update_pending')
        if pending and (parse(pending.get('version', '')) or (0,)) <= (parse(current_version()) or (0,)):
            data.pop('update_pending', None)  # the install happened
            settings.save(data)
        s = status(check())
        if s.get('latest'):
            log(f'update available: {s}')
        if s.get('patch') and s['auto_update'] == 'fixes':
            log(schedule_install(s['patch']))
    except Exception as e:  # noqa: BLE001
        log(f'update check failed: {e}')
