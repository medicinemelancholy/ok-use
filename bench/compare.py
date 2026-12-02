"""Agent use comparison: ok-use vs computer use. Averages per run (pass rate, time, tokens, API cost) and an SVG
chart of the average cost and time per run.

    python bench/compare.py main-codex +main-codex-2k +main-codex-fix    # writes compare.svg
    python bench/compare.py main-claude main-claude-cli    # CLI ok-use with saved Desktop computer use
    python bench/compare.py --all main-codex +main-codex-2k -- main-claude main-claude-cli   # compare-all.svg

--all averages the two agents (each agent's average per run, weighted equally) into one chart, for the README.

Works for both agents: Codex batches (ok-use = A2, computer use = B, extra tools-only arm A1) and Claude Code
batches (ok-use = CA, computer use = CB).

API cost uses each model's standard rates (USD per million tokens, PRICES below). Codex: gpt-6.2-sol, uncached
input $2.00, cached input $0.10, output $10.00 (reasoning is billed as output and already in output_tokens);
its rollouts do not report cache writes, so they are billed as plain input. Claude Code: claude-haiku-5-5,
input $0.10, cache read $0.01 (0.1x), 5-minute cache write $0.125 (1.25x), output $0.50, and 5x all of these
for a call whose prompt is over 100K tokens; Claude runs are priced call by call from their transcripts.
"""
import json
import statistics as st
import sys
from pathlib import Path

from report import load

BENCH = Path(__file__).resolve().parent
PRICES = {  # USD per 1M tokens
    'gpt-6.2-sol': {'uncached': 2.00, 'cached': 0.10, 'write': 2.00, 'output': 10.00},
    'claude-haiku-5-5': {'uncached': 0.10, 'cached': 0.01, 'write': 0.125, 'output': 0.50},
}
AGENTS = {  # arm ids per agent: ok-use (default install), computer use, ok-use without the skill
    'codex': {'ok': 'A2', 'cu': 'B', 'tools': 'A1', 'model': 'gpt-6.2-sol', 'label': 'Codex, gpt-6.2-sol medium'},
    'claude': {'ok': 'CA', 'cu': 'CB', 'tools': None, 'model': 'claude-haiku-5-5',
               'label': 'Claude Code, Haiku 5.5 medium'},
}
COLOR = {'ok': '#2a78d6', 'cu': '#eb6834'}
TASKS = [('T1', 'Notepad'), ('T2', 'Calculator'), ('T3', 'Order form'), ('T6', 'Click targets')]


HAIKU_LONG = 100_000  # Haiku 5.5: a call whose prompt is longer bills every part of it at 5x
_cost_cache: dict = {}


def claude_cost(run_id: str, thread_id: str) -> float | None:
    """Per-call cost from the run's transcript (the long-prompt rate is decided per call)."""
    if thread_id in _cost_cache:
        return _cost_cache[thread_id]
    tp = next((p for p in (BENCH / 'runs').glob(f'*/{run_id}/transcript.jsonl')
               if p.with_name('result.json').exists()
               and json.loads(p.with_name('result.json').read_text('utf-8')).get('thread_id') == thread_id), None)
    if tp is None:
        return None
    pr, total, seen = PRICES['claude-haiku-5-5'], 0.0, set()
    for line in tp.read_text(encoding='utf-8').splitlines():
        e = json.loads(line)
        m = e.get('message') or {}
        if e.get('type') != 'assistant' or e.get('isSidechain') or not m.get('usage') or m.get('id') in seen:
            continue
        seen.add(m.get('id'))
        u = m['usage']
        new, read, write = (u.get('input_tokens') or 0), (u.get('cache_read_input_tokens') or 0), \
            (u.get('cache_creation_input_tokens') or 0)
        k = 5 if new + read + write > HAIKU_LONG else 1
        total += k * (new * pr['uncached'] + read * pr['cached'] + write * pr['write']
                      + (u.get('output_tokens') or 0) * pr['output']) / 1e6
    _cost_cache[thread_id] = total
    return total


def cost(r) -> float:
    if r['arm'].startswith('C'):
        c = claude_cost(r['run_id'], r['thread_id'])
        if c is not None:
            return c
    pr = PRICES['claude-haiku-5-5' if r['arm'].startswith('C') else 'gpt-6.2-sol']
    cached = float(r['cached_input_tokens'] or 0)
    write = float(r.get('cache_write_tokens') or 0)
    uncached = float(r['input_tokens'] or 0) - cached - write
    return (uncached * pr['uncached'] + cached * pr['cached'] + write * pr['write']
            + float(r['output_tokens'] or 0) * pr['output']) / 1e6


def wall(r) -> float:
    return float(r['wall_s'])


def tokens(r) -> float:
    return float(r['total_tokens'])


