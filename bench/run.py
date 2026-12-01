"""Benchmark runner: Codex driving Windows apps through ok-use vs Codex's built-in computer use.

Run it with ok-use's own Python (it reads app state through ok_use for some verifiers):

    <ok-use python> bench/run.py --batch mybatch --reps 5          # ok-use (A2) vs computer use (B), 4 tasks

Arms (same model/effort/prompt; see REPRODUCE.md):
  A2  ok-use: MCP + skill, the default install (computer-use plugins off)
  B   built-in computer use (ok-use MCP off, ok-use skill moved aside)
  A1  ok-use MCP without the skill: an extra arm, not in the comparison (pass --arms A1)

Each run: start the app fresh at the centre of the screen (the whole screen is recorded at native size; the
user's Edge GitHub tab fills the screen behind it), mark the recording, run `codex exec --json`, verify from outside,
and append a row to runs/<batch>/results.csv.
"""
from __future__ import annotations

import argparse
import csv
import ctypes
import ctypes.wintypes as wt
import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

BENCH = Path(__file__).resolve().parent
HOME = Path.home()
CODEX_TOML = HOME / '.codex' / 'config.toml'
CODEX_SESSIONS = HOME / '.codex' / 'sessions'
SKILL_DIR = HOME / '.codex' / 'skills' / 'ok-use'
SKILL_ASIDE = BENCH / 'state' / 'skill-aside' / 'ok-use'
CODEX_JS = HOME / 'AppData' / 'Roaming' / 'npm' / 'node_modules' / '@openai' / 'codex' / 'bin' / 'codex.js'
OPEN_EDIT = Path(r'E:\projects\open-edit')
WGC = OPEN_EDIT / '.claude' / 'skills' / 'screen-capture' / 'wgc.py'
OE_PY = OPEN_EDIT / '.venv' / 'Scripts' / 'python.exe'
REC_ROOT = Path(r'C:\Users\xuudo\Videos\open-edit\projects\ok-use-bench\source')
WORK = Path(r'C:\bench\work')
OUT = Path(r'C:\bench\out')
CU_PLUGINS = ('unified-computer-use@openai-bundled', 'computer-use@openai-bundled')
TIMEOUT = 900
# one fixed program for the Tk fixture (computer use approves per app); any Python with tkinter
FIXTURE_PY = os.environ.get('BENCH_FIXTURE_PY') or (r'E:\Python312\python.exe' if Path(r'E:\Python312\python.exe').exists()
                                                    else sys.executable)

user32 = ctypes.windll.user32
user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # physical pixels everywhere


# ------------------------------------------------------------------ windows
def windows() -> list[tuple[int, str, int]]:
    out = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(h, _):
        if user32.IsWindowVisible(h):
            n = user32.GetWindowTextLengthW(h)
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(h, buf, n + 1)
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
            out.append((int(h), buf.value, pid.value))
        return True
    user32.EnumWindows(cb, 0)
    return out


def find_window(pattern: str, timeout: float = 20, pid: int | None = None) -> int:
    """First visible window whose title matches; with `pid`, only that process's windows (so a window left
    over from an earlier run with the same title is never picked)."""
    rx = re.compile(pattern)
    deadline = time.time() + timeout
    while time.time() < deadline:
        for h, title, wpid in windows():
            if title and rx.search(title) and (pid is None or wpid == pid):
                return h
        time.sleep(0.2)
    raise RuntimeError(f'window {pattern!r} did not appear')


def close_leftovers(pattern: str):
    """Kill every process that owns a visible window with this title (fixtures left by a crashed run)."""
    rx = re.compile(pattern)
    for pid in {wpid for _, title, wpid in windows() if title and rx.search(title)}:
        subprocess.run(['taskkill', '/F', '/T', '/PID', str(pid)], capture_output=True)
    deadline = time.time() + 5
    while time.time() < deadline and any(t and rx.search(t) for _, t, _ in windows()):
        time.sleep(0.2)


def title_of(h: int) -> str:
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(h, buf, 512)
    return buf.value


def window_rect(h: int) -> tuple[int, int, int, int]:
    r = wt.RECT()
    user32.GetWindowRect(h, ctypes.byref(r))
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def region() -> tuple[int, int, int, int]:
    # the recorded area: the whole primary monitor at native size (wgc.py record-screen, 5120x2160 here)
    return 0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x1, 0x2, 0x4, 0x10, 0x40


