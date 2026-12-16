import asyncio
import base64
import time
from types import SimpleNamespace

import plugins.computer_use.utils.browser as browser_mod
from plugins.computer_use.utils.browser import RIPPLE_JS, ComputerUseBrowser

F = 'Plugins/computer_use/Browser control'
PNG = b'\x89PNG fake'


class _Recorder:
    """Records ``await obj.<name>(...)`` calls into a shared list."""

    def __init__(self, calls, prefix):
        self._calls = calls
        self._prefix = prefix

    def __getattr__(self, name):
        async def call(*args, **kwargs):
            self._calls.append((f'{self._prefix}.{name}', args, kwargs))
        return call


class _Page:
    def __init__(self):
        self.calls = []
        self.mouse = _Recorder(self.calls, 'mouse')
        self.keyboard = _Recorder(self.calls, 'keyboard')
        self.on_evaluate = None

    async def evaluate(self, script, args):
        self.calls.append(('ripple', tuple(args), {}))
        if self.on_evaluate:
            self.on_evaluate()

    async def screenshot(self, type):
        self.calls.append(('screenshot', (type,), {}))
        return PNG

    def actions(self):
        return [c for c in self.calls if c[0] != 'screenshot']


def _browser(grace_period=0):
    browser = ComputerUseBrowser(grace_period=grace_period)
    browser.page = _Page()
    return browser, browser.page


def test_launch_and_close(main, ui):
    with ui.feature(F):
        browser = ComputerUseBrowser()
        assert (browser.width, browser.height, browser.grace_period) == (
            1280, 800, 3.0)
        assert browser.page is None and browser.cancelled is False
        browser, page = _browser()
        assert base64.b64decode(asyncio.run(browser.screenshot())) == PNG
        assert page.calls == [('screenshot', ('png',), {})]

    with ui.feature(f'{F}/launch()'):
        calls = []
        page = _Page()

        async def new_page():
            return page

        async def new_context(viewport):
            calls.append(('viewport', viewport))
            return SimpleNamespace(new_page=new_page)

        async def launch(headless):
            calls.append(('headless', headless))
            return SimpleNamespace(new_context=new_context)

        async def start():
            return SimpleNamespace(chromium=SimpleNamespace(launch=launch))

        old = browser_mod.async_playwright
        browser_mod.async_playwright = lambda: SimpleNamespace(start=start)
        try:
            browser = ComputerUseBrowser()
            asyncio.run(browser.launch())
            assert calls == [('headless', False),
                             ('viewport', {'width': 1280, 'height': 800})], (
                f"Launched with {calls}")
            assert browser.page is page and browser._playwright is not None
            calls.clear()
            asyncio.run(ComputerUseBrowser(width=800, height=600).launch())
            assert calls[1] == ('viewport', {'width': 800, 'height': 600})
        finally:
            browser_mod.async_playwright = old

    with ui.feature(f'{F}/close()'):
        closed = []

        async def close_browser():
            closed.append('browser')

        async def stop_playwright():
            closed.append('playwright')

        browser = ComputerUseBrowser()
        browser.browser = SimpleNamespace(close=close_browser)
        browser._playwright = SimpleNamespace(stop=stop_playwright)
        asyncio.run(browser.close())
        assert closed == ['browser', 'playwright'], f"Closed {closed}"
        assert browser.browser is None and browser._playwright is None
        asyncio.run(browser.close())
        assert closed == ['browser', 'playwright'], "Closing twice did more"
        asyncio.run(ComputerUseBrowser().close())