def ratio(ok, cu, better, worse):
    return f'{cu / ok:.1f}x {better}' if ok <= cu else f'{ok / cu:.1f}x {worse}'


def arm_rows(cells, arm, task=None):
    return [r for (a, t), rs in cells.items() if a == arm and (task is None or t == task) for r in rs]


def summary(rows):
    return {'ok': sum(r['success'] == 'True' for r in rows), 'n': len(rows), 'cost': st.mean(map(cost, rows)),
            'time': st.mean(map(wall, rows)), 'tokens': st.mean(map(tokens, rows))}


def tables(cells, ag):
    s = {role: summary(arm_rows(cells, ag[role])) for role in ('ok', 'cu', 'tools')
         if ag[role] and arm_rows(cells, ag[role])}
    o, c = s['ok'], s['cu']
    out = ['| average per run | ok-use | computer use | ok-use vs computer use |', '| --- | --- | --- | --- |',
           f"| passed | {o['ok']}/{o['n']} | {c['ok']}/{c['n']} | |",
           f"| API cost | ${o['cost']:.4f} | ${c['cost']:.4f} | {ratio(o['cost'], c['cost'], 'cheaper', 'dearer')} |",
           f"| time | {o['time']:.0f} s | {c['time']:.0f} s | {ratio(o['time'], c['time'], 'faster', 'slower')} |",
           f"| tokens | {o['tokens'] / 1e3:,.0f}k | {c['tokens'] / 1e3:,.0f}k | "
           f"{ratio(o['tokens'], c['tokens'], 'fewer', 'more')} |", '',
           '**Per task (average per run)**', '',
           '| task | passed: ok-use / computer use | API cost: ok-use / computer use | time: ok-use / computer use | '
           'tokens: ok-use / computer use |',
           '| --- | --- | --- | --- | --- |']
    for t, name in TASKS:
        ro, rc = arm_rows(cells, ag['ok'], t), arm_rows(cells, ag['cu'], t)
        if not ro or not rc:
            continue
        o, c = summary(ro), summary(rc)
        out.append(f"| {t} {name} | {o['ok']}/{o['n']} / {c['ok']}/{c['n']} | "
                   f"${o['cost']:.4f} / ${c['cost']:.4f} ({ratio(o['cost'], c['cost'], 'cheaper', 'dearer')}) | "
                   f"{o['time']:.0f} / {c['time']:.0f} s ({ratio(o['time'], c['time'], 'faster', 'slower')}) | "
                   f"{o['tokens'] / 1e3:,.0f}k / {c['tokens'] / 1e3:,.0f}k "
                   f"({ratio(o['tokens'], c['tokens'], 'fewer', 'more')}) |")
    if 'tools' in s:
        x, c = s['tools'], s['cu']
        out += ['', '**Secondary: ok-use without the skill** (MCP tools only, one tool call per action; not the default '
                'install)', '', '| average per run | passed | API cost | time | tokens |', '| --- | --- | --- | --- | --- |',
                f"| ok-use without the skill | {x['ok']}/{x['n']} | ${x['cost']:.4f} "
                f"({ratio(x['cost'], c['cost'], 'cheaper', 'dearer')} than computer use) | {x['time']:.0f} s "
                f"({ratio(x['time'], c['time'], 'faster', 'slower')}) | {x['tokens'] / 1e3:,.0f}k "
                f"({ratio(x['tokens'], c['tokens'], 'fewer', 'more')}) |"]
    return '\n'.join(out), s