def place_center(h: int, size: tuple[int, int] | None = None, activate: bool = True):
    """Centre a window in the recorded region (size in physical pixels, or its own)."""
    user32.ShowWindow(h, 9)  # SW_RESTORE
    x0, y0, rw, rh = region()
    _, _, w, hh = window_rect(h)
    if size:
        w, hh = size
    w, hh = min(w, rw), min(hh, rh)
    user32.SetWindowPos(h, 0, x0 + (rw - w) // 2, y0 + (rh - hh) // 2, w, hh, SWP_SHOWWINDOW)
    # above every other window even when Windows refuses SetForegroundWindow from a background process:
    # topmost for a moment, then back to normal (it stays on top of the ordinary windows)
    user32.SetWindowPos(h, ctypes.c_ssize_t(-1), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
    user32.SetWindowPos(h, ctypes.c_ssize_t(-2), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
    if activate:
        user32.SetForegroundWindow(h)
    english_input(h)
    clear_around(h)


def english_input(h: int):
    """US English keyboard for the task window, so typed text is not converted by an input method (a Chinese
    IME turns a typed "@" into a full-width "＠")."""
    user32.LoadKeyboardLayoutW.restype = ctypes.c_void_p
    hkl = user32.LoadKeyboardLayoutW('00000409', 1)  # KLF_ACTIVATE
    user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.PostMessageW(h, 0x50, 0, hkl)  # WM_INPUTLANGCHANGEREQUEST


def is_elevated(pid: int) -> bool:
    """True when the process runs as administrator (or its token cannot be read from here, which means the same)."""
    k, adv = ctypes.windll.kernel32, ctypes.windll.advapi32
    hp = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not hp:
        return True
    tok = wt.HANDLE()
    try:
        if not adv.OpenProcessToken(hp, 0x8, ctypes.byref(tok)):  # TOKEN_QUERY
            return True
        elev, n = wt.DWORD(), wt.DWORD()
        ok = adv.GetTokenInformation(tok, 20, ctypes.byref(elev), 4, ctypes.byref(n))  # TokenElevation
        k.CloseHandle(tok)
        return bool(elev.value) if ok else True
    finally:
        k.CloseHandle(hp)


def clear_around(h: int):
    """Minimize administrator windows that overlap the task window. Claude Code's computer use hides every app
    it was not granted before each screenshot, but it cannot hide an elevated one, so it paints a mask over it
    instead, even when that window is behind the task window, and the mask hides the task app. Other windows
    are left alone."""
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
    x, y, w, hh = window_rect(h)
    for o, title, opid in windows():
        if o == h or opid == pid.value or not title or user32.IsIconic(o):
            continue
        if user32.GetWindowLongW(o, -20) & 0x08000088:  # WS_EX_TOOLWINDOW / TOPMOST / NOACTIVATE: overlays
            continue
        cls = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(o, cls, 64)
        if cls.value in ('Progman', 'WorkerW', 'Shell_TrayWnd', 'Windows.UI.Core.CoreWindow'):
            continue
        cloaked = wt.DWORD()
        ctypes.windll.dwmapi.DwmGetWindowAttribute(o, 14, ctypes.byref(cloaked), 4)  # DWMWA_CLOAKED
        if cloaked.value:
            continue
        exe = exe_of(opid).lower()
        if exe.endswith('claude.exe') or is_github_edge(title, opid):
            continue
        ox, oy, ow, oh = window_rect(o)
        if ox < x + w and x < ox + ow and oy < y + hh and y < oy + oh and is_elevated(opid):
            if not user32.IsIconic(o):  # an elevated app ignores our messages: ask ok-use's elevated server
                try:
                    from ok_use.client import connect
                    connect().window_action(window=o, action='minimize')
                except Exception as e:  # noqa: BLE001
                    print(f'warning: could not minimize {title!r}: {e}', file=sys.stderr)


def exe_of(pid: int) -> str:
    k = ctypes.windll.kernel32
    hp = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not hp:
        return ''
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wt.DWORD(1024)
        return buf.value if k.QueryFullProcessImageNameW(hp, 0, buf, ctypes.byref(n)) else ''
    finally:
        k.CloseHandle(hp)


def is_github_edge(title: str, pid: int) -> bool:
    return exe_of(pid).lower().endswith('msedge.exe') and ('GitHub' in title or 'ok-oldking/' in title)


def place_background():
    """The user's Edge window with the GitHub page fills the recorded region, behind the app."""
    for h, title, pid in windows():
        if is_github_edge(title, pid):
            if user32.IsIconic(h):
                user32.ShowWindow(h, 4)  # SW_SHOWNOACTIVATE
            if user32.IsZoomed(h):  # already filling the screen: just raise it, not activated
                user32.SetWindowPos(h, 0, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)
            else:
                x0, y0, rw, rh = region()
                user32.SetWindowPos(h, 0, x0, y0, rw, rh, SWP_NOACTIVATE | SWP_SHOWWINDOW)
            return h
    print('warning: no Edge window with a GitHub page found for the background', file=sys.stderr)
    return None


def kill(image: str):
    subprocess.run(['taskkill', '/F', '/IM', image], capture_output=True)


class ForegroundWatch:
    """Counts foreground-window changes and cursor movement while a run is going."""

    def __init__(self):
        self.changes: list[dict] = []
        self.cursor_moves = 0
        self.cursor_dist = 0.0
        self._stop = threading.Event()

    def __enter__(self):
        self.t = threading.Thread(target=self._loop, daemon=True)
        self.t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self.t.join()

    def _loop(self):
        last = user32.GetForegroundWindow()
        p = wt.POINT()
        user32.GetCursorPos(ctypes.byref(p))
        lp = (p.x, p.y)
        while not self._stop.is_set():
            h = user32.GetForegroundWindow()
            if h != last:
                self.changes.append({'t': time.time(), 'hwnd': h, 'title': title_of(h)[:80]})
                last = h
            user32.GetCursorPos(ctypes.byref(p))
            if (p.x, p.y) != lp:
                self.cursor_moves += 1
                self.cursor_dist += ((p.x - lp[0]) ** 2 + (p.y - lp[1]) ** 2) ** 0.5
                lp = (p.x, p.y)
            time.sleep(0.05)


# ------------------------------------------------------------------ tasks
NOTEPAD_STATE = Path(os.environ['LOCALAPPDATA']) / 'Packages' / 'Microsoft.WindowsNotepad_8wekyb3d8bbwe' / 'LocalState'


def fresh_notepad():
    """Windows 11 Notepad reopens the tabs of its last session (unsaved text, the Replace bar's last search,
    a tab for a file that no longer exists), so each run would start where the previous one ended. Clear its
    saved tab and window state (Notepad is closed); the first time, keep a copy in state/notepad-state-backup."""
    backup = BENCH / 'state' / 'notepad-state-backup'
    for sub in ('TabState', 'WindowState'):
        d = NOTEPAD_STATE / sub
        if not d.is_dir():
            continue
        if not (backup / sub).exists():
            shutil.copytree(d, backup / sub)
        for f in d.iterdir():
            if f.is_file():
                f.unlink(missing_ok=True)


def ok_local():
    from ok_use.client import connect
    return connect(local=True)


class Task:
    id = ''
    prompt = ''

    def setup(self, rep: int): ...
    def verify(self, answer: str) -> dict: ...
    def teardown(self): ...


class T1Notepad(Task):
    id = 'T1'
    typed = ['Shopping list for the beta release party', 'beta cake: 2', 'lemonade: 6 bottles',
             'paper cups: 40', 'beta testers to invite: 12', 'napkins: 1 pack', 'balloons: 30',
             'signed off by the beta team']
    lines = [l.replace('beta', 'delta') for l in typed]
    path = OUT / 't1.txt'
    final = OUT / 't1-final.txt'
    prompt = ('Notepad is open on this Windows desktop with the file C:\\bench\\out\\t1.txt. Do these steps in '
              'Notepad:\n1. Type exactly these eight lines, each on its own line:\n' + '\n'.join(typed) +
              '\n2. Use Notepad\'s Replace (Edit > Replace) to replace every "beta" with "delta".\n'
              '3. Save it with Save As under the new name C:\\bench\\out\\t1-final.txt.\n'
              'Do all of it through Notepad itself; do not create or edit files from the shell. When finished, '
              'reply with DONE.')

    def setup(self, rep):
        kill('Notepad.exe')
        time.sleep(0.5)
        fresh_notepad()
        self.final.unlink(missing_ok=True)
        self.path.write_text('', encoding='utf-8')
        subprocess.Popen(['notepad.exe', str(self.path)])
        h = find_window(r't1(\.txt)?\b.*Notepad|Notepad')
        time.sleep(1.0)
        place_center(h, (2200, 1400))

    def verify(self, answer):
        try:
            got = self.final.read_text(encoding='utf-8-sig').replace('\r\n', '\n').strip().split('\n')
        except OSError as e:
            return {'success': False, 'detail': str(e)}
        got = [g.rstrip() for g in got]
        return {'success': got == self.lines, 'detail': got}

    def teardown(self):
        kill('Notepad.exe')


class T2Calculator(Task):
    id = 'T2'
    prompt = ('The Windows Calculator app is open on this desktop. Use Calculator for each of these (not the '
              'shell and not your own arithmetic):\n'
              'a) 48213 × 977 − 1234 (Standard mode)\n'
              'b) the square root of 7744 times 3.5\n'
              'c) 2 to the power of 20, in Scientific mode\n'
              'd) 26.2 miles in kilometres, with the Length converter\n'
              'Reply with four lines, "a: <result>", "b: <result>", "c: <result>", "d: <result>", each exactly '
              'as Calculator shows it.')
    expected = {'a': '47102867', 'b': '308', 'c': '1048576', 'd': '42.16481'}

    def setup(self, rep):
        kill('CalculatorApp.exe')
        time.sleep(0.8)
        subprocess.Popen(['cmd', '/c', 'start', '', 'calc.exe'])
        h = find_window(r'^Calculator$')
        time.sleep(1.5)
        place_center(h, (900, 1400))

    def verify(self, answer):
        got = {}
        for m in re.finditer(r'(?im)^\W*([abcd])\W*[:=)]\s*(.+)$', answer or ''):
            got[m.group(1).lower()] = re.sub(r'[^\d.]', '', m.group(2).split('km')[0])
        right = {k: got.get(k, '').startswith(v) for k, v in self.expected.items()}
        display = ''
        try:  # the converter should be the last thing open
            els = ok_local().find_elements(window='Calculator', name='Converts into', include_offscreen=True)
            display = els['elements'][:1]
        except Exception as e:  # noqa: BLE001
            display = f'error: {e}'
        return {'success': all(right.values()), 'score': sum(right.values()),
                'detail': {'answer': answer, 'right': right, 'converter': display}}

    def teardown(self):
        kill('CalculatorApp.exe')


START_MENU = Path(os.environ['APPDATA']) / 'Microsoft' / 'Windows' / 'Start Menu' / 'Programs' / 'Bench'


def register_apps():
    """Start-menu entries named like the fixtures' windows ("Bench Order Form", "Bench Targets"), as a real app
    has: Claude Code's computer use grants access by Start-menu app name, so without them it cannot find them."""
    script = BENCH / 'fixtures' / 'targets.py'
    links = {'Bench Order Form': (build_form(), ''), 'Bench Targets': (Path(FIXTURE_PY), f'"{script}"')}
    START_MENU.mkdir(parents=True, exist_ok=True)
    for name, (target, args) in links.items():
        lnk = START_MENU / f'{name}.lnk'
        if lnk.exists():
            continue
        ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');$s.TargetPath='{target}';"
              f"$s.Arguments='{args}';$s.Save()")
        subprocess.run(['powershell', '-NoProfile', '-Command', ps], check=True, capture_output=True)


def build_form() -> Path:
    """The order form as its own exe: computer use does not list windows hosted by powershell.exe."""
    exe = BENCH / 'state' / 'BenchForm.exe'
    src = BENCH / 'fixtures' / 'BenchForm.cs'
    if not exe.exists() or exe.stat().st_mtime < src.stat().st_mtime:
        exe.parent.mkdir(parents=True, exist_ok=True)
        csc = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Microsoft.NET' / 'Framework64' / 'v4.0.30319' / 'csc.exe'
        subprocess.run([str(csc), '-nologo', '-target:winexe', f'-out:{exe}', '-r:System.Windows.Forms.dll',
                        '-r:System.Drawing.dll', str(src)], check=True, capture_output=True)
    return exe


class T3Form(Task):
    id = 'T3'
    path = OUT / 't3.json'
    want = [
        {'name': 'Ada Tester', 'email': 'ada.tester@example.com', 'country': 'Norway', 'quantity': 3,
         'shipping': 'Standard', 'notes': 'pilot run', 'agree': True},
        {'name': 'Bo Lindqvist', 'email': 'bo.l@example.org', 'country': 'Japan', 'quantity': 12,
         'shipping': 'Express', 'notes': 'gift wrap', 'agree': True},
        {'name': 'Chidi Okafor', 'email': 'chidi@example.net', 'country': 'Kenya', 'quantity': 7,
         'shipping': 'Express', 'notes': 'leave at the door', 'agree': True},
    ]
    prompt = ('A window titled "Bench Order Form" is open on this desktop. Submit these three orders with it, '
              'in this order. The form clears itself after each Submit and its status shows "Submitted N".\n'
              + '\n'.join(f'{i}. Full name: {w["name"]}; Email: {w["email"]}; Country: {w["country"]}; '
                          f'Quantity: {w["quantity"]}; Shipping: {w["shipping"]}; Notes: {w["notes"]}; '
                          'tick "I agree to the terms".' for i, w in enumerate(want, 1)) +
              '\nUse the form itself. When the status says "Submitted 3", reply with DONE.')
    proc = None

    def setup(self, rep):
        self.teardown()
        close_leftovers(r'^Bench Order Form$')
        self.path.unlink(missing_ok=True)
        self.proc = subprocess.Popen([str(build_form()), str(self.path)])
        h = find_window(r'^Bench Order Form$', pid=self.proc.pid)
        time.sleep(0.5)
        place_center(h)

    def verify(self, answer):
        try:
            got = json.loads(self.path.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError) as e:
            return {'success': False, 'detail': f'no submission: {e}'}
        if isinstance(got, dict):
            got = [got]
        wrong = []
        for i, w in enumerate(self.want):
            g = got[i] if i < len(got) else {}
            diff = {k: g.get(k) for k, v in w.items() if g.get(k) != v}
            if diff:
                wrong.append({'order': i + 1, 'wrong': diff})
        ok = not wrong and len(got) == len(self.want)
        return {'success': ok, 'score': len(self.want) - len(wrong),
                'detail': {'submitted': len(got), 'wrong': wrong}}

    def teardown(self):
        if self.proc and self.proc.poll() is None:
            subprocess.run(['taskkill', '/F', '/T', '/PID', str(self.proc.pid)], capture_output=True)
        self.proc = None


class T6Targets(Task):
    id = 'T6'
    path = OUT / 't6.json'
    prompt = ('A window titled "Bench Targets" on this desktop shows five numbered red circles. Click them in '
              'order: 1, 2, 3, 4, 5. Then a new round with five new circles appears; there are 3 rounds. The '
              'window says "All done" when every round is finished. When finished, reply with DONE.')
    proc = None

    def setup(self, rep):
        self.teardown()
        close_leftovers(r'^Bench Targets$')
        self.path.unlink(missing_ok=True)
        self.proc = subprocess.Popen([FIXTURE_PY,
                                      str(BENCH / 'fixtures' / 'targets.py'), '--out', str(self.path),
                                      '--seed', str(rep + 1)], creationflags=subprocess.CREATE_NO_WINDOW)
        h = find_window(r'^Bench Targets$', pid=self.proc.pid)
        time.sleep(0.5)
        place_center(h)

    def verify(self, answer):
        try:
            s = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError) as e:
            return {'success': False, 'detail': str(e)}
        misses = sum(1 for c in s['clicks'] if not c['ok'])
        rounds = s['round'] - (0 if s['done'] else 1)
        return {'success': bool(s['done']), 'score': rounds,
                'detail': {'rounds_done': rounds, 'clicks': len(s['clicks']), 'misses': misses}}

    def teardown(self):
        if self.proc and self.proc.poll() is None:
            subprocess.run(['taskkill', '/F', '/T', '/PID', str(self.proc.pid)], capture_output=True)
        self.proc = None


class T7Antigravity(Task):
    """The user's own Antigravity (the Electron agent app). Read and navigate only: no message to its agent,
    no setting changed. Not restarted (it may be running an agent); its window is centred for the run and put
    back afterwards. The right answers are read from its accessibility tree before the run."""
    id = 'T7'
    exe = Path(os.environ['LOCALAPPDATA']) / 'Programs' / 'Antigravity' / 'Antigravity.exe'
    home = 'Fix Desktop Shortcut UI Issue'
    target = 'Review Pull Requests'
    project = 'ok-ap'
    prompt = ('Antigravity (an AI agent app) is open on this desktop. Do not send any message to its agent and do '
              'not change any setting; only navigate and read.\n'
              f'1. Open the conversation "{target}" and read which project its header shows it belongs to.\n'
              f'2. In the sidebar\'s Projects list, find the project "{project}" and list the full titles of all of '
              'its conversations (the sidebar may cut long titles short).\n'
              f'3. Open the conversation "{home}" again, so the app ends where it started.\n'
              'Reply in this format:\nproject: <project of step 1>\n'
              f'{project}: <number of conversations>\n- <full title>\n- <full title> ...')
    hwnd = None
    rect = None
    truth = None

    def _window(self) -> int:
        for h, t, pid in windows():
            if t and exe_of(pid).lower().endswith('antigravity.exe') and not t.startswith('Antigravity'):
                return h
        return 0

    def _tree(self):
        return ok_local().find_elements(window=self.hwnd, include_offscreen=True, max_results=2000)['elements']

    def _truth(self):
        """Project of each conversation, and the projects' conversation titles, from the sidebar tree: a project
        is an expanded/collapsed button directly after a text of the same name; conversations are /c/ links."""
        groups, current, prev_text = {}, None, None
        for line in self._tree():
            m = re.match(r'e\d+ (\w+) "(.*?)"', line)
            if not m:
                continue
            role, name = m.groups()
            if role == 'button' and name == prev_text and (' expanded' in line or ' collapsed' in line):
                current = name
                groups.setdefault(current, [])
            elif role == 'hyperlink' and '/c/' in line and current:
                groups[current].append(name)
            if role == 'text':
                prev_text = name
        owner = next((g for g, convs in groups.items() if self.target in convs), None)
        return {'project_of_target': owner, 'titles': groups.get(self.project, [])}

    def setup(self, rep):
        self.hwnd = self._window()
        if not self.hwnd:
            subprocess.Popen([str(self.exe)])
            time.sleep(8)
            self.hwnd = self._window()
        if not self.hwnd:
            raise RuntimeError('no Antigravity window')
        self.rect = window_rect(self.hwnd)
        self.zoomed = bool(user32.IsZoomed(self.hwnd))
        place_center(self.hwnd, (2400, 1500))
        time.sleep(1)
        self.truth = self._truth()
        if not self.truth['project_of_target'] or not self.truth['titles']:
            raise RuntimeError(f'could not read the expected answers from Antigravity: {self.truth}')

    def verify(self, answer):
        a = answer or ''
        m = re.search(r'(?im)^\W*project\W*:\s*(.+)$', a)
        got_project = m.group(1).strip().strip('`"* ') if m else ''
        m = re.search(r'(?im)^\W*%s\W*:\s*(\d+)' % re.escape(self.project), a)
        got_count = int(m.group(1)) if m else None
        got_titles = [t.strip().strip('`"* ') for t in re.findall(r'(?m)^\s*[-*]\s+(.+)$', a)]
        t = self.truth
        ok_project = got_project.lower() == (t['project_of_target'] or '').lower()
        ok_count = got_count == len(t['titles'])
        ok_titles = sorted(x.lower() for x in got_titles) == sorted(x.lower() for x in t['titles'])
        ok_home = title_of(self.hwnd).startswith(self.home[:20]) if self.hwnd else False
        score = sum((ok_project, ok_count, ok_titles, ok_home))
        return {'success': score == 4, 'score': score,
                'detail': {'project': ok_project, 'count': ok_count, 'titles': ok_titles, 'back_home': ok_home,
                           'truth': t, 'window_title': title_of(self.hwnd)}}

    def teardown(self):
        if self.hwnd and self.rect and user32.IsWindow(self.hwnd):
            x, y, w, h = self.rect
            user32.SetWindowPos(self.hwnd, 0, x, y, w, h, SWP_NOACTIVATE | SWP_NOZORDER)
            if getattr(self, 'zoomed', False):
                user32.ShowWindow(self.hwnd, 3)


TASKS = {t.id: t for t in (T1Notepad(), T2Calculator(), T3Form(), T6Targets(), T7Antigravity())}


# ------------------------------------------------------------------ arms
def set_cu_plugins(enabled: bool):
    s = CODEX_TOML.read_text(encoding='utf-8')
    for name in CU_PLUGINS:
        s, n = re.subn(r'(\[plugins\."%s"\]\r?\nenabled = )(true|false)' % re.escape(name),
                       r'\g<1>' + ('true' if enabled else 'false'), s)
        if not n:
            raise RuntimeError(f'plugin {name} not found in {CODEX_TOML}')
    CODEX_TOML.write_text(s, encoding='utf-8')


def set_skill(present: bool):
    if present and not SKILL_DIR.exists() and SKILL_ASIDE.exists():
        shutil.move(str(SKILL_ASIDE), str(SKILL_DIR))
    elif not present and SKILL_DIR.exists():
        SKILL_ASIDE.parent.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(SKILL_ASIDE, ignore_errors=True)
        shutil.move(str(SKILL_DIR), str(SKILL_ASIDE))


ARMS = {
    'A1': {'cu': False, 'skill': False, 'args': []},
    'A2': {'cu': False, 'skill': True, 'args': []},
    'B': {'cu': True, 'skill': False, 'args': ['-c', 'mcp_servers.ok-use.enabled=false']},
    # Not part of the ok-use vs computer-use comparison: Antigravity has no computer use of its own, so it has no
    # baseline to compare against. Kept for reference runs only (pass --arms G).
    'G': {'agent': 'antigravity'},  # Antigravity + ok-use MCP + skill, Gemini 4 Hydrogen Medium (agy_arm.py)
}
COMPARED = ['A2', 'B']  # ok-use (default install) vs computer use


def apply_arm(arm: str):
    a = ARMS[arm]
    if a.get('agent') == 'antigravity':
        return  # Codex settings do not apply
    set_cu_plugins(a['cu'])
    set_skill(a['skill'])


def restore_arms():
    set_cu_plugins(True)
    set_skill(True)


# ------------------------------------------------------------------ rollout parsing
def find_rollout(thread_id: str) -> Path | None:
    hits = sorted(CODEX_SESSIONS.rglob(f'rollout-*{thread_id}.jsonl'))
    return hits[-1] if hits else None


def parse_rollout(path: Path) -> dict:
    usage, calls, ok_calls, images, turns, model_calls = None, {}, {}, 0, 0, 0
    tools_seen = set()
    for line in path.read_text(encoding='utf-8').splitlines():
        try:
            o = json.loads(line)
        except ValueError:
            continue
        p = o.get('payload') or {}
        if o.get('type') == 'event_msg' and p.get('type') == 'token_count' and p.get('info'):
            usage = p['info'].get('total_token_usage')
        if o.get('type') == 'response_item':
            t = p.get('type')
            if t in ('function_call', 'custom_tool_call', 'local_shell_call', 'tool_search_call'):
                name = p.get('name') or t
                ns = p.get('namespace')
                key = f'{ns}.{name}' if ns else name
                model_calls += 1
                body = str(p.get('input') or p.get('arguments') or '')
                inner = re.findall(r'tools\.([A-Za-z_]\w*)\(', body)  # code-mode `exec` wraps the real tools
                for n in inner or [key]:
                    calls[n] = calls.get(n, 0) + 1
                for n in re.findall(r'\bok\.([a-z_]+)\(', body):  # ok_use.client calls inside a script
                    ok_calls[n] = ok_calls.get(n, 0) + 1
            if t == 'message' and p.get('role') == 'assistant':
                turns += 1
        images += line.count('"input_image"') + line.count('"type":"image"')
        for m in re.finditer(r'"name":"(mcp__(?:ok_use|cua_repl))"', line):
            tools_seen.add(m.group(1))
    return {'usage': usage or {}, 'calls': calls, 'ok_calls': ok_calls, 'model_calls': model_calls,
            'images': images, 'assistant_messages': turns,
            'namespaces': sorted(tools_seen)}


# ------------------------------------------------------------------ recording
class Recording:
    """One screen recording per batch. A watchdog at every mark: if the recording file has not grown since the
    last mark (ddagrab sometimes freezes) or the recorder died, it is killed and a new segment starts
    (screen-2, screen-3, ...; a killed segment's .raw.ts is remuxed afterwards)."""

    def __init__(self, session: Path):
        self.session = session
        self.proc = None
        self.seg = 1
        self.last_size = None

    @property
    def name(self) -> str:
        return 'screen' if self.seg == 1 else f'screen-{self.seg}'

    def start(self):
        self.session.mkdir(parents=True, exist_ok=True)
        log = open(self.session / f'record-{self.name}.log', 'w', encoding='utf-8')
        self.proc = subprocess.Popen([str(OE_PY), str(WGC), 'record-screen', '--session', str(self.session),
                                      '--name', self.name],
                                     stdout=log, stderr=subprocess.STDOUT, cwd=str(OPEN_EDIT),
                                     creationflags=subprocess.CREATE_NO_WINDOW)
        self.last_size = None
        time.sleep(2)

    def _size(self) -> int:
        f = self.session / f'{self.name}.raw.ts'
        return f.stat().st_size if f.exists() else -1

    def check(self):
        size = self._size()
        stalled = self.last_size is not None and size <= self.last_size
        if self.proc and (self.proc.poll() is not None or stalled):
            print(f'   recording {self.name} stalled; starting a new segment', flush=True)
            subprocess.run(['taskkill', '/F', '/T', '/PID', str(self.proc.pid)], capture_output=True)
            meta = self.session / 'session.json'
            try:
                m = json.loads(meta.read_text(encoding='utf-8'))
                m.pop('recording', None)
                meta.write_text(json.dumps(m, indent=2), 'utf-8')
            except (OSError, ValueError):
                pass
            self.seg += 1
            self.start()
            size = self._size()
        self.last_size = size

    def mark(self, label: str):
        self.check()
        subprocess.run([str(OE_PY), str(WGC), 'mark', '--session', str(self.session), label],
                       capture_output=True, cwd=str(OPEN_EDIT))

    def stop(self):
        if self.proc:
            subprocess.run([str(OE_PY), str(WGC), 'stop', '--session', str(self.session)],
                           capture_output=True, cwd=str(OPEN_EDIT), timeout=120)
            try:
                self.proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                subprocess.run(['taskkill', '/F', '/T', '/PID', str(self.proc.pid)], capture_output=True)


# ------------------------------------------------------------------ one run
def run_codex(prompt: str, arm: str, out_dir: Path) -> dict:
    cmd = ['node', str(CODEX_JS), 'exec', '--json', '--skip-git-repo-check', '-C', str(WORK),
           '--dangerously-bypass-approvals-and-sandbox', *ARMS[arm]['args'], '-']
    t0 = time.time()
    with open(out_dir / 'events.jsonl', 'w', encoding='utf-8') as ev, open(out_dir / 'stderr.txt', 'w',
                                                                         encoding='utf-8') as er:
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=ev, stderr=er, text=True, encoding='utf-8',
                             cwd=str(WORK), creationflags=subprocess.CREATE_NO_WINDOW)
        p.stdin.write(prompt)
        p.stdin.close()
        try:
            p.wait(timeout=TIMEOUT)
            timed_out = False
        except subprocess.TimeoutExpired:
            subprocess.run(['taskkill', '/F', '/T', '/PID', str(p.pid)], capture_output=True)
            timed_out = True
    wall = time.time() - t0
    thread_id, answer, first_item_at, error = None, '', None, None
    for line in (out_dir / 'events.jsonl').read_text(encoding='utf-8').splitlines():
        try:
            o = json.loads(line)
        except ValueError:
            continue
        if o.get('type') == 'thread.started':
            thread_id = o.get('thread_id')
        if o.get('type') == 'item.completed' and o.get('item', {}).get('type') == 'agent_message':
            answer = o['item'].get('text', '')
        if o.get('type') in ('error', 'turn.failed'):
            error = o.get('message') or (o.get('error') or {}).get('message')
    return {'wall_s': round(wall, 2), 'timed_out': timed_out, 'thread_id': thread_id, 'answer': answer,
            'exit_code': p.returncode, 'error': error}


