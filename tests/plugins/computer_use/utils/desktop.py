import asyncio
import base64
import io
import time
from types import SimpleNamespace

from PIL import Image

import plugins.computer_use.utils.desktop as desktop_mod
from plugins.computer_use.utils.desktop import ComputerUseDesktop

F = 'Plugins/computer_use/Desktop control'


class _FakeGui:
    """Stands in for pyautogui, recording calls instead of moving the real
    mouse or pressing real keys."""

    def __init__(self, size=(2560, 1440)):
        self.screen_size = size
        self.calls = []
        self.FAILSAFE = True

    def size(self):
        return self.screen_size

    def screenshot(self):
        self.calls.append(('screenshot',))
        return Image.new('RGB', self.screen_size, 'red')

    def __getattr__(self, name):
        return lambda *args, **kwargs: self.calls.append((name, args, kwargs))

    def actions(self):
        return [c for c in self.calls if c[0] != 'screenshot']


class _Overlay:
    def __init__(self, events):
        self.events = events

    def hide_overlay(self):
        self.events.append('hide')

    def show_overlay(self):
        self.events.append('show')


def _desktop(size=(2560, 1440), grace_period=0):
    """A desktop controller on a fake pyautogui; returns it, the fake and
    an undo."""
    gui = _FakeGui(size)
    old = desktop_mod.pyautogui, desktop_mod.subprocess
    desktop_mod.pyautogui = gui
    desktop_mod.subprocess = SimpleNamespace(
        run=lambda *args, **kwargs: gui.calls.append(('xdotool', args,
                                                      kwargs)))

    def undo():
        desktop_mod.pyautogui, desktop_mod.subprocess = old
    return ComputerUseDesktop(grace_period=grace_period), gui, undo


def _png_size(b64):
    return Image.open(io.BytesIO(base64.b64decode(b64))).size


def test_desktop(main, ui):
    desktop, gui, undo = _desktop()
    try:
        with ui.feature(F):
            asyncio.run(desktop.launch())
            assert gui.FAILSAFE is False, "launch() kept the failsafe on"
            asyncio.run(desktop.close())
            assert gui.calls == [], f"close() did {gui.calls}"

        with ui.feature(f'{F}/screen scaling'):
            assert (desktop.target_w, desktop.target_h) == (1280, 720)
            assert (desktop.scale_x, desktop.scale_y) == (2.0, 2.0)
            for size, target in (((1024, 768), (1024, 768)),
                                 ((1000, 2000), (640, 1280)),
                                 ((1280, 1280), (1280, 1280))):
                other, _, undo_other = _desktop(size)
                undo_other()
                assert (other.target_w, other.target_h) == target, (
                    f"A {size} screen scaled to "
                    f"{(other.target_w, other.target_h)}, not {target}")

        with ui.feature(f'{F}/screenshot()'):
            assert _png_size(asyncio.run(desktop.screenshot())) == (
                1280, 720), "The screenshot wasn't shrunk"
            events = []
            desktop.overlay = _Overlay(events)
            gui.screenshot = lambda: (events.append('capture'),
                                      Image.new('RGB', (2560, 1440)))[1]
            asyncio.run(desktop.screenshot())
            assert events == ['hide', 'capture', 'show'], (
                f"The overlay wasn't hidden for the capture: {events}")
            desktop.overlay = None
            del gui.screenshot

            small, small_gui, undo_small = _desktop((800, 600))
            try:
                assert _png_size(asyncio.run(small.screenshot())) == (
                    800, 600)
            finally:
                undo_small()

        with ui.feature(f'{F}/grace period'):
            desktop.grace_period = 0.2
            gui.calls.clear()
            start = time.monotonic()
            asyncio.run(desktop.click(5, 6))
            assert time.monotonic() - start >= 0.2, "Didn't wait to click"
            assert gui.actions() == [('click', (5, 6), {'button': 'left'})]
            desktop.grace_period = 0
            desktop.cancelled = True
            gui.calls.clear()
            asyncio.run(desktop.click(1, 1))
            asyncio.run(desktop.double_click(1, 1))
            asyncio.run(desktop.triple_click(1, 1))
            asyncio.run(desktop.drag((1, 1), (2, 2)))
            assert gui.calls == [], f"Cancelled actions ran: {gui.calls}"
            desktop.cancelled = False

        with ui.feature(f'{F}/key names'):
            gui.calls.clear()
            for key in ('Return', 'BackSpace', 'Page_Up', 'super', 'F5',
                        ' Escape '):
                asyncio.run(desktop.key_press(key))
            asyncio.run(desktop.key_press('ctrl+Shift_L+a'))
            assert gui.actions() == [
                ('press', ('enter',), {}), ('press', ('backspace',), {}),
                ('press', ('pageup',), {}), ('press', ('win',), {}),
                ('press', ('f5',), {}), ('press', ('escape',), {}),
                ('hotkey', ('ctrl', 'shift', 'a'), {}),
            ], f"Pressed {gui.actions()}"

        with ui.feature(f'{F}/typing'):
            gui.calls.clear()
            asyncio.run(desktop.type_text('hello'))
            asyncio.run(desktop.type_text('héllo ✓'))
            assert gui.calls == [
                ('typewrite', ('hello',), {'interval': 0.02}),
                ('xdotool', (['xdotool', 'type', '--clearmodifiers',
                              'héllo ✓'],), {'check': True}),
            ], f"Typed {gui.calls}"

        with ui.feature(f'{F}/scrolling'):
            gui.calls.clear()
            for direction in ('up', 'down', 'left', 'right', 'sideways'):
                asyncio.run(desktop.scroll(10, 20, direction, 2))
            move = ('moveTo', (10, 20), {})
            assert gui.calls == [
                move, ('scroll', (6,), {}), move, ('scroll', (-6,), {}),
                move, ('hscroll', (-6,), {}), move, ('hscroll', (6,), {}),
                move,
            ], f"Scrolled {gui.calls}"
    finally:
        undo()


