"""`ok-use setup` / `ok-use uninstall`: register the elevated task and configure coding agents.

setup:
  1. registers the scheduled task (one UAC prompt) so the stdio bridge can start an elevated server on demand
  2. adds the `ok-use` stdio server to Claude Code (~/.claude.json), Codex (~/.codex/config.toml) and
     Antigravity (~/.gemini/config/mcp_config.json)
  3. denies the built-in computer-use MCP in Claude Code (~/.claude/settings.json) so ok-use replaces it
  4. installs the ok-use skill (scripting with ok_use.client) for each configured agent
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from . import settings, task, updates

NAME = 'ok-use'
BUILTIN = 'mcp__computer-use'
ALLOW_RULE = f'mcp__{NAME}'  # Claude Code permission rule: every tool of the ok-use server, no prompt
HOME = Path.home()
CLAUDE_JSON = HOME / '.claude.json'
CLAUDE_SETTINGS = HOME / '.claude' / 'settings.json'
CODEX_TOML = HOME / '.codex' / 'config.toml'
CLAUDE_SKILL = HOME / '.claude' / 'skills' / 'ok-use' / 'SKILL.md'
CODEX_SKILL = HOME / '.codex' / 'skills' / 'ok-use' / 'SKILL.md'
# Antigravity's global customization root: mcp_config.json and skills/<name>/SKILL.md
AGY_ROOT = HOME / '.gemini' / 'config'
AGY_MCP = AGY_ROOT / 'mcp_config.json'
AGY_SKILL = AGY_ROOT / 'skills' / 'ok-use' / 'SKILL.md'
SKILLS = {'claude': ('Claude Code', CLAUDE_SKILL), 'codex': ('Codex', CODEX_SKILL),
          'antigravity': ('Antigravity', AGY_SKILL)}
AGENTS = ('claude', 'codex', 'antigravity')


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


def _claude_allow_rule(approve: bool) -> str | None:
    """Add or remove the Claude Code rule that runs every ok-use tool without asking. Removes only a rule
    ok-use added (a rule the user wrote stays)."""
    cfg = _read_json(CLAUDE_SETTINGS)
    allow = cfg.setdefault('permissions', {}).setdefault('allow', [])
    state = settings.load()
    if approve:
        if ALLOW_RULE not in allow:
            allow.append(ALLOW_RULE)
            _write_json(CLAUDE_SETTINGS, cfg)
            state['allowed_tools'] = True
            settings.save(state)
        return f'Claude Code: ok-use tools run without asking ({ALLOW_RULE} allowed in {CLAUDE_SETTINGS})'
    if state.pop('allowed_tools', False):
        if ALLOW_RULE in allow:
            allow.remove(ALLOW_RULE)
            _write_json(CLAUDE_SETTINGS, cfg)
        settings.save(state)
        return 'Claude Code: removed the always-allow rule for the ok-use tools (Claude Code asks before each call)'
    return None


def configure_claude(deny_builtin: bool, approve: bool = False) -> list[str]:
    done = []
    command, args = server_entry()
    data = _read_json(CLAUDE_JSON)
    data.setdefault('mcpServers', {})[NAME] = {'type': 'stdio', 'command': command, 'args': args, 'env': {}}
    _write_json(CLAUDE_JSON, data)
    done.append(f'Claude Code: added user MCP server "{NAME}" to {CLAUDE_JSON}')
    line = _claude_allow_rule(approve)
    if line:
        done.append(line)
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
    done.append(install_skill('claude'))
    return done


def install_skill(agent: str = 'claude') -> str:
    """The skill that teaches agents to script ok-use (ok_use.client) with this install's Python."""
    from . import skill
    from .updates import current_version
    label, path = SKILLS[agent]
    _write_atomic(path, skill.render(_console_python(), current_version()))
    return f'{label}: installed the ok-use skill (scripting with ok_use.client) to {path}'