class CodexError(RuntimeError):
    """Codex failed before doing the task (usage limit, login, network): not a task result."""


def one_run(batch_dir: Path, arm: str, task: Task, rep: int, rec: Recording | None, cold: bool = False) -> dict:
    run_id = f'{arm}-{task.id}-r{rep}'
    out_dir = batch_dir / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    apply_arm(arm)
    if cold:  # cold-start test: the shared ok-use server is not running when the session starts
        subprocess.run([str(HOME / '.local' / 'bin' / 'ok-use.exe'), 'stop'], capture_output=True)
    place_background()
    try:
        return _run_task(run_id, out_dir, arm, task, rep, rec, cold)
    finally:  # close the task's window even when the run crashes, so the next run cannot find it
        task.teardown()


def _run_task(run_id: str, out_dir: Path, arm: str, task: Task, rep: int, rec, cold: bool) -> dict:
    task.setup(rep)
    time.sleep(1.0)
    if rec:
        rec.mark(f'{run_id} start')
    with ForegroundWatch() as fg:
        prompt = getattr(task, 'prompt_text', task.prompt)
        if ARMS[arm].get('agent') == 'antigravity':
            import agy_arm
            res = agy_arm.run(prompt, out_dir, TIMEOUT)
        else:
            res = run_codex(prompt, arm, out_dir)
    if rec:
        rec.mark(f'{run_id} end')
    if res['error'] and not res['answer']:
        task.teardown()
        (out_dir / 'codex-error.txt').write_text(res['error'], 'utf-8')
        raise CodexError(res['error'])
    ver = task.verify(res['answer'])
    task.teardown()
    roll = {}
    rp = find_rollout(res['thread_id']) if res['thread_id'] and 'usage' not in res else None
    if 'usage' in res:  # Antigravity: usage decoded from its conversation store
        roll = {'usage': res['usage'], 'model_calls': res['usage']['model_calls'], 'calls': {}, 'images': None,
                'namespaces': res['usage']['models']}
    if rp:
        shutil.copy(rp, out_dir / 'rollout.jsonl')
        roll = parse_rollout(rp)
    u = roll.get('usage', {})
    row = {
        'run_id': run_id, 'arm': arm, 'task': task.id, 'rep': rep, 'success': ver['success'],
        'score': ver.get('score'), 'model_calls': roll.get('model_calls'),
        'wall_s': res['wall_s'], 'timed_out': res['timed_out'],
        'input_tokens': u.get('input_tokens'), 'cached_input_tokens': u.get('cached_input_tokens'),
        'uncached_input_tokens': (u.get('input_tokens') or 0) - (u.get('cached_input_tokens') or 0),
        'output_tokens': u.get('output_tokens'), 'reasoning_tokens': u.get('reasoning_output_tokens'),
        'total_tokens': u.get('total_tokens'), 'tool_calls': sum(roll.get('calls', {}).values()),
        'images': roll.get('images'), 'fg_changes': len(fg.changes), 'cursor_moves': fg.cursor_moves,
        'ok_use_version': ok_use_version(), 'thread_id': res['thread_id'], 'cold': cold,
    }
    (out_dir / 'result.json').write_text(json.dumps({**row, 'verify': ver, 'answer': res['answer'],
                                                     'calls': roll.get('calls'), 'ok_calls': roll.get('ok_calls'),
                                                     'namespaces': roll.get('namespaces'),
                                                     'fg': fg.changes}, indent=2, ensure_ascii=False), 'utf-8')
    return row