def svg(s, ag, path: Path, notes: list[str] | None = None):
    """Two panels (average cost, average time per run), one bar per arm, value and ratio labelled."""
    W, H, top, row_h, label_w, gap = 900, 250, 64, 46, 120, 50
    pw = (W - 3 * gap) / 2 - label_w
    if max(s['ok']['cost'], s['cu']['cost']) < 0.01:
        cfmt = lambda v: f'${v:.4f}'  # noqa: E731
    else:
        cfmt = lambda v: f'${v:.3f}'  # noqa: E731
    agent_name = ag.get('title') or ag['label'].split(',')[0]
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="Segoe UI, Arial, sans-serif">',
             '<style>.t{fill:#1f1f1e}.m{fill:#6b6a64}.s{fill:#fcfcfb}'
             '@media (prefers-color-scheme: dark){.t{fill:#f0efec}.m{fill:#c3c2b7}.s{fill:#1a1a19}}</style>',
             f'<rect class="s" width="{W}" height="{H}" rx="8"/>',
             f'<text class="t" x="{gap}" y="30" font-size="17" font-weight="600">Agent use comparison: ok-use vs '
             f'computer use ({agent_name})</text>']
    panels = [('Average API cost per run', 'cost', cfmt, ('cheaper', 'dearer')),
              ('Average time per run', 'time', lambda v: f'{v:.0f} s', ('faster', 'slower'))]
    roles = [('ok', 'ok-use'), ('cu', 'computer use')]
    for i, (title, key, fmt, words) in enumerate(panels):
        x0 = gap + i * (pw + label_w + gap)
        vmax = max(s[r][key] for r, _ in roles) * 1.02
        parts.append(f'<text class="t" x="{x0}" y="{top}" font-size="14" font-weight="600">{title}</text>')
        for j, (r, name) in enumerate(roles):
            y = top + 18 + j * row_h
            w = (pw - 60) * s[r][key] / vmax
            bx = x0 + label_w
            parts.append(f'<text class="t" x="{x0}" y="{y + 19}" font-size="13">{name}</text>')
            parts.append(f'<path d="M{bx},{y} H{bx + w - 4:.1f} Q{bx + w:.1f},{y} {bx + w:.1f},{y + 4} V{y + 24} '
                         f'Q{bx + w:.1f},{y + 28} {bx + w - 4:.1f},{y + 28} H{bx} Z" fill="{COLOR[r]}">'
                         f'<title>{name}: {fmt(s[r][key])} per run (average of {s[r]["n"]} runs)</title></path>')
            parts.append(f'<text class="t" x="{bx + w + 6:.1f}" y="{y + 19}" font-size="13" font-weight="600">'
                         f'{fmt(s[r][key])}</text>')
        parts.append(f'<text class="m" x="{x0 + label_w}" y="{top + 18 + 2 * row_h + 6}" font-size="13">'
                     f'ok-use is {ratio(s["ok"][key], s["cu"][key], *words)}</text>')
    if notes is None:
        passed = f'passed {s["ok"]["ok"]}/{s["ok"]["n"]} (ok-use) and {s["cu"]["ok"]}/{s["cu"]["n"]} (computer use)'
        sample = (f'average of {s["ok"]["n"]} runs per arm over 4 tasks' if s['ok']['n'] == s['cu']['n']
                  else 'averages over 4 tasks')
        pr = PRICES[ag['model']]
        rates = f'${pr["uncached"]:g} / ${pr["cached"]:g} / ${pr["output"]:g} per 1M uncached input / cached input / output tokens'
        if pr['write'] != pr['uncached']:
            rates += f', cache writes ${pr["write"]:g}'
        if ag['model'] == 'claude-haiku-5-5':
            rates += '; 5x for a call with a prompt over 100K tokens'
        notes = [f'{ag["label"]}; {sample}, {passed}. ok-use = default install (MCP tools + skill).',
                 f'API cost at {ag["model"]} rates: {rates}.']
    for k, note in enumerate(notes):
        parts.append(f'<text class="m" x="{gap}" y="{H - 30 + 16 * k}" font-size="11">{note}</text>')
    parts.append('</svg>')
    path.write_text('\n'.join(parts), encoding='utf-8')


def combined(codex_batches, claude_batches):
    """Both agents in one chart: each agent's average per run, then the mean of the two agents."""
    per = {}
    for name, batches in (('codex', codex_batches), ('claude', claude_batches)):
        _, per[name] = tables(load(batches), AGENTS[name])
    s = {}
    for role in ('ok', 'cu'):
        a, b = per['codex'][role], per['claude'][role]
        s[role] = {'ok': a['ok'] + b['ok'], 'n': a['n'] + b['n'],
                   **{k: (a[k] + b[k]) / 2 for k in ('cost', 'time', 'tokens')}}
    o, c = s['ok'], s['cu']
    notes = [f'Mean of Codex (gpt-6.2-sol) and Claude Code (Haiku 5.5), 4 tasks each; passed {o["ok"]}/{o["n"]} (ok-use) '
             f'and {c["ok"]}/{c["n"]} (computer use).',
             'API cost at each model\'s standard rates. Per-agent numbers: bench/RESULTS.md.']
    svg(s, {'title': 'Codex + Claude Code'}, BENCH / 'compare-all.svg', notes)
    for key, words in (('cost', ('cheaper', 'dearer')), ('time', ('faster', 'slower')), ('tokens', ('fewer', 'more'))):
        print(f'{key}: ok-use {o[key]:.4g} vs computer use {c[key]:.4g}: {ratio(o[key], c[key], *words)}')
    print(f'passed {o["ok"]}/{o["n"]} vs {c["ok"]}/{c["n"]}')


def main():
    if sys.argv[1:2] == ['--all']:
        rest = sys.argv[2:]
        i = rest.index('--')
        return combined(rest[:i], rest[i + 1:])
    cells = load(sys.argv[1:])
    agent = 'claude' if any(a.startswith('C') for a, _ in cells) else 'codex'
    ag = AGENTS[agent]
    md, s = tables(cells, ag)
    print(md)
    svg(s, ag, BENCH / ('compare.svg' if agent == 'codex' else 'compare-claude.svg'))


if __name__ == '__main__':
    main()