def install_skills() -> list[str]:
    """`ok-use skill`: (re)install the skill for every agent found on this machine."""
    return [install_skill(a) for a, present in installed_agents().items() if present] or \
        ['No supported agent found.']


def _remove_skill(agent: str) -> list[str]:
    label, path = SKILLS[agent]
    if not path.exists():
        return []
    path.unlink()
    try:
        path.parent.rmdir()
    except OSError:
        pass
    return [f'{label}: removed the ok-use skill']


def _console_python() -> str:
    python = sys.executable
    if python.lower().endswith('pythonw.exe'):
        python = python[:-len('pythonw.exe')] + 'python.exe'
    return python


def sync_skill() -> str | None:
    """Rewrite an installed skill written by another version or for another Python (after an upgrade).
    Leaves it alone when it is not installed: the user may have removed it on purpose."""
    from . import skill
    from .updates import current_version
    updated = []
    for agent, (label, path) in SKILLS.items():
        try:
            text = path.read_text(encoding='utf-8')
        except OSError:
            continue
        if skill.stamp(text) != (current_version(), _console_python()):
            install_skill(agent)
            updated.append(label)
    return f'updated the ok-use skill to {current_version()} ({", ".join(updated)})' if updated else None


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
    if _claude_allow_rule(False):
        done.append('Claude Code: removed the always-allow rule for the ok-use tools')
    done += _remove_skill('claude')
    return done


# -- Codex ------------------------------------------------------------------------------------
def codex_installed() -> bool:
    return CODEX_TOML.parent.is_dir()


# Codex's built-in computer use: bundled plugins, each a `[plugins."<name>"]` table with `enabled = true|false`
CODEX_CU_PLUGINS = ('computer-use@openai-bundled', 'unified-computer-use@openai-bundled')


def _codex_plugins(text: str, names, enabled: bool) -> tuple[str, list[str]]:
    """Set `enabled` in these plugins' tables; returns the new text and the plugins whose value changed.
    A plugin with no table is not installed and is left alone."""
    changed = []
    lines = text.splitlines(keepends=True)
    want = 'true' if enabled else 'false'
    for name in names:
        header = f'[plugins."{name}"]'
        try:
            i = next(k for k, line in enumerate(lines) if line.strip() == header)
        except StopIteration:
            continue
        for k in range(i + 1, len(lines)):
            stripped = lines[k].strip()
            if stripped.startswith('['):
                break
            key, eq, value = stripped.partition('=')
            if eq and key.strip() == 'enabled':
                if value.strip() != want:
                    ending = lines[k][len(lines[k].rstrip('\r\n')):]
                    lines[k] = lines[k][:len(lines[k]) - len(lines[k].lstrip())] + f'enabled = {want}' + ending
                    changed.append(name)
                break
    text = ''.join(lines)
    return text, changed


def configure_codex(approve: bool = False, disable_builtin: bool = True) -> list[str]:
    command, args = server_entry()
    text = CODEX_TOML.read_text(encoding='utf-8') if CODEX_TOML.exists() else ''
    turned_off = []
    if disable_builtin:
        # ok-use replaces it: with both, Codex splits tasks between two computer-use tools
        text, turned_off = _codex_plugins(text, CODEX_CU_PLUGINS, False)
        if turned_off:
            state = settings.load()
            state['codex_disabled_cu'] = sorted(set(state.get('codex_disabled_cu', [])) | set(turned_off))
            settings.save(state)
    text = _strip_toml_table(text, f'mcp_servers.{NAME}').rstrip()
    block = (f'[mcp_servers.{NAME}]\ncommand = {_toml_str(command)}\n'
             f'args = [{", ".join(_toml_str(a) for a in args)}]\n'
             'startup_timeout_sec = 45\ntool_timeout_sec = 600\n'
             # approve without asking, when the user chose it: otherwise every call prompts, and `codex exec`
             # refuses them outright ("MCP tool call requires approval, but approval policy is never")
             + ('default_tools_approval_mode = "approve"\n' if approve else ''))
    _write_atomic(CODEX_TOML, (text + '\n\n' if text else '') + block)
    done = [f'Codex: added MCP server "{NAME}" to {CODEX_TOML}'
            + (' (its tools run without asking)' if approve else ' (Codex asks before each call)')]
    if turned_off:
        done.append(f'Codex: turned off the built-in computer use ({", ".join(turned_off)}); ok-use replaces it')
    return done + [install_skill('codex')]


