import unittest
from unittest import mock

from ok_use import advisor, control, server
from ok_use import win32 as real_win32


class _FakeUser32:
    def __init__(self, ancestors=None):
        self.ancestors = ancestors if ancestors is not None else {}
        self.calls = []

    def IsWindowVisible(self, hwnd):
        return 1

    def IsIconic(self, hwnd):
        return 0

    def IsZoomed(self, hwnd):
        return 0

    def IsWindowEnabled(self, hwnd):
        return 1

    def GetWindowLongPtrW(self, hwnd, idx):
        return 0

    def GetSystemMetrics(self, idx):
        return 4

    def GetAncestor(self, hwnd, flag):
        self.calls.append(('GetAncestor', hwnd, flag))
        return self.ancestors.get(hwnd, hwnd)


class _FakeWin32:
    WinError = real_win32.WinError
    BUTTON_MSGS = real_win32.BUTTON_MSGS
    WM_MOUSEMOVE = real_win32.WM_MOUSEMOVE
    WM_KEYDOWN = real_win32.WM_KEYDOWN
    WM_KEYUP = real_win32.WM_KEYUP
    WM_CHAR = real_win32.WM_CHAR
    WM_SYSKEYDOWN = real_win32.WM_SYSKEYDOWN
    WM_SYSKEYUP = real_win32.WM_SYSKEYUP
    WM_MOUSEWHEEL = real_win32.WM_MOUSEWHEEL
    WM_MOUSEHWHEEL = real_win32.WM_MOUSEHWHEEL
    WM_SETTEXT = real_win32.WM_SETTEXT
    WM_CLOSE = real_win32.WM_CLOSE
    WM_ACTIVATE = 0x0006
    WA_INACTIVE = 0
    WA_ACTIVE = 1
    GA_ROOT = real_win32.GA_ROOT
    KEY_HOLD = real_win32.KEY_HOLD
    CHORD_GAP = real_win32.CHORD_GAP
    MODIFIER_VKS = real_win32.MODIFIER_VKS
    EXTENDED_VKS = real_win32.EXTENDED_VKS
    VK = real_win32.VK
    make_lparam = staticmethod(real_win32.make_lparam)
    _utf16 = staticmethod(real_win32._utf16)

    def __init__(self, *, fg=9999, cursor=(15, 25), dpi_factor=1.0, ancestors=None):
        self.user32 = _FakeUser32(
            ancestors if ancestors is not None else {2001: 2001, 2002: 2001, 2003: 2001, 3001: 3001, 3002: 3001}
        )
        self._fg = fg
        self._cursor = cursor
        self._dpi_factor = dpi_factor
        self.events = []
        self.post_hook = None
        self.sync_hook = None

    def process_token_info(self, pid=None):
        return {'elevated': False, 'integrity': 'medium'}

    def is_window(self, hwnd):
        return hwnd in (2001, 2002, 2003, 2004, 3001, 3002)

    def window_pid(self, hwnd):
        return (4321, 8765)

    def window_text(self, hwnd):
        return 'Unity Game' if hwnd == 2004 else 'Target Window'

    def window_rect(self, hwnd):
        return (100, 200, 800, 600)

    def is_topmost(self, hwnd):
        return False

    def class_name(self, hwnd):
        return {
            2001: 'MainWindow',
            2002: 'ChildSurface',
            2003: 'EditBox',
            2004: 'UnityWndClass',
            3001: 'ParentRoot',
            3002: 'ChildPanel',
        }.get(hwnd, 'Unknown')

    def client_rect(self, hwnd):
        return (100, 200, 800, 600)

    def window_dpi_factor(self, hwnd):
        return self._dpi_factor

    def deepest_child(self, hwnd, cx, cy):
        return (2002, cx - 10, cy - 20)

    def focused_control(self, hwnd):
        return 2003

    def foreground_window(self):
        self.events.append(('foreground_window', self._fg))
        return self._fg

    def cursor_pos(self):
        self.events.append(('cursor_pos', self._cursor))
        return self._cursor

    def set_cursor_pos(self, x, y):
        self._cursor = (x, y)
        self.events.append(('set_cursor_pos', x, y))

    def focus_window(self, hwnd):
        self.events.append(('focus_window', hwnd))
        return True

    def post(self, hwnd, msg, wparam=0, lparam=0):
        self.events.append(('post', hwnd, msg, wparam, lparam))
        if self.post_hook is not None:
            self.post_hook(self, hwnd, msg, wparam, lparam)

    def _sync_thread(self, hwnd, timeout_ms=250):
        self.events.append(('_sync_thread', hwnd))
        if self.sync_hook is not None:
            self.sync_hook(self, hwnd)

    def parse_keys(self, combo):
        combo = combo.strip()
        parts = [combo] if combo == '+' else [p for p in combo.replace(' ', '').split('+') if p] or ['+']
        vks = []
        for part in parts:
            name = part.lower()
            if name in self.VK:
                vks.append(self.VK[name])
            elif len(part) == 1 and part.isascii() and part.isalpha():
                if part.isupper():
                    vks.append(0x10)
                vks.append(ord(part.upper()))
            elif len(part) == 1 and part.isdigit():
                vks.append(ord(part))
            elif name.startswith('0x'):
                vks.append(int(name, 16))
            else:
                raise ValueError(f'unknown key {part!r}')
        return vks

    def key_lparam(self, vk, up, alt=False):
        scan = vk & 0xFF
        lp = 1 | (scan << 16)
        if vk in self.EXTENDED_VKS:
            lp |= 1 << 24
        if alt:
            lp |= 1 << 29
        if up:
            lp |= (1 << 30) | (1 << 31)
        return lp

    def _key_input(self, vk, up, scan=0, unicode=False):
        return ('key_input', vk, up, scan if unicode else (vk & 0xFF), unicode)

    def _mouse_input(self, flags, dx=0, dy=0, data=0):
        return ('mouse_input', flags, dx, dy, data)

    def _send_inputs(self, inputs):
        if not inputs:
            return
        self.events.append(('_send_inputs', list(inputs)))

    def mouse_move(self, x, y):
        self._cursor = (x, y)
        self._send_inputs([('abs_move', x, y)])

    def mouse_button(self, button, down):
        self._send_inputs([('mouse_button', button, down)])

    def mouse_wheel(self, dy=0, dx=0):
        self._send_inputs([('mouse_wheel', dy, dx)])

    def key_events(self, vks_down, repeat=1, hold=0.0):
        for _ in range(repeat):
            for vk in vks_down:
                self._send_inputs([self._key_input(vk, False)])
            for vk in reversed(vks_down):
                self._send_inputs([self._key_input(vk, True)])

    def needs_paced_typing(self, focus):
        return False

    def type_unicode(self, text, focus=None, paced=False):
        self._send_inputs([('type_unicode', text, focus, paced)])

    def record_sleep(self, secs):
        self.events.append(('sleep', secs))


