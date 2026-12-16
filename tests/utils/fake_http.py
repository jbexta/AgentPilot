"""A stand-in for the aiohttp module, and helpers to run coroutines on the
app's loop and restore the config and settings rows a test changes. The
web API tests load it with ``_load_mirror('utils.fake_http')``."""
import asyncio
from contextlib import contextmanager
from http import HTTPStatus
from types import SimpleNamespace

import aiohttp

from gui import system
from gui.demo import _run_on_main
from utils import sql


def run(ui, coro, timeout=10):
    """Run ``coro`` on the app's event loop and return its result."""
    loop = ui.run_on_main(asyncio.get_event_loop)
    return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout)


@contextmanager
def kept_config(*keys):
    """Restore the app config ``keys`` afterwards."""
    config = system.manager.config
    kept = {key: config[key] for key in keys if key in config}

    def restore():
        for key in keys:
            if key in kept:
                config[key] = kept[key]
            elif key in config:
                del config[key]
    try:
        yield
    finally:
        _run_on_main(restore)


def set_config(ui, key, value):
    ui.run_on_main(lambda: system.manager.config.__setitem__(key, value))


def unset_config(ui, key):
    ui.run_on_main(lambda: system.manager.config.pop(key, None))


@contextmanager
def kept_settings(*fields):
    """Restore the ``settings`` rows ``fields`` afterwards."""
    kept = {field: sql.get_scalar(
        "SELECT value FROM settings WHERE field = ?", (field,))
        for field in fields}
    try:
        yield
    finally:
        for field, value in kept.items():
            clear_setting(field)
            if value is not None:
                sql.execute(
                    "INSERT INTO settings (field, value) VALUES (?, ?)",
                    (field, value))


def clear_setting(field):
    sql.execute("DELETE FROM settings WHERE field = ?", (field,))


class Interrupted(bytes):
    """A download that drops after its first half."""


class FakeAiohttp:
    """Stands in for the aiohttp module. Each request is recorded in
    ``requests`` as ``(method, url, kwargs, session kwargs)`` and answered
    with ``reply(method, url, kwargs)``, a ``(status, body)`` or
    ``(status, body, headers)``. By default it answers from ``files``, the
    body of each URL, or a 404 for None or a missing URL. A body is JSON
    data, text, bytes or ``Interrupted`` bytes.

    Each response is held open for ``delay`` seconds, and ``peak`` is the
    most that were open at once."""
    ClientError = aiohttp.ClientError
    ClientTimeout = aiohttp.ClientTimeout
    BasicAuth = aiohttp.BasicAuth

    def __init__(self, reply=None, files=None):
        self.reply = reply or self.serve
        self.files = {} if files is None else files
        self.requests = []
        self.delay = 0
        self.active = self.peak = 0

    @property
    def gets(self):
        """The URLs fetched with GET."""
        return [url for method, url, *_ in self.requests if method == 'GET']

    def serve(self, method, url, kwargs):
        body = self.files.get(url)
        return (404 if body is None else 200), body

    def ClientSession(self, **kwargs):
        return _Session(self, kwargs)

    @staticmethod
    def TCPConnector(resolver):
        return SimpleNamespace(resolver=resolver)


class _Session:
    closed = False

    def __init__(self, http, kwargs):
        self.http, self.kwargs = http, kwargs

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    def request(self, method, url, **kwargs):
        self.http.requests.append((method, url, kwargs, self.kwargs))
        return _Response(self.http, *self.http.reply(method, url, kwargs))

    def get(self, url, **kwargs):
        return self.request('GET', url, **kwargs)

    def post(self, url, **kwargs):
        return self.request('POST', url, **kwargs)

    def head(self, url, **kwargs):
        return self.request('HEAD', url, **kwargs)


class _Response:
    def __init__(self, http, status, body, headers=None):
        self.http, self.status, self.body = http, status, body
        self.headers = headers or {}
        self.reason = HTTPStatus(status).phrase
        self.content_type = ('text/html' if body is None
                             else 'application/json')
        self.content = self

    async def __aenter__(self):
        self.http.active += 1
        self.http.peak = max(self.http.peak, self.http.active)
        await asyncio.sleep(self.http.delay)
        return self

    async def __aexit__(self, *_):
        self.http.active -= 1
        return False

    def raise_for_status(self):
        if self.status >= 400:
            raise aiohttp.ClientError(f'{self.status} {self.reason}')

    async def json(self, **_):
        return self.body

    async def text(self):
        return self.body

    async def read(self):
        return bytes(self.body)

    async def iter_chunked(self, size):
        half = len(self.body) // 2
        yield bytes(self.body[:half])
        if isinstance(self.body, Interrupted):
            raise ConnectionError('Connection lost')
        yield bytes(self.body[half:])
