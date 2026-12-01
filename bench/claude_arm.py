"""Claude Code arms (Haiku 5.5, medium effort), run as Code-tab sessions of the Claude desktop app.

Claude Code's own computer use runs only inside the desktop app on Windows (the CLI says "Computer control is
macOS-only"), so these runs cannot be scripted like `codex exec`. The orchestrating Claude session starts each
run's session itself (start_session: cwd C:\\bench\\work, model claude-haiku-5-5, effort medium, auto mode), and
this script does everything around it:

    python claude_arm.py next   --batch main-claude            # next run not yet done: "CA T1 0", or nothing
    python claude_arm.py start  --batch main-claude CA T1 0    # arm settings, fresh app, start mark, prints the prompt
    (start the session with that prompt and wait for its turn to end)
    python claude_arm.py finish --batch main-claude            # transcript -> tokens/time, verify, teardown, CSV row
    python claude_arm.py restore                               # put ~/.claude back as it was
    python claude_arm.py rec-start|rec-stop --batch main-claude

Arms (both through ~/.claude/settings.json and ~/.claude/skills, restored afterwards):
    CA: ok-use MCP + skill, built-in computer use denied (what `ok-use setup` configures)
    CB: built-in computer use, ok-use MCP denied and its skill moved aside
Wall time runs from the end of `start` (right before the session is created, so session start-up counts, as in
Codex's wall time) to the session's last assistant message.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import run as R

CLAUDE = R.HOME / '.claude'
SETTINGS = CLAUDE / 'settings.json'
SKILL = CLAUDE / 'skills' / 'ok-use'
STATE = R.BENCH / 'state'
ORIG = STATE / 'claude-settings.orig.json'
ASIDE = STATE / 'claude-skill-aside'
CUR = STATE / 'claude-current.json'
TRANSCRIPTS = CLAUDE / 'projects' / 'C--bench-work'
ARMS = ['CA', 'CB']
TASK_IDS = ['T1', 'T2', 'T3', 'T6']
MODEL, EFFORT = 'claude-haiku-5-5', 'medium'


# ------------------------------------------------------------------ arm settings
def _settings() -> dict:
    return json.loads(SETTINGS.read_text(encoding='utf-8')) if SETTINGS.exists() else {}


def apply(arm: str):
    STATE.mkdir(parents=True, exist_ok=True)
    if not ORIG.exists():
        shutil.copy(SETTINGS, ORIG)
    s = json.loads(ORIG.read_text(encoding='utf-8'))
    perm = s.setdefault('permissions', {})
    deny = [d for d in perm.get('deny', []) if d not in ('mcp__computer-use', 'mcp__ok-use')]
    allow = [a for a in perm.get('allow', []) if a not in ('mcp__computer-use', 'mcp__ok-use')]
    if arm == 'CA':
        deny.append('mcp__computer-use')
        allow.append('mcp__ok-use')
    else:
        deny.append('mcp__ok-use')
        allow.append('mcp__computer-use')
    perm['deny'], perm['allow'] = deny, allow
    SETTINGS.write_text(json.dumps(s, indent=2), 'utf-8')
    if arm == 'CA' and ASIDE.exists() and not SKILL.exists():
        shutil.move(str(ASIDE), str(SKILL))
    if arm == 'CB' and SKILL.exists():
        shutil.rmtree(ASIDE, ignore_errors=True)
        shutil.move(str(SKILL), str(ASIDE))


def restore():
    if ORIG.exists():
        shutil.copy(ORIG, SETTINGS)
        ORIG.unlink()
    if ASIDE.exists() and not SKILL.exists():
        shutil.move(str(ASIDE), str(SKILL))


# ------------------------------------------------------------------ foreground watcher (own process)
def fgwatch(out: Path):
    stop = out.with_suffix('.stop')
    with R.ForegroundWatch() as fg:
        while not stop.exists():
            time.sleep(0.5)
    out.write_text(json.dumps({'changes': fg.changes, 'cursor_moves': fg.cursor_moves}), 'utf-8')
    stop.unlink(missing_ok=True)


class _Proc:  # stands in for a task's Popen across processes, for its teardown
    def __init__(self, pid):
        self.pid = pid

    def poll(self):
        r = subprocess.run(['tasklist', '/FI', f'PID eq {self.pid}', '/NH'], capture_output=True, text=True)
        return None if str(self.pid) in r.stdout else 0


# ------------------------------------------------------------------ batch bookkeeping
def plan(batch: str, reps: int = 5, seed: int = 7) -> list[tuple[str, str, int]]:
    rng, out = random.Random(seed), []
    for rep in range(reps):
        cells = [(a, t) for a in ARMS for t in TASK_IDS]
        rng.shuffle(cells)
        out += [(a, t, rep) for a, t in cells]
    return out


def done_ids(batch: str) -> set[str]:
    f = R.BENCH / 'runs' / batch / 'results.csv'
    if not f.exists():
        return set()
    with open(f, newline='', encoding='utf-8') as fh:
        return {r['run_id'] for r in csv.DictReader(fh)}


def rec_session(batch: str) -> Path:
    return R.REC_ROOT / batch


REC_STATE = STATE / 'claude-rec.json'


def rec_start(batch: str, seg: int = 1):
    s = rec_session(batch)
    s.mkdir(parents=True, exist_ok=True)
    name = 'screen' if seg == 1 else f'screen-{seg}'
    log = open(s / f'record-{name}.log', 'w', encoding='utf-8')
    p = subprocess.Popen([str(R.OE_PY), str(R.WGC), 'record-screen', '--session', str(s), '--name', name],
                         stdout=log, stderr=subprocess.STDOUT, cwd=str(R.OPEN_EDIT),
                         creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS)
    REC_STATE.write_text(json.dumps({'batch': batch, 'seg': seg, 'name': name, 'pid': p.pid, 'size': None}),
                         'utf-8')
    time.sleep(2)


def _alive(pid: int) -> bool:
    r = subprocess.run(['tasklist', '/FI', f'PID eq {pid}', '/NH'], capture_output=True, text=True)
    return str(pid) in r.stdout


def mark(batch: str, label: str):
    """Timeline mark, with a watchdog: a recording that has not grown since the last mark is restarted."""
    if not REC_STATE.exists():
        return
    st = json.loads(REC_STATE.read_text(encoding='utf-8'))
    s = rec_session(batch)
    f = s / f"{st['name']}.raw.ts"
    size = f.stat().st_size if f.exists() else -1
    if not _alive(st['pid']) or (st['size'] is not None and size <= st['size']):
        print(f"recording {st['name']} stalled; starting segment {st['seg'] + 1}")
        subprocess.run(['taskkill', '/F', '/T', '/PID', str(st['pid'])], capture_output=True)
        try:
            m = json.loads((s / 'session.json').read_text(encoding='utf-8'))
            m.pop('recording', None)
            (s / 'session.json').write_text(json.dumps(m, indent=2), 'utf-8')
        except (OSError, ValueError):
            pass
        rec_start(batch, st['seg'] + 1)
        st = json.loads(REC_STATE.read_text(encoding='utf-8'))
        f = s / f"{st['name']}.raw.ts"
        size = f.stat().st_size if f.exists() else -1
    st['size'] = size
    REC_STATE.write_text(json.dumps(st), 'utf-8')
    subprocess.run([str(R.OE_PY), str(R.WGC), 'mark', '--session', str(s), label], capture_output=True,
                   cwd=str(R.OPEN_EDIT))


# ------------------------------------------------------------------ start / finish
def start(batch: str, arm: str, task_id: str, rep: int):
    task = R.TASKS[task_id]
    run_id = f'{arm}-{task_id}-r{rep}'
    out_dir = R.BENCH / 'runs' / batch / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    for d in (R.WORK, R.OUT):
        d.mkdir(parents=True, exist_ok=True)
    R.register_apps()
    apply(arm)
    R.place_background()
    task.setup(rep)
    time.sleep(1.0)
    fg_file = out_dir / 'fg.json'
    fg_file.with_suffix('.stop').unlink(missing_ok=True)
    subprocess.Popen([sys.executable, __file__, 'fgwatch', str(fg_file)], cwd=str(R.BENCH),
                     creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS)
    mark(batch, f'{run_id} start')
    prompt = getattr(task, 'prompt_text', task.prompt)
    known = {p.name for p in TRANSCRIPTS.glob('*.jsonl')} if TRANSCRIPTS.exists() else set()
    CUR.write_text(json.dumps({'batch': batch, 'arm': arm, 'task': task_id, 'rep': rep, 'run_id': run_id,
                               'out_dir': str(out_dir), 'known': sorted(known),
                               'proc': getattr(getattr(task, 'proc', None), 'pid', None),
                               't0': time.time()}), 'utf-8')
    (out_dir / 'prompt.txt').write_text(prompt, 'utf-8')
    task_file = R.WORK / 'task.txt'
    task_file.unlink(missing_ok=True)
    if '@' in prompt:
        # the desktop app turns every "@" in a new session's prompt into a full-width "＠" (so it is not an
        # @-mention); the exact text goes in a file and the prompt points to it (the same for both arms)
        task_file.write_text(prompt, 'utf-8')
        prompt = f'Your task is in the file {task_file} (UTF-8). Read it and do exactly what it says.'
    (out_dir / 'session-prompt.txt').write_text(prompt, 'utf-8')
    print(prompt)


def _ts(s: str) -> float:
    return datetime.fromisoformat(s.replace('Z', '+00:00')).timestamp()


def parse_transcript(path: Path) -> dict:
    usage, seen, calls, images, answer, first, last = {}, set(), {}, 0, '', None, None
    for line in path.read_text(encoding='utf-8').splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get('isSidechain'):
            continue
        t = e.get('timestamp')
        m = e.get('message') or {}
        if e.get('type') == 'user' and first is None and t:
            first = _ts(t)
        content = m.get('content') if isinstance(m.get('content'), list) else []
        if e.get('type') == 'assistant':
            if t:
                last = _ts(t)
            mid = m.get('id')
            if mid and mid not in seen and m.get('usage'):
                seen.add(mid)
                u = m['usage']
                for k in ('input_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens', 'output_tokens'):
                    usage[k] = usage.get(k, 0) + (u.get(k) or 0)
            for c in content:
                if c.get('type') == 'tool_use':
                    calls[c['name']] = calls.get(c['name'], 0) + 1
                if c.get('type') == 'text' and c.get('text', '').strip():
                    answer = c['text']
        for c in content:
            if c.get('type') == 'tool_result' and isinstance(c.get('content'), list):
                images += sum(1 for x in c['content'] if isinstance(x, dict) and x.get('type') == 'image')
    inp = usage.get('input_tokens', 0) + usage.get('cache_read_input_tokens', 0) + usage.get(
        'cache_creation_input_tokens', 0)
    return {'model_calls': len(seen), 'calls': calls, 'images': images, 'answer': answer, 'first': first,
            'last': last, 'input_tokens': inp, 'cached_input_tokens': usage.get('cache_read_input_tokens', 0),
            'uncached_input_tokens': inp - usage.get('cache_read_input_tokens', 0),
            'cache_write_tokens': usage.get('cache_creation_input_tokens', 0),
            'output_tokens': usage.get('output_tokens', 0), 'total_tokens': inp + usage.get('output_tokens', 0)}


def finish(batch: str):
    cur = json.loads(CUR.read_text(encoding='utf-8'))
    out_dir = Path(cur['out_dir'])
    task = R.TASKS[cur['task']]
    fresh = [p for p in TRANSCRIPTS.glob('*.jsonl') if p.name not in set(cur['known'])
             and p.stat().st_mtime > cur['t0']] if TRANSCRIPTS.exists() else []
    if not fresh:
        raise SystemExit(f'no new transcript in {TRANSCRIPTS}')
    tp = max(fresh, key=lambda p: p.stat().st_mtime)
    shutil.copy(tp, out_dir / 'transcript.jsonl')
    tr = parse_transcript(tp)
    fg_file = out_dir / 'fg.json'
    fg_file.with_suffix('.stop').write_text('', 'utf-8')
    for _ in range(40):
        if fg_file.exists():
            break
        time.sleep(0.25)
    fg = json.loads(fg_file.read_text(encoding='utf-8')) if fg_file.exists() else {'changes': [], 'cursor_moves': None}
    mark(batch, f"{cur['run_id']} end")
    ver = task.verify(tr['answer'])
    if cur.get('proc'):
        task.proc = _Proc(cur['proc'])
    task.teardown()
    # from the session's first transcript entry: the orchestrator's own delay in creating the session is not
    # the agent's time (Codex's wall time does include its ~8-10 s process start-up; startup_s is kept apart)
    wall = (tr['last'] or time.time()) - (tr['first'] or cur['t0'])
    row = {
        'run_id': cur['run_id'], 'arm': cur['arm'], 'task': cur['task'], 'rep': cur['rep'],
        'success': ver['success'], 'score': ver.get('score'), 'model_calls': tr['model_calls'],
        'wall_s': round(wall, 2), 'timed_out': False,
        'input_tokens': tr['input_tokens'], 'cached_input_tokens': tr['cached_input_tokens'],
        'uncached_input_tokens': tr['uncached_input_tokens'], 'output_tokens': tr['output_tokens'],
        'reasoning_tokens': None, 'total_tokens': tr['total_tokens'],
        'cache_write_tokens': tr['cache_write_tokens'],
        'tool_calls': sum(tr['calls'].values()), 'images': tr['images'], 'fg_changes': len(fg['changes']),
        'cursor_moves': fg['cursor_moves'], 'ok_use_version': R.ok_use_version(), 'thread_id': tp.stem,
        'cold': False,
    }
    (out_dir / 'result.json').write_text(json.dumps({**row, 'verify': ver, 'answer': tr['answer'],
                                                     'calls': tr['calls'], 'model': MODEL, 'effort': EFFORT,
                                                     'startup_s': round((tr['first'] or cur['t0']) - cur['t0'], 1),
                                                     'fg': fg['changes']}, indent=2, ensure_ascii=False), 'utf-8')
    csv_path = R.BENCH / 'runs' / batch / 'results.csv'
    new = not csv_path.exists()
    with open(csv_path, 'a', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=list(row))
        if new:
            w.writeheader()
        w.writerow(row)
    CUR.unlink()
    (R.WORK / 'task.txt').unlink(missing_ok=True)
    print(json.dumps({k: row[k] for k in ('run_id', 'success', 'score', 'wall_s', 'total_tokens',
                                          'uncached_input_tokens', 'tool_calls', 'images', 'fg_changes')}))
    print('calls:', tr['calls'])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('cmd', choices=['next', 'start', 'finish', 'restore', 'apply', 'fgwatch', 'rec-start',
                                    'rec-stop'])
    ap.add_argument('args', nargs='*')
    ap.add_argument('--batch', default='main-claude')
    ap.add_argument('--reps', type=int, default=5)
    ap.add_argument('--arms', nargs='+', default=None)
    a = ap.parse_args()
    if a.cmd == 'next':
        done = done_ids(a.batch)
        todo = [c for c in plan(a.batch, a.reps) if f'{c[0]}-{c[1]}-r{c[2]}' not in done
                and (not a.arms or c[0] in a.arms)]
        print(f'{todo[0][0]} {todo[0][1]} {todo[0][2]}  ({len(todo)} left)' if todo else 'all done')
    elif a.cmd == 'start':
        start(a.batch, a.args[0], a.args[1], int(a.args[2]))
    elif a.cmd == 'finish':
        finish(a.batch)
    elif a.cmd == 'apply':
        apply(a.args[0])
    elif a.cmd == 'restore':
        restore()
    elif a.cmd == 'fgwatch':
        fgwatch(Path(a.args[0]))
    elif a.cmd == 'rec-start':
        rec_start(a.batch)
    elif a.cmd == 'rec-stop':
        try:
            subprocess.run([str(R.OE_PY), str(R.WGC), 'stop', '--session', str(rec_session(a.batch))],
                           cwd=str(R.OPEN_EDIT), timeout=120)
        except subprocess.TimeoutExpired:
            st = json.loads(REC_STATE.read_text(encoding='utf-8'))
            subprocess.run(['taskkill', '/F', '/T', '/PID', str(st['pid'])], capture_output=True)
        REC_STATE.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