def test_execute_action(main, ui):
    with ui.feature(f'{F}/execute_action()'):
        desktop, gui, undo = _desktop()
        try:
            def run(action):
                gui.calls.clear()
                shot = asyncio.run(desktop.execute_action(action))
                assert gui.calls[-1] == ('screenshot',), (
                    f"{action} didn't take a screenshot after")
                assert _png_size(shot) == (1280, 720)
                return gui.actions()

            at = {'coordinate': [100, 50]}
            assert run({'action': 'left_click', **at}) == [
                ('click', (200, 100), {'button': 'left'})]
            assert run({'action': 'right_click', **at}) == [
                ('click', (200, 100), {'button': 'right'})]
            assert run({'action': 'middle_click', **at}) == [
                ('click', (200, 100), {'button': 'middle'})]
            assert run({'action': 'double_click', **at}) == [
                ('doubleClick', (200, 100), {})]
            assert run({'action': 'triple_click', **at}) == [
                ('click', (200, 100), {'clicks': 3})]
            assert run({'action': 'type', 'text': 'hi'}) == [
                ('typewrite', ('hi',), {'interval': 0.02})]
            assert run({'action': 'key', 'text': 'Return'}) == [
                ('press', ('enter',), {})]
            assert run({'action': 'scroll', **at}) == [
                ('moveTo', (200, 100), {}), ('scroll', (-9,), {})]
            assert run({'action': 'scroll', 'direction': 'up', 'amount': 1,
                        **at})[1] == ('scroll', (3,), {})
            assert run({'action': 'mouse_move', **at}) == [
                ('moveTo', (200, 100), {})]
            assert run({'action': 'left_click'}) == [
                ('click', (0, 0), {'button': 'left'})], (
                "A click without a coordinate didn't go to 0, 0")

            drag = [('moveTo', (20, 20), {}), ('mouseDown', (), {}),
                    ('moveTo', (40, 60), {'duration': 0.5}),
                    ('mouseUp', (), {})]
            assert run({'action': 'drag', 'start_coordinate': [10, 10],
                        'end_coordinate': [20, 30], **at}) == drag
            assert run({'action': 'drag', 'end_coordinate': [20, 30],
                        **at})[0] == ('moveTo', (200, 100), {}), (
                "A drag without a start didn't start at coordinate")
            assert run({'action': 'drag', **at})[2] == (
                'moveTo', (0, 0), {'duration': 0.5})

            for action in ('screenshot', 'cursor_position', 'wave', ''):
                assert run({'action': action, **at}) == [], (
                    f"{action!r} did more than a screenshot")
            assert run({}) == []
        finally:
            undo()


def test_esc_listener(main, ui):
    import pynput.keyboard as keyboard

    with ui.feature(f'{F}/Esc to cancel'):
        listeners = []

        class _Listener:
            def __init__(self, on_press, daemon):
                self.on_press = on_press
                self.daemon = daemon
                self.started = self.stopped = False
                listeners.append(self)

            def start(self):
                self.started = True

            def stop(self):
                self.stopped = True

        old = keyboard.Listener
        keyboard.Listener = _Listener
        try:
            desktop, _, undo = _desktop()
            undo()
            desktop.cancelled = True
            desktop.start_esc_listener()
            listener = listeners[0]
            assert listener.started and listener.daemon
            assert desktop.cancelled is False, "Starting didn't reset cancel"
            assert listener.on_press(keyboard.Key.enter) is None
            assert desktop.cancelled is False, "Enter cancelled it"
            assert listener.on_press(keyboard.Key.esc) is False, (
                "Esc didn't stop the listener")
            assert desktop.cancelled is True, "Esc didn't cancel"

            desktop.stop_esc_listener()
            assert listener.stopped and desktop._esc_listener is None
            desktop.stop_esc_listener()
        finally:
            keyboard.Listener = old
