"""Summarize benchmark rows per task and arm.

    python bench/report.py pilot2 pilot2-t3          # later batches replace earlier rows of the same arm+task
    python bench/report.py main-codex +main-codex2   # '+': add the batch's runs (a resumed batch); same run id replaces
"""
import csv
import statistics as st
import sys
from pathlib import Path

RUNS = Path(__file__).resolve().parent / 'runs'


def load(batches):
    cells = {}
    for b in batches:
        add = b.startswith('+')
        b = b.lstrip('+')
        rows = list(csv.DictReader(open(RUNS / b / 'results.csv', encoding='utf-8')))
        rows = [r for r in rows if r.get('total_tokens')]  # Codex never ran (an error before the task)
        if add:
            ids = {r['run_id'] for r in rows}
            cells = {k: [x for x in v if x['run_id'] not in ids] for k, v in cells.items()}
        else:
            for k in {(r['arm'], r['task']) for r in rows}:
                cells[k] = []
        for r in rows:
            cells.setdefault((r['arm'], r['task']), []).append(r)
    return cells


def med(rows, key):
    vals = [float(r[key]) for r in rows if r.get(key) not in (None, '')]
    return st.median(vals) if vals else float('nan')


def main():
    cells = load(sys.argv[1:])
    arms = sorted({a for a, _ in cells})
    tasks = sorted({t for _, t in cells})
    cols = [('success', None), ('wall_s', 'time s'), ('total_tokens', 'tokens'),
            ('uncached_input_tokens', 'uncached in'), ('output_tokens', 'out'), ('model_calls', 'model calls'),
            ('images', 'images'), ('fg_changes', 'fg changes')]
    print('| task | arm | ok | time s | tokens | uncached in | out | model calls | images | fg changes |')
    print('| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |')
    totals = {a: {'ok': 0, 'n': 0, 'wall_s': 0.0, 'total_tokens': 0.0, 'uncached_input_tokens': 0.0} for a in arms}
    for t in tasks:
        for a in arms:
            rows = cells.get((a, t), [])
            if not rows:
                continue
            ok = sum(r['success'] == 'True' for r in rows)
            totals[a]['ok'] += ok
            totals[a]['n'] += len(rows)
            for k in ('wall_s', 'total_tokens', 'uncached_input_tokens'):
                totals[a][k] += sum(float(r[k]) for r in rows)
            vals = [f'{med(rows, k):,.0f}' if k != 'wall_s' else f'{med(rows, k):.0f}' for k, _ in cols[1:]]
            print(f'| {t} | {a} | {ok}/{len(rows)} | ' + ' | '.join(vals) + ' |')
    print()
    print('| arm | passed | total time s | total tokens | total uncached input |')
    print('| --- | --- | --- | --- | --- |')
    for a in arms:
        x = totals[a]
        print(f"| {a} | {x['ok']}/{x['n']} | {x['wall_s']:.0f} | {x['total_tokens']:,.0f} | {x['uncached_input_tokens']:,.0f} |")


if __name__ == '__main__':
    main()
