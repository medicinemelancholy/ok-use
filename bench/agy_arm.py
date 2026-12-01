"""Arm G: Antigravity's own agent (Gemini 4 Hydrogen, Medium; Turbo permissions) with ok-use's MCP server and
skill, driven through Antigravity's UI.

`agentapi` would be cleaner but needs the language server's CSRF token, which Antigravity only hands to its
own terminals; the harness does not take it from another process. So a run is: New Conversation -> check the
model chip -> click the composer, paste the prompt, Enter -> follow the conversation's SQLite store
(~/.gemini/antigravity/conversations/<id>.db) until no step has changed for a while. Usage comes from the
store's gen_metadata rows (decoded field numbers in agy_usage.py; no published schema).
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

import agy_usage

CONV = Path.home() / '.gemini' / 'antigravity' / 'conversations'
MODEL = 'Hydrogen Medium'      # the composer's model chip must say this
IDLE_DONE = 25                 # seconds without a new or changed step = the turn is over
LEFT = (0, 0, 1440, 2160)      # Antigravity's window: left edge of the screen, apps sit in the centre


def _ok():
    from ok_use.client import connect
    return connect()


def window() -> int:
    ok = _ok()
    for w in ok.list_windows(query='')['windows']:
        if w.get('process', '').lower() == 'antigravity.exe' and w.get('title'):
            return w['hwnd']
    raise RuntimeError('no Antigravity window')


def place(hwnd: int):
    ok = _ok()
    ok.window_action(window=hwnd, action='show_noactivate')
    x, y, w, h = LEFT
    ok.window_action(window=hwnd, action='move_resize', x=x, y=y, width=w, height=h)


def _steps(conv_id: str) -> list[tuple]:
    db = CONV / f'{conv_id}.db'
    try:
        c = sqlite3.connect(f'file:{db}?mode=ro', uri=True, timeout=2)
        try:
            return list(c.execute('select idx, step_type, status, length(step_payload) from steps order by idx'))
        finally:
            c.close()
    except sqlite3.Error:
        return []


def _answer(conv_id: str) -> str:
    """Text of the last steps (the agent's final message is among them), for the task's regex verifier."""
    db = CONV / f'{conv_id}.db'
    c = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
    try:
        payloads = [r[0] for r in c.execute('select step_payload from steps order by idx desc limit 3') if r[0]]
    finally:
        c.close()
    texts = []
    for p in reversed(payloads):
        msg = agy_usage.parse(p) or []
        for vals in agy_usage.flat(msg).values():
            for v in vals:
                if isinstance(v, bytes) and agy_usage._texty(v) and len(v) > 1:
                    texts.append(v.decode('utf-8'))
    return '\n'.join(texts)


def usage(conv_id: str) -> dict:
    """Summed per-call usage: 1.4.2 new input, 1.4.5 cached input, 1.4.3 output, 1.4.10 thinking (decoded)."""
    tot = {'input_tokens': 0, 'cached_input_tokens': 0, 'output_tokens': 0, 'reasoning_output_tokens': 0,
           'model_calls': 0, 'models': set()}
    for row in agy_usage.rows(conv_id):
        f = agy_usage.flat(agy_usage.parse(row) or [])
        if '1.4.2' not in f:
            continue
        tot['model_calls'] += 1
        new, cached = f['1.4.2'][0], f.get('1.4.5', [0])[0]
        tot['input_tokens'] += new + cached
        tot['cached_input_tokens'] += cached
        tot['output_tokens'] += f.get('1.4.3', [0])[0]
        tot['reasoning_output_tokens'] += f.get('1.4.10', [0])[0]
        for m in f.get('1.21', []):
            tot['models'].add(m.decode('utf-8', 'replace') if isinstance(m, bytes) else str(m))
    tot['total_tokens'] = tot['input_tokens'] + tot['output_tokens']
    tot['models'] = sorted(tot['models'])
    return tot


def run(prompt: str, out_dir: Path, timeout: float = 900) -> dict:
    ok = _ok()
    hwnd = window()
    place(hwnd)
    new = ok.find_elements(window=hwnd, name='New Conversation', role='hyperlink', include_offscreen=True)['elements']
    ok.element_action(element=new[0].split()[0], action='invoke')
    time.sleep(2.0)
    for _ in range(10):  # Chromium builds its accessibility tree lazily (e.g. right after a restart)
        chip = ok.find_elements(window=hwnd, name='Select model', include_offscreen=True)['elements']
        if chip:
            break
        time.sleep(1.0)
    if not chip or MODEL not in chip[0]:
        raise RuntimeError(f'Antigravity model is not {MODEL}: {chip[:1]}')
    turbo = ok.find_elements(window=hwnd, name='permissions preset', include_offscreen=True)['elements']
    # the composer box sits just above the model chip; click it, paste, send
    info = ok.screenshot(window=hwnd, max_size=1440, path=str(out_dir / 'agy-before.png'))
    chip = ok.find_elements(window=hwnd, name='Select model', include_offscreen=True)['elements'][0]
    import re
    x, y, w, h = map(int, re.search(r'@\[(-?\d+), (-?\d+), (\d+), (\d+)\]', chip).groups())
    before = {p.stem for p in CONV.glob('*.db')}
    ok.click(window=hwnd, x=x + 40, y=y - 30, mode='foreground')
    ok.clipboard_write(text=prompt)
    ok.key(keys='ctrl+v', window=hwnd, mode='foreground')
    time.sleep(0.5)
    t0 = time.time()
    ok.key(keys='enter', window=hwnd, mode='foreground')
    conv_id = None
    while time.time() - t0 < 30 and not conv_id:
        fresh = [p for p in CONV.glob('*.db') if p.stem not in before]
        conv_id = fresh[0].stem if fresh else None
        time.sleep(0.5)
    if not conv_id:
        raise RuntimeError('no new Antigravity conversation appeared')
    log, last, last_change = [], None, time.time()
    while time.time() - t0 < timeout:
        st = _steps(conv_id)
        if st != last:
            last, last_change = st, time.time()
            log.append({'t': round(time.time() - t0, 1), 'steps': len(st), 'tail': st[-3:]})
        elif st and time.time() - last_change > IDLE_DONE:
            break
        time.sleep(1.0)
    timed_out = time.time() - t0 >= timeout
    wall = (last_change if not timed_out else time.time()) - t0
    (out_dir / 'agy-steps.json').write_text(json.dumps(log, indent=1), 'utf-8')
    return {'wall_s': round(wall, 2), 'timed_out': timed_out, 'thread_id': conv_id, 'answer': _answer(conv_id),
            'exit_code': 0, 'error': None, 'usage': usage(conv_id), 'turbo': turbo[:1]}