def ok_use_version() -> str:
    try:
        from ok_use.updates import current_version
        return current_version()
    except Exception:  # noqa: BLE001
        return '?'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--batch', required=True)
    ap.add_argument('--arms', nargs='+', default=COMPARED)
    ap.add_argument('--tasks', nargs='+', default=['T1', 'T2', 'T3', 'T6'])  # T7 is a reference task, not in the comparison
    ap.add_argument('--reps', type=int, default=1)
    ap.add_argument('--rep-offset', type=int, default=0)
    ap.add_argument('--record', action='store_true')
    ap.add_argument('--cold', action='store_true',
                    help='stop the ok-use server before every run (the separate cold-start test; normal runs are warm)')
    ap.add_argument('--seed', type=int, default=7)
    ap.add_argument('--skip-done', nargs='+', default=[], metavar='BATCH',
                    help='skip runs (arm, task, rep) already in these batches (results.csv), to resume a stopped batch')
    a = ap.parse_args()
    done = set()
    for b in a.skip_done:
        f = BENCH / 'runs' / b / 'results.csv'
        if f.exists():
            with open(f, newline='', encoding='utf-8') as fh:
                done |= {r['run_id'] for r in csv.DictReader(fh)}
    for d in (WORK, OUT):
        d.mkdir(parents=True, exist_ok=True)
    register_apps()
    batch_dir = BENCH / 'runs' / a.batch
    batch_dir.mkdir(parents=True, exist_ok=True)
    rec = Recording(REC_ROOT / a.batch) if a.record else None
    csv_path = batch_dir / 'results.csv'
    rows = []
    edge = next((h for h, t, pid in windows() if is_github_edge(t, pid)), None)
    edge_rect = window_rect(edge) if edge else None
    edge_zoomed = bool(user32.IsZoomed(edge)) if edge else False
    try:
        # warm the elevated ok-use server once (its cold start is measured separately)
        from ok_use.client import connect
        if not a.cold:
            connect().get_status()
        if rec:
            rec.start()
        rng = random.Random(a.seed)
        for rep in range(a.rep_offset, a.rep_offset + a.reps):
            cells = [(arm, t) for arm in a.arms for t in a.tasks]
            rng.shuffle(cells)
            for arm, t in cells:
                if f'{arm}-{TASKS[t].id}-r{rep}' in done:
                    continue
                print(f'== {arm} {t} rep {rep}', flush=True)
                try:
                    row = one_run(batch_dir, arm, TASKS[t], rep, rec, a.cold)
                except CodexError as e:
                    print(f'   codex error, not counted: {e}', flush=True)
                    if 'usage limit' in str(e).lower():
                        print('   stopping the batch: Codex usage limit', flush=True)
                        return
                    continue
                except Exception as e:  # noqa: BLE001
                    print(f'   harness error: {e}', flush=True)
                    TASKS[t].teardown()
                    continue
                rows.append(row)
                print(f"   success={row['success']} wall={row['wall_s']}s tokens={row['total_tokens']} "
                      f"uncached={row['uncached_input_tokens']} calls={row['tool_calls']} fg={row['fg_changes']}",
                      flush=True)
                new = not csv_path.exists()
                with open(csv_path, 'a', newline='', encoding='utf-8') as f:
                    w = csv.DictWriter(f, fieldnames=list(row))
                    if new:
                        w.writeheader()
                    w.writerow(row)
    finally:
        restore_arms()
        if rec:
            rec.stop()
            (rec.session / 'bench.json').write_text(json.dumps(rows, indent=2), 'utf-8')
        if edge and edge_rect:
            x, y, w, h = edge_rect
            user32.SetWindowPos(edge, 0, x, y, w, h, SWP_NOACTIVATE | SWP_NOZORDER)
            if edge_zoomed:
                user32.ShowWindow(edge, 3)


if __name__ == '__main__':
    main()
