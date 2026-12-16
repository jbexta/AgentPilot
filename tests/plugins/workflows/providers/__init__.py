"""Helpers shared by the provider tests, loaded with
``gui.tests._load_mirror('plugins.workflows.providers.__init__')``."""
import asyncio
import json
from types import SimpleNamespace

from utils import sql


def run(ui, coro, timeout=30):
    """Run ``coro`` on the app's event loop and return its result."""
    loop = ui.run_on_main(asyncio.get_event_loop)
    return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout)


async def no_sleep(seconds):
    pass


class Response:
    """A canned aiohttp response, also usable as its context manager."""

    def __init__(self, body=None, status=200, content=b''):
        self.status = status
        self.ok = status < 400
        self._body = body
        self._content = content

    async def json(self):
        return self._body

    async def text(self):
        return self._body if isinstance(self._body, str) else str(self._body)

    async def read(self):
        return self._content

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError(f'HTTP {self.status}')

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        pass


def fake_aiohttp(calls, responses, form_data=None):
    """An ``aiohttp`` stand-in whose sessions record each request in
    ``calls`` as ``(method, url, kwargs)`` and answer them in turn with
    ``responses``, a list, or a function of ``(method, url)``."""

    def respond(method, url, kwargs):
        calls.append((method, url, kwargs))
        if callable(responses):
            return responses(method, url)
        return responses.pop(0)

    class ClientSession:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            pass

        def get(self, url, **kwargs):
            return respond('get', url, kwargs)

        def post(self, url, **kwargs):
            return respond('post', url, kwargs)

    return SimpleNamespace(ClientSession=ClientSession, FormData=form_data)


def expect_error(fn, error, *texts):
    """Assert ``fn()`` raises ``error`` with every one of ``texts``."""
    try:
        fn()
    except error as e:
        for text in texts:
            assert text in str(e), f"{text!r} not in {str(e)!r}"
        return e
    raise AssertionError(f"{error.__name__} wasn't raised")


def snapshot_api(api_name):
    """The id of an API and its models' rows, to undo a model sync."""
    api_id = sql.get_scalar("SELECT id FROM apis WHERE LOWER(name) = ?",
                            (api_name.lower(),))
    rows = sql.get_results(
        "SELECT id, name, kind, config, metadata, provider_plugin "
        "FROM models WHERE api_id = ?", (api_id,)) if api_id else []
    return api_id, rows


def restore_api(api_name, snapshot):
    """Undo a model sync: drop the API's new models and API, and restore
    the models it overwrote."""
    old_id, rows = snapshot
    api_id = sql.get_scalar("SELECT id FROM apis WHERE LOWER(name) = ?",
                            (api_name.lower(),))
    if api_id is None:
        return
    keep = [row[0] for row in rows]
    sql.execute(
        f"DELETE FROM models WHERE api_id = ? "
        f"AND id NOT IN ({','.join('?' * len(keep))})", (api_id, *keep))
    for id_, name, kind, config, metadata, plugin in rows:
        sql.execute(
            "UPDATE models SET name = ?, kind = ?, config = ?, metadata = ?, "
            "provider_plugin = ? WHERE id = ?",
            (name, kind, config, metadata, plugin, id_))
    if old_id is None:
        sql.execute("DELETE FROM apis WHERE id = ?", (api_id,))


def synced_models(api_name, names):
    """``{name: (kind, plugin, config, metadata)}`` of an API's models
    named in ``names``."""
    return {row[0]: (row[1], row[2], json.loads(row[3]), json.loads(row[4]))
            for row in sql.get_results(
                "SELECT m.name, m.kind, m.provider_plugin, m.config, "
                "m.metadata FROM models m JOIN apis a ON m.api_id = a.id "
                f"WHERE LOWER(a.name) = ? AND m.name IN "
                f"({','.join('?' * len(names))})",
                (api_name.lower(), *names))}