class TestBackgroundActivateContracts(unittest.TestCase):
    def setUp(self):
        self.fake_w = _FakeWin32()
        self.patch_w = mock.patch.object(control, 'w', self.fake_w)
        self.patch_sleep = mock.patch.object(
            control.time, 'sleep', side_effect=self.fake_w.record_sleep
        )
        self.patch_w.start()
        self.patch_sleep.start()
        self.addCleanup(self.patch_w.stop)
        self.addCleanup(self.patch_sleep.stop)
        self.desk = control.Desktop()

    def _assert_no_foreground_apis(self):
        self.assertEqual([e for e in self.fake_w.events if e[0] == 'focus_window'], [])
        self.assertEqual([e for e in self.fake_w.events if e[0] == '_send_inputs'], [])

    def _find_event(self, pred, start=0):
        for idx in range(start, len(self.fake_w.events)):
            if pred(self.fake_w.events[idx]):
                return idx
        self.fail(f'Expected event not found after index {start}: {self.fake_w.events}')

    def test_constants_win32_api_and_requires_hwnd(self):
        self.assertIn('background_activate', control.MODES)
        self.assertEqual(getattr(real_win32, 'WM_ACTIVATE', None), 0x0006)
        self.assertEqual(getattr(real_win32, 'WA_INACTIVE', None), 0)
        self.assertEqual(getattr(real_win32, 'WA_ACTIVE', None), 1)
        self.assertTrue(callable(getattr(real_win32, 'set_cursor_pos', None)))

        with mock.patch.object(real_win32.user32, 'SetCursorPos', return_value=1) as mock_set_pos:
            real_win32.set_cursor_pos(123, 456)
            mock_set_pos.assert_called_once_with(123, 456)

        with self.assertRaises(ValueError):
            self.desk.click(10, 20, window=None, mode='background_activate')
        with self.assertRaises(ValueError):
            self.desk.key('enter', window=None, mode='background_activate')

    def test_single_click_lifecycle_and_getancestor_fallback(self):
        # Also verify GetAncestor returning 0 falls back to hwnd itself.
        self.fake_w.user32.ancestors[2001] = 0
        res = self.desk.click(50, 60, button='left', clicks=1, window=2001, mode='background_activate')
        self.assertEqual(res['mode'], 'background_activate')
        self.assertIn(('GetAncestor', 2001, real_win32.GA_ROOT), self.fake_w.user32.calls)
        self._assert_no_foreground_apis()

        lp = real_win32.make_lparam(40, 40)
        i_fg = self._find_event(lambda e: e[0] == 'foreground_window')
        i_act = self._find_event(lambda e: e[0] == 'post' and e[1] == 2001 and e[2] == 0x0006 and e[3] == 1)
        i_cur = self._find_event(lambda e: e == ('set_cursor_pos', 150, 260))
        i_mm = self._find_event(lambda e: e == ('post', 2002, real_win32.WM_MOUSEMOVE, 0, lp))
        i_dn = self._find_event(lambda e: e == ('post', 2002, 0x201, 0x1, lp))
        i_slp = self._find_event(lambda e: e[0] == 'sleep' and e[1] >= real_win32.KEY_HOLD, start=i_dn + 1)
        i_up = self._find_event(lambda e: e == ('post', 2002, 0x202, 0x0, lp), start=i_slp + 1)
        i_sync = self._find_event(lambda e: e == ('_sync_thread', 2002), start=i_up + 1)
        i_deact = self._find_event(
            lambda e: e[0] == 'post' and e[1] == 2001 and e[2] == 0x0006 and e[3] == 0,
            start=i_sync + 1,
        )
        i_rest = self._find_event(lambda e: e == ('set_cursor_pos', 15, 25), start=i_sync + 1)
        self.assertLess(i_fg, i_act)
        self.assertLess(i_act, i_cur)
        self.assertLess(i_cur, i_mm)
        self.assertLess(i_mm, i_dn)
        self.assertLess(i_dn, i_slp)
        self.assertLess(i_slp, i_up)
        self.assertLess(i_up, i_sync)
        self.assertLess(i_sync, i_deact)
        self.assertLess(i_sync, i_rest)

    def test_double_click_lifecycle(self):
        res = self.desk.click(50, 60, button='left', clicks=2, window=2001, mode='background_activate')
        self.assertEqual(res['mode'], 'background_activate')
        self._assert_no_foreground_apis()

        lp = real_win32.make_lparam(40, 40)
        i_act = self._find_event(lambda e: e[0] == 'post' and e[1] == 2001 and e[2] == 0x0006 and e[3] == 1)
        i_cur = self._find_event(lambda e: e == ('set_cursor_pos', 150, 260), start=i_act + 1)
        i_mm = self._find_event(lambda e: e == ('post', 2002, real_win32.WM_MOUSEMOVE, 0, lp), start=i_cur + 1)
        i_dn1 = self._find_event(lambda e: e == ('post', 2002, 0x201, 0x1, lp), start=i_mm + 1)
        i_slp1 = self._find_event(lambda e: e[0] == 'sleep' and e[1] >= 0.03, start=i_dn1 + 1)
        i_up1 = self._find_event(lambda e: e == ('post', 2002, 0x202, 0x0, lp), start=i_slp1 + 1)
        i_dbl = self._find_event(lambda e: e == ('post', 2002, 0x203, 0x1, lp), start=i_up1 + 1)
        i_slp2 = self._find_event(lambda e: e[0] == 'sleep' and e[1] >= 0.03, start=i_dbl + 1)
        i_up2 = self._find_event(lambda e: e == ('post', 2002, 0x202, 0x0, lp), start=i_slp2 + 1)
        i_sync = self._find_event(lambda e: e == ('_sync_thread', 2002), start=i_up2 + 1)
        self._find_event(
            lambda e: e[0] == 'post' and e[1] == 2001 and e[2] == 0x0006 and e[3] == 0,
            start=i_sync + 1,
        )
        self._find_event(lambda e: e == ('set_cursor_pos', 15, 25), start=i_sync + 1)

    def test_child_hwnd_resolves_root_for_activate_and_foreground_check(self):
        # Foreground is neither child (3002) nor parent root (3001): activates parent root 3001.
        self.fake_w._fg = 9999
        self.desk.click(50, 60, window=3002, mode='background_activate')
        wm_activates = [e for e in self.fake_w.events if e[0] == 'post' and e[2] == 0x0006]
        self.assertEqual([(e[1], e[3]) for e in wm_activates], [(3001, 1), (3001, 0)])

        # Foreground is parent root 3001 even though target passed is child 3002: skips WM_ACTIVATE.
        self.fake_w.events.clear()
        self.fake_w._fg = 3001
        self.desk.click(50, 60, window=3002, mode='background_activate')
        wm_activates = [e for e in self.fake_w.events if e[0] == 'post' and e[2] == 0x0006]
        self.assertEqual(wm_activates, [])

    def test_already_foreground_skips_wm_activate_but_clicks(self):
        self.fake_w._fg = 2001
        self.desk.click(50, 60, window=2001, mode='background_activate')
        self._assert_no_foreground_apis()

        wm_activates = [e for e in self.fake_w.events if e[0] == 'post' and e[2] == 0x0006]
        self.assertEqual(wm_activates, [])

        lp = real_win32.make_lparam(40, 40)
        i_cur = self._find_event(lambda e: e == ('set_cursor_pos', 150, 260))
        i_dn = self._find_event(lambda e: e == ('post', 2002, 0x201, 0x1, lp), start=i_cur + 1)
        i_up = self._find_event(lambda e: e == ('post', 2002, 0x202, 0x0, lp), start=i_dn + 1)
        i_sync = self._find_event(lambda e: e == ('_sync_thread', 2002), start=i_up + 1)
        self._find_event(lambda e: e == ('set_cursor_pos', 15, 25), start=i_sync + 1)

    def test_non_yanking_cursor_restore_and_exception_safety(self):
        # Moved > 2px away from (150, 260): must NOT restore (15, 25).
        def move_far(fw, hwnd, msg, wparam, lparam):
            if msg == 0x202:
                fw._cursor = (200, 310)

        self.fake_w.post_hook = move_far
        self.desk.click(50, 60, window=2001, mode='background_activate')
        cursor_calls = [e for e in self.fake_w.events if e[0] == 'set_cursor_pos']
        self.assertEqual(cursor_calls, [('set_cursor_pos', 150, 260)])
        self.assertEqual(
            [(e[1], e[3]) for e in self.fake_w.events if e[0] == 'post' and e[2] == 0x0006],
            [(2001, 1), (2001, 0)],
        )

        # Moved <= 2px (1px in x and y): MUST restore (15, 25).
        self.fake_w.events.clear()
        self.fake_w._cursor = (15, 25)

        def move_within_2px(fw, hwnd, msg, wparam, lparam):
            if msg == 0x202:
                fw._cursor = (151, 261)

        self.fake_w.post_hook = move_within_2px
        self.desk.click(50, 60, window=2001, mode='background_activate')
        cursor_calls = [e for e in self.fake_w.events if e[0] == 'set_cursor_pos']
        self.assertEqual(cursor_calls, [('set_cursor_pos', 150, 260), ('set_cursor_pos', 15, 25)])

        # Exception mid-click (WinError / OSError) must propagate while finally deactivates and restores cursor.
        for exc_cls in (real_win32.WinError, OSError):
            self.fake_w.events.clear()
            self.fake_w._cursor = (15, 25)

            def fail_on_down(fw, hwnd, msg, wparam, lparam):
                if msg == 0x201:
                    raise exc_cls('simulated post failure')

            self.fake_w.post_hook = fail_on_down
            with self.assertRaises(exc_cls):
                self.desk.click(50, 60, window=2001, mode='background_activate')
            self.assertEqual(
                [(e[1], e[3]) for e in self.fake_w.events if e[0] == 'post' and e[2] == 0x0006],
                [(2001, 1), (2001, 0)],
            )
            self.assertEqual(
                [e for e in self.fake_w.events if e[0] == 'set_cursor_pos'],
                [('set_cursor_pos', 150, 260), ('set_cursor_pos', 15, 25)],
            )

    def test_mouse_move_background_activate(self):
        res = self.desk.mouse_move(80, 90, window=2001, mode='background_activate')
        self.assertEqual(res['mode'], 'background_activate')
        self._assert_no_foreground_apis()

        lp = real_win32.make_lparam(70, 70)
        i_act = self._find_event(lambda e: e[0] == 'post' and e[1] == 2001 and e[2] == 0x0006 and e[3] == 1)
        i_cur = self._find_event(lambda e: e == ('set_cursor_pos', 180, 290), start=i_act + 1)
        i_mm = self._find_event(lambda e: e == ('post', 2002, real_win32.WM_MOUSEMOVE, 0, lp), start=i_cur + 1)
        i_sync = self._find_event(lambda e: e == ('_sync_thread', 2002), start=i_mm + 1)
        self._find_event(
            lambda e: e[0] == 'post' and e[1] == 2001 and e[2] == 0x0006 and e[3] == 0,
            start=i_sync + 1,
        )
        self._find_event(lambda e: e == ('set_cursor_pos', 15, 25), start=i_sync + 1)

    def test_mouse_button_sequence_and_mode_mixing_guard(self):
        # Each of down -> mouse_move -> up activates, syncs, deactivates, and restores cursor independently.
        self.desk.mouse_button('down', button='left', x=50, y=60, window=2001, mode='background_activate')
        self._assert_no_foreground_apis()
        self.assertEqual(
            [(e[1], e[3]) for e in self.fake_w.events if e[0] == 'post' and e[2] == 0x0006],
            [(2001, 1), (2001, 0)],
        )
        self.assertIn(('_sync_thread', 2002), self.fake_w.events)
        self.assertEqual(
            [e for e in self.fake_w.events if e[0] == 'set_cursor_pos'],
            [('set_cursor_pos', 150, 260), ('set_cursor_pos', 15, 25)],
        )

        # Mixing background with active background_activate held state raises ValueError.
        with self.assertRaises(ValueError):
            self.desk.mouse_move(80, 90, window=2001, mode='background')
        with self.assertRaises(ValueError):
            self.desk.mouse_button('up', button='left', x=80, y=90, window=2001, mode='background')

        self.fake_w.events.clear()
        self.desk.mouse_move(80, 90, window=2001, mode='background_activate')
        self._assert_no_foreground_apis()
        self.assertEqual(
            [(e[1], e[3]) for e in self.fake_w.events if e[0] == 'post' and e[2] == 0x0006],
            [(2001, 1), (2001, 0)],
        )
        self.assertIn(('_sync_thread', 2002), self.fake_w.events)
        self.assertEqual(
            [e for e in self.fake_w.events if e[0] == 'set_cursor_pos'],
            [('set_cursor_pos', 180, 290), ('set_cursor_pos', 15, 25)],
        )

        self.fake_w.events.clear()
        self.desk.mouse_button('up', button='left', x=80, y=90, window=2001, mode='background_activate')
        self._assert_no_foreground_apis()
        self.assertEqual(
            [(e[1], e[3]) for e in self.fake_w.events if e[0] == 'post' and e[2] == 0x0006],
            [(2001, 1), (2001, 0)],
        )
        self.assertIn(('_sync_thread', 2002), self.fake_w.events)
        self.assertEqual(
            [e for e in self.fake_w.events if e[0] == 'set_cursor_pos'],
            [('set_cursor_pos', 180, 290), ('set_cursor_pos', 15, 25)],
        )

        # Vice versa: mixing background_activate with active background held state raises ValueError.
        desk2 = control.Desktop()
        desk2.mouse_button('down', button='left', x=50, y=60, window=2001, mode='background')
        with self.assertRaises(ValueError):
            desk2.mouse_move(80, 90, window=2001, mode='background_activate')
        with self.assertRaises(ValueError):
            desk2.mouse_button('up', button='left', x=80, y=90, window=2001, mode='background_activate')

    def test_drag_background_activate(self):
        res = self.desk.drag(
            50, 60, 80, 90, button='left', window=2001, mode='background_activate', duration=0.05, hold=0.05
        )
        self.assertEqual(res['mode'], 'background_activate')
        self._assert_no_foreground_apis()

        lp_end = real_win32.make_lparam(70, 70)
        i_act = self._find_event(lambda e: e[0] == 'post' and e[1] == 2001 and e[2] == 0x0006 and e[3] == 1)
        i_start_cur = self._find_event(lambda e: e == ('set_cursor_pos', 150, 260), start=i_act + 1)
        i_dn = self._find_event(lambda e: e[0] == 'post' and e[1] == 2002 and e[2] == 0x201, start=i_start_cur + 1)
        i_up = self._find_event(lambda e: e == ('post', 2002, 0x202, 0x0, lp_end), start=i_dn + 1)
        mid_cursor_moves = [
            e for e in self.fake_w.events[i_dn + 1 : i_up] if e[0] == 'set_cursor_pos'
        ]
        self.assertGreater(len(mid_cursor_moves), 1)
        self.assertIn(('set_cursor_pos', 180, 290), mid_cursor_moves)
        i_sync = self._find_event(lambda e: e == ('_sync_thread', 2002), start=i_up + 1)
        self._find_event(
            lambda e: e[0] == 'post' and e[1] == 2001 and e[2] == 0x0006 and e[3] == 0,
            start=i_sync + 1,
        )
        self._find_event(lambda e: e == ('set_cursor_pos', 15, 25), start=i_sync + 1)

        # Non-yanking cursor restore on drag: moved > 2px from end target (180, 290) skips restore.
        self.fake_w.events.clear()
        self.fake_w._cursor = (15, 25)

        def move_far_at_up(fw, hwnd, msg, wparam, lparam):
            if msg == 0x202:
                fw._cursor = (230, 340)

        self.fake_w.post_hook = move_far_at_up
        self.desk.drag(
            50, 60, 80, 90, button='left', window=2001, mode='background_activate', duration=0.05, hold=0.05
        )
        i_sync2 = self._find_event(lambda e: e == ('_sync_thread', 2002))
        self.assertEqual(
            [e for e in self.fake_w.events[i_sync2 + 1 :] if e[0] == 'set_cursor_pos'],
            [],
        )

    def test_scroll_dpi_scaled_coordinates_background_activate(self):
        self.fake_w._dpi_factor = 1.5
        # _screen_point(2001, 45, 60) -> (100 + round(45 / 1.5), 200 + round(60 / 1.5)) = (130, 240)
        res = self.desk.scroll(45, 60, direction='down', amount=2, window=2001, mode='background_activate')
        self.assertEqual(res['mode'], 'background_activate')
        self._assert_no_foreground_apis()

        expected_lp = real_win32.make_lparam(130, 240)
        i_act = self._find_event(lambda e: e[0] == 'post' and e[1] == 2001 and e[2] == 0x0006 and e[3] == 1)
        i_cur = self._find_event(lambda e: e == ('set_cursor_pos', 130, 240), start=i_act + 1)
        wheel_posts = [e for e in self.fake_w.events if e[0] == 'post' and e[2] == real_win32.WM_MOUSEWHEEL]
        self.assertEqual(
            wheel_posts,
            [
                ('post', 2002, real_win32.WM_MOUSEWHEEL, (-120 & 0xFFFF) << 16, expected_lp),
                ('post', 2002, real_win32.WM_MOUSEWHEEL, (-120 & 0xFFFF) << 16, expected_lp),
            ],
        )
        i_w2 = self._find_event(lambda e: e == wheel_posts[-1], start=i_cur + 1)
        i_sync = self._find_event(lambda e: e == ('_sync_thread', 2002), start=i_w2 + 1)
        self._find_event(
            lambda e: e[0] == 'post' and e[1] == 2001 and e[2] == 0x0006 and e[3] == 0,
            start=i_sync + 1,
        )
        self._find_event(lambda e: e == ('set_cursor_pos', 15, 25), start=i_sync + 1)

        # Horizontal scroll under same DPI scaling.
        self.fake_w.events.clear()
        self.desk.scroll(45, 60, direction='right', amount=1, window=2001, mode='background_activate')
        self._assert_no_foreground_apis()
        hwheel_posts = [e for e in self.fake_w.events if e[0] == 'post' and e[2] == real_win32.WM_MOUSEHWHEEL]
        self.assertEqual(
            hwheel_posts,
            [('post', 2002, real_win32.WM_MOUSEHWHEEL, (120 & 0xFFFF) << 16, expected_lp)],
        )
        self.assertIn(('set_cursor_pos', 130, 240), self.fake_w.events)

    def test_type_text_background_activate_no_cursor_move(self):
        res = self.desk.type_text('hi', window=2001, mode='background_activate')
        self.assertEqual(res['mode'], 'background_activate')
        self._assert_no_foreground_apis()
        self.assertEqual([e for e in self.fake_w.events if e[0] == 'set_cursor_pos'], [])

        i_act = self._find_event(lambda e: e[0] == 'post' and e[1] == 2001 and e[2] == 0x0006 and e[3] == 1)
        i_c1 = self._find_event(
            lambda e: e == ('post', 2003, real_win32.WM_CHAR, ord('h'), 1), start=i_act + 1
        )
        i_c2 = self._find_event(
            lambda e: e == ('post', 2003, real_win32.WM_CHAR, ord('i'), 1), start=i_c1 + 1
        )
        i_sync = self._find_event(lambda e: e == ('_sync_thread', 2003), start=i_c2 + 1)
        self._find_event(
            lambda e: e[0] == 'post' and e[1] == 2001 and e[2] == 0x0006 and e[3] == 0,
            start=i_sync + 1,
        )

    def test_key_background_activate_hold_and_no_cursor_move(self):
        for requested_hold, min_expected in ((0.01, real_win32.KEY_HOLD), (0.12, 0.12)):
            self.fake_w.events.clear()
            res = self.desk.key('a', hold=requested_hold, window=2001, mode='background_activate')
            self.assertEqual(res['mode'], 'background_activate')
            self._assert_no_foreground_apis()
            self.assertEqual([e for e in self.fake_w.events if e[0] == 'set_cursor_pos'], [])

            i_act = self._find_event(lambda e: e[0] == 'post' and e[1] == 2001 and e[2] == 0x0006 and e[3] == 1)
            i_dn = self._find_event(
                lambda e: e[0] == 'post' and e[1] == 2003 and e[2] == real_win32.WM_KEYDOWN and e[3] == 0x41,
                start=i_act + 1,
            )
            i_slp = self._find_event(lambda e: e[0] == 'sleep' and e[1] >= min_expected, start=i_dn + 1)
            i_up = self._find_event(
                lambda e: e[0] == 'post' and e[1] == 2003 and e[2] == real_win32.WM_KEYUP and e[3] == 0x41,
                start=i_slp + 1,
            )
            i_sync = self._find_event(lambda e: e == ('_sync_thread', 2003), start=i_up + 1)
            self._find_event(
                lambda e: e[0] == 'post' and e[1] == 2001 and e[2] == 0x0006 and e[3] == 0,
                start=i_sync + 1,
            )

    def test_advisor_and_server_instructions_document_background_activate(self):
        fake_uia = mock.Mock()
        fake_uia.tree_summary.return_value = {'named': 0, 'interactive': 0}
        with (
            mock.patch.object(advisor, '_session_pids', return_value=set()),
            mock.patch.object(control, '_proc_name', return_value='Game.exe'),
        ):
            info = advisor.classify(self.desk, fake_uia, 2004)
        self.assertEqual(info['kind'], 'game')
        self.assertIn('background_activate', '\n'.join(info['plan']))
        self.assertIn('background_activate', server.INSTRUCTIONS)


if __name__ == '__main__':
    unittest.main()
