"""Startup cost per run, from Codex rollouts.

For each run: Codex start-up (wall time minus the rollout's own span: process start, config, MCP servers
spawned), time from the prompt to the first desktop call, and the first desktop call's duration next to the
median of the later ones (the difference is the tool's cold start: ok-use's bridge connecting to its server, or
computer use's cua_repl/helper initialising).

    python bench/startup.py pilot2 pilot2-t3
"""
import json
import re
import statistics as st
import sys
from datetime import datetime
from pathlib import Path

RUNS = Path(__file__).resolve().parent / 'runs'
DESKTOP = re.compile(r'ok_use|mcp__ok_use|cua_repl|node_repl|sky\.|cua\.', re.I)


def ts(s: str) -> float:
    return datetime.fromisoformat(s.replace('Z', '+00:00')).timestamp()


def analyse(run_dir: Path) -> dict | None:
    roll = run_dir / 'rollout.jsonl'
    res = run_dir / 'result.json'
    if not roll.exists() or not res.exists():
        return None
    r = json.loads(res.read_text(encoding='utf-8'))
    events = [json.loads(l) for l in roll.read_text(encoding='utf-8').splitlines() if l.strip()]
    times = [ts(e['timestamp']) for e in events if 'timestamp' in e]
    calls, outs = {}, {}
    for e in events:
        p = e.get('payload') or {}
        if e.get('type') != 'response_item':
            continue
        cid = p.get('call_id')
        if p.get('type') in ('function_call', 'custom_tool_call') and cid:
            body = str(p.get('input') or p.get('arguments') or '') + str(p.get('name') or '') + str(p.get('namespace') or '')
            calls[cid] = (ts(e['timestamp']), bool(DESKTOP.search(body)))
        elif p.get('type') in ('function_call_output', 'custom_tool_call_output') and cid:
            outs[cid] = ts(e['timestamp'])
    desk = sorted((t, outs[c] - t) for c, (t, is_desk) in calls.items() if is_desk and c in outs)
    if not desk:
        return None
    start = min(times)
    later = [d for _, d in desk[1:]]
    return {'run': run_dir.name, 'codex_startup_s': round(r['wall_s'] - (max(times) - start), 1),
            'to_first_desktop_call_s': round(desk[0][0] - start, 1), 'first_call_s': round(desk[0][1], 1),
            'later_median_s': round(st.median(later), 1) if later else None, 'desktop_calls': len(desk)}


def main():
    rows = []
    for b in sys.argv[1:]:
        for d in sorted((RUNS / b).iterdir()):
            if d.is_dir():
                a = analyse(d)
                if a:
                    rows.append(a)
    print('| run | Codex start-up s | prompt to first desktop call s | first desktop call s | later calls (median) s | desktop calls |')
    print('| --- | --- | --- | --- | --- | --- |')
    for a in rows:
        print(f"| {a['run']} | {a['codex_startup_s']} | {a['to_first_desktop_call_s']} | {a['first_call_s']} | "
              f"{a['later_median_s']} | {a['desktop_calls']} |")
    by_arm = {}
    for a in rows:
        by_arm.setdefault(a['run'].split('-')[0], []).append(a)
    print()
    print('| arm | Codex start-up (median) | first desktop call (median) | later calls (median) | cold-start extra |')
    print('| --- | --- | --- | --- | --- |')
    for arm, rs in sorted(by_arm.items()):
        f = st.median(x['first_call_s'] for x in rs)
        l = st.median(x['later_median_s'] for x in rs if x['later_median_s'] is not None)
        print(f"| {arm} | {st.median(x['codex_startup_s'] for x in rs):.1f} s | {f:.1f} s | {l:.1f} s | {f - l:+.1f} s |")


if __name__ == '__main__':
    main()
