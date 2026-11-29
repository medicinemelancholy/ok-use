"""`ok-use setup` / `ok-use uninstall`: register the elevated task and configure coding agents.

setup:
  1. registers the scheduled task (one UAC prompt) so the stdio bridge can start an elevated server on demand
  2. adds the `ok-use` stdio server to Claude Code (~/.claude.json) and Codex (~/.codex/config.toml)
  3. denies the built-in computer-use MCP in Claude Code (~/.claude/settings.json) so ok-use replaces it
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from . import settings, task

NAME = 'ok-use'
BUILTIN = 'mcp__computer-use'
HOME = Path.home()
CLAUDE_JSON = HOME / '.claude.json'
CLAUDE_SETTINGS = HOME / '.claude' / 'settings.json'
CODEX_TOML = HOME / '.codex' / 'config.toml'


def _say(*parts):
    print(*parts, flush=True)


def server_entry() -> tuple[str, list[str]]:
    return sys.executable, ['-m', 'ok_use']


def _ephemeral() -> bool:
    p = sys.executable.lower()
    return '\\uv\\cache\\' in p or 'archive-v0' in p or '\\temp\\' in p


# -- json / toml files ------------------------------------------------------------------------
def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}


def _write_atomic(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + '.', suffix='.tmp')
    with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)
    os.replace(tmp, path)


def _write_json(path: Path, data: dict):
    _write_atomic(path, json.dumps(data, indent=2, ensure_ascii=False) + '\n')


def _toml_str(s: str) -> str:
    return "'" + s + "'" if "'" not in s and '\n' not in s else json.dumps(s)


def _strip_toml_table(text: str, table: str) -> str:
    """Remove [table] and its sub-tables ([table.env], ...) from a TOML document."""
    heads = {f'[{table}]', f'[{table.split(".", 1)[0]}."{table.split(".", 1)[1]}"]'}
    out, skipping = [], False
    for line in text.splitlines(keepends=True):
        s = line.strip()
        if s.startswith('['):
            name = s.split(']')[0] + ']'
            skipping = name in heads or any(name.startswith(h[:-1] + '.') for h in heads)
        if not skipping:
            out.append(line)
    return ''.join(out)


# -- Claude Code ------------------------------------------------------------------------------
def claude_installed() -> bool:
    return CLAUDE_JSON.exists() or (HOME / '.claude').is_dir()


def configure_claude(deny_builtin: bool) -> list[str]:
    done = []
    command, args = server_entry()
    data = _read_json(CLAUDE_JSON)
    data.setdefault('mcpServers', {})[NAME] = {'type': 'stdio', 'command': command, 'args': args, 'env': {}}
    _write_json(CLAUDE_JSON, data)
    done.append(f'Claude Code: added user MCP server "{NAME}" to {CLAUDE_JSON}')
    if deny_builtin:
        cfg = _read_json(CLAUDE_SETTINGS)
        deny = cfg.setdefault('permissions', {}).setdefault('deny', [])
        if BUILTIN not in deny:
            deny.append(BUILTIN)
            _write_json(CLAUDE_SETTINGS, cfg)
            state = settings.load()
            state['denied_builtin'] = True
            settings.save(state)
        done.append(f'Claude Code: denied the built-in computer-use tools ({BUILTIN}) in {CLAUDE_SETTINGS}')
    return done


def unconfigure_claude() -> list[str]:
    done = []
    data = _read_json(CLAUDE_JSON)
    if NAME in data.get('mcpServers', {}):
        del data['mcpServers'][NAME]
        _write_json(CLAUDE_JSON, data)
        done.append(f'Claude Code: removed MCP server "{NAME}"')
    state = settings.load()
    if state.pop('denied_builtin', False):
        cfg = _read_json(CLAUDE_SETTINGS)
        deny = cfg.get('permissions', {}).get('deny', [])
        if BUILTIN in deny:
            deny.remove(BUILTIN)
            _write_json(CLAUDE_SETTINGS, cfg)
            done.append('Claude Code: re-allowed the built-in computer-use tools')
        settings.save(state)
    return done


# -- Codex ------------------------------------------------------------------------------------
def codex_installed() -> bool:
    return CODEX_TOML.parent.is_dir()


def configure_codex() -> list[str]:
    command, args = server_entry()
    text = CODEX_TOML.read_text(encoding='utf-8') if CODEX_TOML.exists() else ''
    text = _strip_toml_table(text, f'mcp_servers.{NAME}').rstrip()
    block = (f'[mcp_servers.{NAME}]\ncommand = {_toml_str(command)}\n'
             f'args = [{", ".join(_toml_str(a) for a in args)}]\n'
             'startup_timeout_sec = 45\ntool_timeout_sec = 600\n')
    _write_atomic(CODEX_TOML, (text + '\n\n' if text else '') + block)
    return [f'Codex: added MCP server "{NAME}" to {CODEX_TOML}']


def unconfigure_codex() -> list[str]:
    if not CODEX_TOML.exists():
        return []
    text = CODEX_TOML.read_text(encoding='utf-8')
    stripped = _strip_toml_table(text, f'mcp_servers.{NAME}')
    if stripped == text:
        return []
    _write_atomic(CODEX_TOML, stripped.rstrip() + '\n')
    return [f'Codex: removed MCP server "{NAME}"']


# -- the elevated part ------------------------------------------------------------------------
def _elevated(args: list[str]) -> tuple[bool, str]:
    """Run `ok-use <args>` as administrator and return (ok, message) from its result file."""
    from . import win32
    fd, result = tempfile.mkstemp(suffix='.json')
    os.close(fd)
    try:
        if win32.is_admin():
            code = subprocess.run([sys.executable, '-m', 'ok_use', *args, '--result', result]).returncode
        else:
            params = subprocess.list2cmdline(['-m', 'ok_use', *args, '--result', result])
            code = win32.run_elevated(sys.executable, params, str(HOME))
        try:
            data = json.loads(Path(result).read_text(encoding='utf-8'))
            return bool(data['ok']), data['message']
        except (OSError, ValueError, KeyError):
            return False, f'the elevated step exited with code {code} and no result'
    except Exception as e:  # noqa: BLE001
        return False, str(e)
    finally:
        try:
            os.unlink(result)
        except OSError:
            pass


def write_result(path: str | None, ok: bool, message: str):
    if path:
        Path(path).write_text(json.dumps({'ok': ok, 'message': message}), encoding='utf-8')
    else:
        _say(message)


def install_task(port: int, idle_timeout: int, user: str | None, at_logon: bool, result: str | None) -> int:
    try:
        task.create(port, idle_timeout, user, at_logon)
    except Exception as e:  # noqa: BLE001
        write_result(result, False, f'{e}\n(Registering the task needs administrator rights.)')
        return 1
    when = 'at logon and on demand' if at_logon else 'on demand'
    write_result(result, True, f'Registered scheduled task "{task.TASK_NAME}": starts the server elevated {when}.')
    return 0


def uninstall_task(result: str | None) -> int:
    ok = task.delete()
    write_result(result, ok, f'Removed scheduled task "{task.TASK_NAME}".' if ok
                 else f'Scheduled task "{task.TASK_NAME}" was not removed (not installed?).')
    return 0 if ok else 1


# -- commands ---------------------------------------------------------------------------------
def setup(port: int, idle_timeout: int, admin: bool, at_logon: bool, agents: list[str] | None,
          deny_builtin: bool) -> int:
    if _ephemeral():
        _say(f'WARNING: running from a temporary environment ({sys.executable}). The agent config and the task '
             'would point at it. Install first with:  uv tool install git+https://github.com/ok-oldking/ok-use')
    ok = True
    if admin:
        _say('Registering the elevated task: approve the UAC prompt (one time)...')
        args = ['install-task', '--port', str(port), '--idle-timeout', str(idle_timeout), '--user', task.current_user()]
        if at_logon:
            args.append('--at-logon')
        task_ok, msg = _elevated(args)
        _say(('  ' if task_ok else '  FAILED: ') + msg)
        if not task_ok:
            ok = False
            _say('  ok-use will still work, without admin rights. Re-run `ok-use setup` to retry.')
    found = {'claude': claude_installed(), 'codex': codex_installed()}
    chosen = agents or [a for a, present in found.items() if present] or ['claude']
    for agent in chosen:
        try:
            for line in (configure_claude(deny_builtin) if agent == 'claude' else configure_codex()):
                _say('  ' + line)
        except Exception as e:  # noqa: BLE001
            ok = False
            _say(f'  FAILED to configure {agent}: {e}')
    _say('Done. Restart the coding agent (or start a new session) to load ok-use.' if ok else
         'Finished with errors (see above).')
    return 0 if ok else 1


def uninstall() -> int:
    lines = unconfigure_claude() + unconfigure_codex()
    if task.exists():
        _say('Removing the elevated task: approve the UAC prompt...')
        ok, msg = _elevated(['uninstall-task'])
        lines.append(msg)
    try:
        from .server import _state_path
        _state_path().unlink()
    except OSError:
        pass
    for line in lines or ['Nothing to remove.']:
        _say('  ' + line)
    _say('To remove the program itself:  uv tool uninstall ok-use')
    return 0


def status() -> int:
    from . import win32
    from .bridge import live_server
    info = live_server()
    claude = _read_json(CLAUDE_JSON).get('mcpServers', {}).get(NAME)
    deny = _read_json(CLAUDE_SETTINGS).get('permissions', {}).get('deny', [])
    codex = CODEX_TOML.exists() and f'[mcp_servers.{NAME}]' in CODEX_TOML.read_text(encoding='utf-8')
    print(json.dumps({
        'python': sys.executable,
        'this_process_elevated': win32.is_admin(),
        'task_installed': task.exists(),
        'server': info and {k: info[k] for k in ('url', 'pid', 'elevated')},
        'claude_code': {'configured': bool(claude), 'builtin_computer_use_denied': BUILTIN in deny},
        'codex': {'configured': bool(codex)},
    }, indent=2))
    return 0