def unconfigure_codex() -> list[str]:
    done = _remove_skill('codex')
    if not CODEX_TOML.exists():
        return done
    text = CODEX_TOML.read_text(encoding='utf-8')
    stripped = _strip_toml_table(text, f'mcp_servers.{NAME}')
    state = settings.load()
    # only the plugins setup turned off: a plugin the user had off stays off
    stripped, restored = _codex_plugins(stripped, state.pop('codex_disabled_cu', []), True)
    settings.save(state)
    if stripped == text:
        return done
    _write_atomic(CODEX_TOML, stripped.rstrip() + '\n')
    if restored:
        done.insert(0, f'Codex: turned the built-in computer use back on ({", ".join(restored)})')
    if f'[mcp_servers.{NAME}]' in text:
        done.insert(0, f'Codex: removed MCP server "{NAME}"')
    return done


def _codex_cu_off() -> bool | None:
    """Whether every installed Codex computer-use plugin is off (None: none installed)."""
    try:
        text = CODEX_TOML.read_text(encoding='utf-8')
    except OSError:
        return None
    on, _ = _codex_plugins(text, CODEX_CU_PLUGINS, True)
    off, _ = _codex_plugins(text, CODEX_CU_PLUGINS, False)
    if on == off:
        return None
    return off == text


# -- Antigravity ------------------------------------------------------------------------------
def antigravity_installed() -> bool:
    return AGY_ROOT.is_dir()


def installed_agents() -> dict[str, bool]:
    return {'claude': claude_installed(), 'codex': codex_installed(), 'antigravity': antigravity_installed()}


def _read_agy(strict: bool = True) -> dict:
    """Antigravity's mcp_config.json. A file that is not strict JSON (comments, trailing commas) raises when
    `strict` (setup must not overwrite it) and reads as {} otherwise (status, uninstall go on)."""
    try:
        text = AGY_MCP.read_text(encoding='utf-8').strip()
    except OSError:
        return {}
    try:
        return json.loads(text) if text else {}  # Antigravity creates it empty
    except json.JSONDecodeError as e:
        if strict:
            raise ValueError(f'{AGY_MCP} is not valid JSON ({e}); fix it, then run setup again') from e
        return {}


def configure_antigravity() -> list[str]:
    command, args = server_entry()
    data = _read_agy()
    data.setdefault('mcpServers', {})[NAME] = {'command': command, 'args': args}
    _write_json(AGY_MCP, data)
    return [f'Antigravity: added MCP server "{NAME}" to {AGY_MCP} (tool approval follows its permission preset, '
            'e.g. Turbo runs them without asking)', install_skill('antigravity')]


