"""Benchmark fixture T6: a custom-drawn canvas (no accessibility tree) with numbered targets, in rounds.

Each round shows 5 numbered circles at new positions; click them in order 1..5. After round 3 the canvas
says "All done". Every click is logged to --out as JSON. Positions come from --seed, so a rep is
reproducible.
"""
import argparse
import json
import random
import time
import tkinter as tk

p = argparse.ArgumentParser()
p.add_argument('--out', default=r'C:\bench\out\t6.json')
p.add_argument('--seed', type=int, default=1)
p.add_argument('--rounds', type=int, default=3)
a = p.parse_args()

try:  # physical pixels, so the runner's placement and screenshots agree
    import ctypes
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

W, H, R = 900, 560, 34
rng = random.Random(a.seed)


def layout():
    pts = []
    while len(pts) < 5:
        x, y = rng.randint(R + 10, W - R - 10), rng.randint(R + 70, H - R - 10)
        if all((x - px) ** 2 + (y - py) ** 2 > (3 * R) ** 2 for px, py in pts):
            pts.append((x, y))
    return pts


root = tk.Tk()
root.title('Bench Targets')
root.geometry(f'{W}x{H}+-3000+-3000')  # the runner moves it to the centre
c = tk.Canvas(root, width=W, height=H, bg='#20232a', highlightthickness=0)
c.pack()
state = {'round': 1, 'rounds': a.rounds, 'next': 1, 'clicks': [], 'done': False}
cur = {'pts': [], 'ids': {}}
label = c.create_text(16, 24, anchor='w', fill='white', font=('Segoe UI', 16), text='')


def draw_round():
    for oval, text in cur['ids'].values():
        c.delete(oval)
        c.delete(text)
    cur['pts'] = layout()
    cur['ids'] = {}
    for i, (x, y) in enumerate(cur['pts'], 1):
        cur['ids'][i] = (c.create_oval(x - R, y - R, x + R, y + R, fill='#e06c75', outline=''),
                         c.create_text(x, y, text=str(i), fill='white', font=('Segoe UI', 20, 'bold')))
    c.itemconfig(label, text=f"Round {state['round']} of {a.rounds}: click target 1")


def save():
    with open(a.out, 'w', encoding='utf-8') as f:
        json.dump(state, f)


def click(e):
    if state['done']:
        return
    hit = next((i for i, (x, y) in enumerate(cur['pts'], 1) if (e.x - x) ** 2 + (e.y - y) ** 2 <= R * R), None)
    ok = hit == state['next']
    state['clicks'].append({'t': time.time(), 'round': state['round'], 'x': e.x, 'y': e.y, 'hit': hit, 'ok': ok})
    if ok:
        c.itemconfig(cur['ids'][hit][0], fill='#98c379')
        state['next'] += 1
        if state['next'] > 5:
            if state['round'] == a.rounds:
                state['done'] = True
                c.itemconfig(label, text='All done')
            else:
                state['round'] += 1
                state['next'] = 1
                root.after(400, draw_round)
        else:
            c.itemconfig(label, text=f"Round {state['round']} of {a.rounds}: click target {state['next']}")
    save()


c.bind('<Button-1>', click)
draw_round()
save()
root.mainloop()
