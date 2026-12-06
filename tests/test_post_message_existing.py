import unittest
from unittest import mock

from ok_use import control
from ok_use import win32 as real_win32


class _FakeUser32:
    def __init__(self, ancestors=None):
        self.ancestors = ancestors or {}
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

    def __init__(self, *, fg=9999, cursor=(50, 60), dpi_factor=1.0):
        self.user32 = _FakeUser32({1001: 1001, 1002: 1001, 1003: 1001})
        self._fg = fg
        self._cursor = cursor
        self._dpi_factor = dpi_factor
        self.calls = []
        self.sleeps = []

    def process_token_info(self, pid=None):
        return {'elevated': False, 'integrity': 'medium'}

    def is_window(self, hwnd):
        return hwnd in (1001, 1002, 1003)

    def class_name(self, hwnd):
        return {1001: 'MainWindow', 1002: 'Button', 1003: 'Edit'}.get(hwnd, 'Unknown')

    def client_rect(self, hwnd):
        return (100, 200, 800, 600)

    def window_dpi_factor(self, hwnd):
        return self._dpi_factor

    def deepest_child(self, hwnd, cx, cy):
        return (1002, cx - 10, cy - 20)

    def focused_control(self, hwnd):
        return 1003

    def foreground_window(self):
        return self._fg

    def cursor_pos(self):
        return self._cursor

    def set_cursor_pos(self, x, y):
        self._cursor = (x, y)
        self.calls.append(('set_cursor_pos', x, y))

    def focus_window(self, hwnd):
        self._fg = self.user32.GetAncestor(hwnd, self.GA_ROOT) or hwnd
        self.calls.append(('focus_window', hwnd))
        return True

    def post(self, hwnd, msg, wparam=0, lparam=0):
        self.calls.append(('post', hwnd, msg, wparam, lparam))

    def _sync_thread(self, hwnd, timeout_ms=250):
        self.calls.append(('_sync_thread', hwnd))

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
        self.calls.append(('_send_inputs', list(inputs)))

    def mouse_move(self, x, y):
        self._cursor = (x, y)
        self._send_inputs([('abs_move', x, y)])

    def mouse_button(self, button, down):
        self._send_inputs([('mouse_button', button, down)])

    def mouse_wheel(self, dy=0, dx=0):
        self._send_inputs([('mouse_wheel', dy, dx)])

    def key_events(self, vks_down, repeat=1, hold=0.0):
        hold = max(hold, self.KEY_HOLD)
        for _ in range(repeat):
            for vk in vks_down:
                self._send_inputs([self._key_input(vk, False)])
            self.sleeps.append(hold)
            for vk in reversed(vks_down):
                self._send_inputs([self._key_input(vk, True)])

    def needs_paced_typing(self, focus):
        return False

    def type_unicode(self, text, focus=None, paced=False):
        self._send_inputs([('type_unicode', text, focus, paced)])

    @property
    def posted(self):
        return [c[1:] for c in self.calls if c[0] == 'post']