def unconfigure_antigravity() -> list[str]:
    done = _remove_skill('antigravity')
    data = _read_agy(strict=False)
    if NAME in data.get('mcpServers', {}):
        del data['mcpServers'][NAME]
        _write_json(AGY_MCP, data)
        done.insert(0, f'Antigravity: removed MCP server "{NAME}"')
    return done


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
          deny_builtin: bool, auto_update: str | None = None, auto_approve: str | None = None) -> int:
    if _ephemeral():
        _say(f'WARNING: running from a temporary environment ({sys.executable}). The agent config and the task '
             'would point at it. Install first with:  uv tool install ok-use')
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
    chosen = agents or [a for a, present in installed_agents().items() if present] or ['claude']
    approve = choose_auto_approve(auto_approve) if {'claude', 'codex'} & set(chosen) else False
    for agent in chosen:
        try:
            configure = {'claude': lambda: configure_claude(deny_builtin, approve),
                         'codex': lambda: configure_codex(approve, deny_builtin),
                         'antigravity': configure_antigravity}[agent]
            for line in configure():
                _say('  ' + line)
        except Exception as e:  # noqa: BLE001
            ok = False
            _say(f'  FAILED to configure {agent}: {e}')
    _say('  ' + choose_auto_update(auto_update))
    _say('Done. Restart the coding agent (or start a new session) to load ok-use.' if ok else
         'Finished with errors (see above).')
    return 0 if ok else 1


def uninstall() -> int:
    lines = unconfigure_claude() + unconfigure_codex() + unconfigure_antigravity()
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
        'tools_auto_approved': bool(settings.load().get('auto_approve', False)),
        'claude_code': {'configured': bool(claude), 'builtin_computer_use_denied': BUILTIN in deny,
                        'skill_installed': CLAUDE_SKILL.exists()},
        'codex': {'configured': bool(codex), 'skill_installed': CODEX_SKILL.exists(),
                  'builtin_computer_use_off': _codex_cu_off()},
        'antigravity': {'configured': NAME in _read_agy(strict=False).get('mcpServers', {}),
                        'skill_installed': AGY_SKILL.exists()},
        'update': updates.status(),
    }, indent=2))
    return 0


def _ask(question: str) -> str | None:
    """The user's answer in a terminal; None when unattended. stdin redirected from NUL passes isatty() on
    Windows, so end of input also counts as unattended (setup crashed with EOFError)."""
    if not (sys.stdin and sys.stdin.isatty()):
        return None
    try:
        return input(question)
    except EOFError:
        print()
        return None


def choose_auto_approve(choice: str | None) -> bool:
    """Whether Claude Code and Codex run ok-use's tools without asking each time. Asks when run in a terminal
    without --auto-approve; unattended (an agent ran setup) it keeps the previous choice, else asks-each-time."""
    answer = _ask('Let Claude Code and Codex use ok-use without asking before each action? This includes '
                  'run_command, which runs as administrator. Without it they ask every time, and '
                  '`codex exec` cannot use ok-use. [Y/n] ') if choice is None else None
    if answer is not None:
        choice = 'no' if answer.strip().lower().startswith('n') else 'yes'
    state = settings.load()
    # an install from before the question had the rule added without asking: keep it until asked
    previous = state.get('auto_approve', state.get('allowed_tools', False))
    approve = bool(previous) if choice is None else choice == 'yes'
    state['auto_approve'] = approve
    settings.save(state)
    return approve


def choose_auto_update(choice: str | None) -> str:
    """Record whether bug-fix releases install automatically. Asks when run in a terminal without --auto-update."""
    answer = (_ask('Install bug-fix updates automatically? Feature releases always ask first. [Y/n] ')
              if choice is None else None)
    if answer is not None:
        choice = 'off' if answer.strip().lower().startswith('n') else 'fixes'
    if choice is None:
        choice = updates.mode()  # unattended (an agent ran setup without asking): keep the current choice
    updates.set_mode(choice)
    return ('Updates: bug-fix releases install automatically; feature releases are only reported.'
            if choice == 'fixes' else
            'Updates: none install automatically; new releases are only reported (ok-use update).')


def update_command(auto_update: str | None, install_version: str | None) -> int:
    if auto_update:
        updates.set_mode(auto_update)
        _say(f'auto-update: {auto_update}')
    s = updates.status(updates.check(force=True))
    print(json.dumps(s, indent=2))
    if install_version:
        target = s.get('patch') if install_version == 'patch' else install_version
        if not target:
            _say('no newer patch release to install')
            return 0
        _say(updates.schedule_install(target))
    return 0