def test_ripple(main, ui):
    with ui.feature(f'{F}/click ripple'):
        browser, page = _browser(grace_period=0.2)
        start = time.monotonic()
        asyncio.run(browser.click(30, 40))
        assert time.monotonic() - start >= 0.2, "Didn't wait to click"
        assert page.actions() == [
            ('mouse.move', (30, 40), {}),
            ('ripple', (30, 40, 0.2), {}),
            ('mouse.click', (30, 40), {'button': 'left'}),
        ], f"Clicked with {page.actions()}"
        for word in ('position', 'fixed', 'borderRadius', 'rgba(255, 0, 0',
                     'pointerEvents', 'remove()'):
            assert word in RIPPLE_JS, f"The ripple has no {word!r}"

        browser, page = _browser()
        page.on_evaluate = lambda: setattr(browser, 'cancelled', True)
        for action in (lambda: browser.click(1, 2),
                       lambda: browser.double_click(1, 2),
                       lambda: browser.triple_click(1, 2),
                       lambda: browser.drag((1, 2), (3, 4))):
            asyncio.run(action())
        assert [c[0] for c in page.actions()] == [
            'mouse.move', 'ripple'] * 4, (
            f"Cancelling during the ripple didn't skip: {page.actions()}")


def test_keys_and_scrolling(main, ui):
    with ui.feature(f'{F}/key names'):
        browser, page = _browser()
        for key in ('Return', 'return', 'BackSpace', 'space', 'Left',
                    'Page_Down', 'super', 'Tab', 'Control+a'):
            asyncio.run(browser.key_press(key))
        pressed = [c[1][0] for c in page.actions()]
        assert pressed == ['Enter', 'Enter', 'Backspace', ' ', 'ArrowLeft',
                           'PageDown', 'Meta', 'Tab', 'Control+a'], (
            f"Pressed {pressed}")

        page.calls.clear()
        asyncio.run(browser.type_text('héllo'))
        assert page.actions() == [('keyboard.type', ('héllo',), {})]

    with ui.feature(f'{F}/scrolling'):
        browser, page = _browser()
        for direction in ('up', 'down', 'left', 'right', 'sideways'):
            asyncio.run(browser.scroll(5, 6, direction, 2))
        move = ('mouse.move', (5, 6), {})
        assert page.actions() == [
            move, ('mouse.wheel', (0, -200), {}),
            move, ('mouse.wheel', (0, 200), {}),
            move, ('mouse.wheel', (-200, 0), {}),
            move, ('mouse.wheel', (200, 0), {}),
            move,
        ], f"Scrolled {page.actions()}"


def test_execute_action(main, ui):
    with ui.feature(f'{F}/execute_action()'):
        browser, page = _browser()

        def run(action):
            page.calls.clear()
            shot = asyncio.run(browser.execute_action(action))
            assert page.calls[-1] == ('screenshot', ('png',), {}), (
                f"{action} didn't take a screenshot after")
            assert base64.b64decode(shot) == PNG
            return [c for c in page.actions() if c[0] != 'ripple']

        at = {'coordinate': [100, 50]}
        move = ('mouse.move', (100, 50), {})
        assert run({'action': 'left_click', **at}) == [
            move, ('mouse.click', (100, 50), {'button': 'left'})]
        assert run({'action': 'right_click', **at})[1][2] == {
            'button': 'right'}
        assert run({'action': 'middle_click', **at})[1][2] == {
            'button': 'middle'}
        assert run({'action': 'double_click', **at}) == [
            move, ('mouse.dblclick', (100, 50), {})]
        assert run({'action': 'triple_click', **at}) == [
            move, ('mouse.click', (100, 50), {'click_count': 3})]
        assert run({'action': 'type', 'text': 'hi'}) == [
            ('keyboard.type', ('hi',), {})]
        assert run({'action': 'key', 'text': 'Return'}) == [
            ('keyboard.press', ('Enter',), {})]
        assert run({'action': 'scroll', **at}) == [
            move, ('mouse.wheel', (0, 300), {})]
        assert run({'action': 'mouse_move', **at}) == [move]
        assert run({'action': 'drag', 'start_coordinate': [1, 2],
                    'end_coordinate': [3, 4], **at}) == [
            ('mouse.move', (1, 2), {}), ('mouse.down', (), {}),
            ('mouse.move', (3, 4), {}), ('mouse.up', (), {})]
        assert run({'action': 'drag', **at})[0] == move, (
            "A drag without a start didn't start at coordinate")
        for action in ('screenshot', 'cursor_position', 'wave'):
            assert run({'action': action, **at}) == [], (
                f"{action!r} did more than a screenshot")