class TestExistingModesGolden(unittest.TestCase):
    def setUp(self):
        self.fake_w = _FakeWin32()
        self.patch_w = mock.patch.object(control, 'w', self.fake_w)
        self.patch_sleep = mock.patch.object(
            control.time, 'sleep', side_effect=lambda s: self.fake_w.sleeps.append(s)
        )
        self.patch_w.start()
        self.patch_sleep.start()
        self.addCleanup(self.patch_w.stop)
        self.addCleanup(self.patch_sleep.stop)
        self.desk = control.Desktop()

    def _assert_no_activate_cursor_focus_send(self):
        self.assertEqual([c for c in self.fake_w.posted if c[1] == 0x0006], [])
        self.assertEqual([c for c in self.fake_w.calls if c[0] == 'set_cursor_pos'], [])
        self.assertEqual([c for c in self.fake_w.calls if c[0] == 'focus_window'], [])
        self.assertEqual([c for c in self.fake_w.calls if c[0] == '_send_inputs'], [])

    def test_background_click_golden(self):
        res = self.desk.click(100, 200, button='left', clicks=1, window=1001, mode='background')
        lp = real_win32.make_lparam(90, 180)
        self.assertEqual(
            self.fake_w.posted,
            [
                (1002, real_win32.WM_MOUSEMOVE, 0, lp),
                (1002, 0x201, 0x1, lp),
                (1002, 0x202, 0x0, lp),
            ],
        )
        self.assertEqual(res['mode'], 'background')
        self.assertEqual(res['control'], 1002)
        self.assertEqual(res['client_point'], [100, 200])
        self._assert_no_activate_cursor_focus_send()

    def test_background_mouse_move_golden(self):
        res = self.desk.mouse_move(120, 220, window=1001, mode='background')
        lp = real_win32.make_lparam(110, 200)
        self.assertEqual(
            self.fake_w.posted,
            [(1002, real_win32.WM_MOUSEMOVE, 0, lp)],
        )
        self.assertEqual(res['mode'], 'background')
        self.assertEqual(res['control'], 1002)
        self._assert_no_activate_cursor_focus_send()

    def test_background_mouse_button_sequence_golden(self):
        self.desk.mouse_button('down', button='left', x=100, y=200, window=1001, mode='background')
        self.desk.mouse_move(130, 230, window=1001, mode='background')
        self.desk.mouse_button('up', button='left', x=130, y=230, window=1001, mode='background')

        lp0 = real_win32.make_lparam(90, 180)
        lp1 = real_win32.make_lparam(120, 210)
        self.assertEqual(
            self.fake_w.posted,
            [
                (1002, real_win32.WM_MOUSEMOVE, 0x0, lp0),
                (1002, 0x201, 0x1, lp0),
                (1002, real_win32.WM_MOUSEMOVE, 0x1, lp1),
                (1002, real_win32.WM_MOUSEMOVE, 0x1, lp1),
                (1002, 0x202, 0x0, lp1),
            ],
        )
        self._assert_no_activate_cursor_focus_send()

    def test_background_drag_golden(self):
        res = self.desk.drag(
            50, 60, 80, 90, button='left', window=1001, mode='background', duration=0.05, hold=0.05
        )
        dx, dy = -10, -20
        lp_start = real_win32.make_lparam(50 + dx, 60 + dy)
        lp_end = real_win32.make_lparam(80 + dx, 90 + dy)
        posted = self.fake_w.posted
        self.assertEqual(posted[0], (1002, real_win32.WM_MOUSEMOVE, 0, lp_start))
        self.assertEqual(posted[1], (1002, 0x201, 0x1, lp_start))
        self.assertEqual(posted[-1], (1002, 0x202, 0x0, lp_end))
        # Intermediate moves along path (9 points) + jitter (5 points), all with MK_LBUTTON (0x1)
        mid = posted[2:-1]
        self.assertEqual(len(mid), 14)
        self.assertTrue(all(t == 1002 and m == real_win32.WM_MOUSEMOVE and wp == 0x1 for t, m, wp, _ in mid))
        self.assertEqual(res['mode'], 'background')
        self.assertEqual(res['from'], [50, 60])
        self.assertEqual(res['to'], [80, 90])
        self._assert_no_activate_cursor_focus_send()

    def test_background_scroll_golden(self):
        self.desk.scroll(100, 200, direction='down', amount=2, window=1001, mode='background')
        self.desk.scroll(100, 200, direction='right', amount=1, window=1001, mode='background')
        lp = real_win32.make_lparam(200, 400)
        self.assertEqual(
            self.fake_w.posted,
            [
                (1002, real_win32.WM_MOUSEWHEEL, (-120 & 0xFFFF) << 16, lp),
                (1002, real_win32.WM_MOUSEWHEEL, (-120 & 0xFFFF) << 16, lp),
                (1002, real_win32.WM_MOUSEHWHEEL, (120 & 0xFFFF) << 16, lp),
            ],
        )
        self._assert_no_activate_cursor_focus_send()

    def test_background_type_text_golden(self):
        res = self.desk.type_text('hi\n', window=1001, mode='background')
        self.assertEqual(
            self.fake_w.posted,
            [
                (1003, real_win32.WM_CHAR, ord('h'), 1),
                (1003, real_win32.WM_CHAR, ord('i'), 1),
                (1003, real_win32.WM_CHAR, ord('\r'), 1),
            ],
        )
        self.assertEqual(res['mode'], 'background')
        self.assertEqual(res['control'], 1003)
        self.assertEqual(res['chars'], 3)
        self._assert_no_activate_cursor_focus_send()

    def test_background_key_golden(self):
        res = self.desk.key('ctrl+a', window=1001, mode='background')
        lp_ctrl_dn = self.fake_w.key_lparam(0x11, False, False)
        lp_a_dn = self.fake_w.key_lparam(0x41, False, False)
        lp_a_up = self.fake_w.key_lparam(0x41, True, False)
        lp_ctrl_up = self.fake_w.key_lparam(0x11, True, False)
        self.assertEqual(
            self.fake_w.posted,
            [
                (1003, real_win32.WM_KEYDOWN, 0x11, lp_ctrl_dn),
                (1003, real_win32.WM_KEYDOWN, 0x41, lp_a_dn),
                (1003, real_win32.WM_KEYUP, 0x41, lp_a_up),
                (1003, real_win32.WM_KEYUP, 0x11, lp_ctrl_up),
            ],
        )
        self.assertEqual(res['mode'], 'background')
        self._assert_no_activate_cursor_focus_send()

    def test_auto_mode_routing_with_and_without_hwnd(self):
        res_win = self.desk.click(100, 200, window=1001, mode='auto')
        self.assertEqual(res_win['mode'], 'background')
        self.assertEqual(len(self.fake_w.posted), 3)
        self.assertEqual([c for c in self.fake_w.calls if c[0] == '_send_inputs'], [])

        self.fake_w.calls.clear()
        res_screen = self.desk.click(100, 200, window=None, mode='auto')
        self.assertEqual(res_screen['mode'], 'foreground')
        self.assertEqual(self.fake_w.posted, [])
        self.assertGreater(len([c for c in self.fake_w.calls if c[0] == '_send_inputs']), 0)
        self.assertEqual([c for c in self.fake_w.calls if c[0] == 'focus_window'], [])

        self.fake_w.calls.clear()
        res_key_screen = self.desk.key('enter', window=None, mode='auto')
        self.assertEqual(res_key_screen['mode'], 'foreground')
        self.assertEqual(self.fake_w.posted, [])
        self.assertGreater(len([c for c in self.fake_w.calls if c[0] == '_send_inputs']), 0)

        self.fake_w.calls.clear()
        res_drag_win = self.desk.drag(
            50, 60, 80, 90, window=1001, mode='auto', duration=0.05, hold=0.05
        )
        self.assertEqual(res_drag_win['mode'], 'foreground')
        self.assertEqual([c for c in self.fake_w.calls if c[0] == 'focus_window'], [('focus_window', 1001)])
        self.assertGreater(len([c for c in self.fake_w.calls if c[0] == '_send_inputs']), 0)
        self.assertEqual(self.fake_w.posted, [])

    def test_foreground_click_and_key_golden(self):
        res_click = self.desk.click(100, 200, window=1001, mode='foreground')
        self.assertEqual(res_click['mode'], 'foreground')
        self.assertEqual(res_click['screen_point'], [200, 400])
        self.assertEqual([c for c in self.fake_w.calls if c[0] == 'focus_window'], [('focus_window', 1001)])
        send_calls = [c for c in self.fake_w.calls if c[0] == '_send_inputs']
        self.assertEqual(
            send_calls,
            [
                ('_send_inputs', [('abs_move', 200, 400)]),
                ('_send_inputs', [('mouse_button', 'left', True)]),
                ('_send_inputs', [('mouse_button', 'left', False)]),
            ],
        )
        self.assertEqual(self.fake_w.posted, [])

        self.fake_w.calls.clear()
        res_key = self.desk.key('ctrl+s', window=1001, mode='foreground')
        self.assertEqual(res_key['mode'], 'foreground')
        self.assertEqual([c for c in self.fake_w.calls if c[0] == 'focus_window'], [('focus_window', 1001)])
        key_sends = [c for c in self.fake_w.calls if c[0] == '_send_inputs']
        self.assertEqual(
            key_sends,
            [
                ('_send_inputs', [('key_input', 0x11, False, 0x11, False)]),
                ('_send_inputs', [('key_input', ord('S'), False, ord('S'), False)]),
                ('_send_inputs', [('key_input', ord('S'), True, ord('S'), False)]),
                ('_send_inputs', [('key_input', 0x11, True, 0x11, False)]),
            ],
        )
        self.assertEqual(self.fake_w.posted, [])

    def test_background_requires_hwnd_and_foreground_move_scroll_type(self):
        with self.assertRaises(ValueError):
            self.desk.click(10, 20, window=None, mode='background')
        with self.assertRaises(ValueError):
            self.desk.key('enter', window=None, mode='background')
        with self.assertRaises(ValueError):
            self.desk.mouse_move(10, 20, window=None, mode='background')
        with self.assertRaises(ValueError):
            self.desk.scroll(10, 20, window=None, mode='background')
        with self.assertRaises(ValueError):
            self.desk.type_text('hi', window=None, mode='background')

        self.fake_w.calls.clear()
        res_move = self.desk.mouse_move(120, 220, window=1001, mode='foreground')
        self.assertEqual(res_move['mode'], 'foreground')
        self.assertEqual([c for c in self.fake_w.calls if c[0] == 'focus_window'], [('focus_window', 1001)])
        self.assertEqual(
            [c for c in self.fake_w.calls if c[0] == '_send_inputs'],
            [('_send_inputs', [('abs_move', 220, 420)])],
        )
        self.assertEqual(self.fake_w.posted, [])

        self.fake_w.calls.clear()
        res_scroll = self.desk.scroll(100, 200, direction='down', amount=2, window=1001, mode='foreground')
        self.assertEqual(res_scroll['mode'], 'foreground')
        self.assertEqual([c for c in self.fake_w.calls if c[0] == 'focus_window'], [('focus_window', 1001)])
        self.assertEqual(
            [c for c in self.fake_w.calls if c[0] == '_send_inputs'],
            [
                ('_send_inputs', [('abs_move', 200, 400)]),
                ('_send_inputs', [('mouse_wheel', -120, 0)]),
                ('_send_inputs', [('mouse_wheel', -120, 0)]),
            ],
        )
        self.assertEqual(self.fake_w.posted, [])

        self.fake_w.calls.clear()
        res_type = self.desk.type_text('hi', window=1001, mode='foreground')
        self.assertEqual(res_type['mode'], 'foreground')
        self.assertEqual([c for c in self.fake_w.calls if c[0] == 'focus_window'], [('focus_window', 1001)])
        self.assertEqual(
            [c for c in self.fake_w.calls if c[0] == '_send_inputs'],
            [('_send_inputs', [('type_unicode', 'hi', 1003, False)])],
        )
        self.assertEqual(self.fake_w.posted, [])


if __name__ == '__main__':
    unittest.main()
