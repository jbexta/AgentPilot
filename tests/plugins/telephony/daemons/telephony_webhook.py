import asyncio
import json
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from types import SimpleNamespace

import pycloudflared

from gui import system
from gui.tests import _load_mirror

FEATURES = 'Plugins/telephony/Webhook daemon'
_tel = _load_mirror('plugins.telephony.managers.telephony')
_twilio = _load_mirror('plugins.telephony.carriers.twilio')


class _Manager:
    """Stands in for the telephony manager, recording what the daemon
    hands it."""

    def __init__(self, **settings):
        self.settings = settings
        self.public_url = _tel.URL
        self.providers = {}
        self.events = []
        self.incoming = []
        self.registered = []
        self.unwrapped = []
        self.event_type = 'live.transport.incoming'

    def setting(self, key, default=''):
        return self.settings.get(key, default)

    def sip_uri(self):
        return _tel.SIP

    async def on_provider_event(self, name, headers, body):
        self.events.append((name, dict(body)))

    async def on_openai_incoming(self, session_id, sip_headers):
        await asyncio.sleep(2)
        self.incoming.append((session_id, sip_headers))

    async def register_public_url(self, url):
        self.registered.append(url)

    def openai_client(self):
        def unwrap(body, headers):
            if headers.get('webhook-signature') != 'good':
                raise ValueError('bad signature')
            self.unwrapped.append(json.loads(body))
            return SimpleNamespace(type=self.event_type, data=SimpleNamespace(
                model_dump=lambda: json.loads(body)))
        return SimpleNamespace(webhooks=SimpleNamespace(unwrap=unwrap))


class _Stub:
    """A provider whose webhooks verify when ``ok``."""

    def __init__(self, ok=True):
        self.ok = ok
        self.verified = []

    def verify_webhook(self, url, headers, raw_body, form):
        self.verified.append((url, raw_body, dict(form)))
        return self.ok


class _Process:
    def __init__(self):
        self.returncode = None
        self.terminated = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = -15


def _daemon(manager):
    """A daemon apart from the running one, following ``manager``."""
    cls = system.manager.daemons.available_daemons['telephony_webhook']
    return type('ZZ_Daemon', (cls,), {'manager': manager})(system.manager)


def _free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def _request(port, path, body=None, headers=None, form=None):
    """POST ``body`` (JSON) or ``form`` to the listener, or GET without.
    Returns (status, text, content type)."""
    data = None
    headers = dict(headers or {})
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers['Content-Type'] = 'application/x-www-form-urlencoded'
    elif body is not None:
        data = json.dumps(body).encode()
        headers['Content-Type'] = 'application/json'
    request = urllib.request.Request(f'http://127.0.0.1:{port}{path}',
                                     data=data, headers=headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=10) as resp:
            return (resp.status, resp.read().decode(),
                    resp.headers.get_content_type())
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(), None


def _refused(port):
    try:
        _request(port, '/health')
    except urllib.error.URLError:
        return True
    return False


def test_routes(main, ui):
    port = _free_port()
    manager = _Manager(port=port)
    daemon = _daemon(manager)
    twilio = _twilio._twilio()
    stub = _Stub()
    manager.providers = {'stub': stub, 'twilio': twilio}
    _tel._await(ui, daemon._serve())
    try:
        with ui.feature(FEATURES):
            assert ui.run_on_main(lambda: daemon._runner.addresses) == [
                ('127.0.0.1', port)], "The listener isn't on localhost only"

        with ui.feature(f'{FEATURES}/health'):
            assert _request(port, '/health')[:2] == (200, 'ok')

        with ui.feature(f'{FEATURES}/provider webhooks'):
            assert _request(port, '/telephony/stub?x=1',
                            body={'a': 1})[0] == 200
            assert manager.events == [('stub', {'a': 1})], manager.events
            url, raw_body, form = stub.verified[-1]
            assert url == f'{_tel.URL}/telephony/stub?x=1', url
            assert json.loads(raw_body) == {'a': 1} == form

            form = {'CallSid': 'CA1', 'CallStatus': 'completed'}
            signed = {'X-Twilio-Signature': _twilio._signature(
                'TOKEN_zz', f'{_tel.URL}/telephony/twilio', form)}
            assert _request(port, '/telephony/twilio', form=form,
                            headers=signed)[0] == 200
            assert manager.events[-1] == ('twilio', form)

            stub.ok = False
            count = len(manager.events)
            for path, kwargs in (
                    ('/telephony/stub', {'body': {'a': 2}}),
                    ('/telephony/twilio', {'form': form}),
                    ('/telephony/nobody', {'body': {'a': 3}})):
                assert _request(port, path, **kwargs)[0] == 403, path
            assert len(manager.events) == count, "An unverified event passed"

        with ui.feature(f'{FEATURES}/Twilio voice'):
            voice = f'{_tel.URL}/twilio/voice'
            form = {'CallSid': 'CA2', 'From': '+441'}
            signed = {'X-Twilio-Signature': _twilio._signature(
                'TOKEN_zz', voice, form)}
            status, text, content_type = _request(
                port, '/twilio/voice', form=form, headers=signed)
            assert (status, content_type) == (200, 'text/xml')
            assert text == type(twilio).twiml(_tel.SIP, {}), text
            assert _request(port, '/twilio/voice', form=form)[0] == 403
            del manager.providers['twilio']
            assert _request(port, '/twilio/voice', form=form)[:2] == (
                200, '<Response><Reject/></Response>')

        with ui.feature(f'{FEATURES}/OpenAI webhooks'):
            event = {'session_id': 'sess_zz', 'sip_headers': [
                {'name': 'X-AP-Token', 'value': 'tok'}]}
            began = time.monotonic()
            assert _request(port, '/openai', body=event, headers={
                'webhook-signature': 'good'})[0] == 200
            assert time.monotonic() - began < 1.5, (
                "The webhook waited for the call to be handled")
            assert manager.unwrapped == [event]
            ui.wait_until(lambda: manager.incoming, timeout=5,
                          message="The call wasn't handed to the manager")
            assert manager.incoming == [('sess_zz', event['sip_headers'])]

            manager.event_type = 'live.call.incoming'
            _request(port, '/openai', body={'session_id': 'sess_zz2'},
                     headers={'webhook-signature': 'good'})
            manager.event_type = 'realtime.call.incoming'
            _request(port, '/openai', body={'session_id': 'sess_zz3'},
                     headers={'webhook-signature': 'good'})
            assert _request(port, '/openai', body={'session_id': 'sess_zz4'},
                            headers={'webhook-signature': 'forged'})[0] >= 500
            time.sleep(2.5)
            assert [s for s, _ in manager.incoming] == ['sess_zz', 'sess_zz2'], (
                manager.incoming)
    finally:
        _tel._await(ui, daemon._close())


def test_loop(main, ui):
    port = _free_port()
    manager = _Manager(port=port, provider='twilio')
    daemon = _daemon(manager)
    opened = []

    async def open_tunnel():
        opened.append(time.monotonic())
        daemon._tunnel = SimpleNamespace(tunnel=_tel.URL, process=_Process())
        daemon._checked = time.time()

    async def reachable(url, timeout=120):
        return True

    daemon._open_tunnel = open_tunnel
    daemon._wait_reachable = reachable
    run = _tel._start(ui, daemon.start())
    try:
        ui.wait_until(lambda: daemon._runner is not None and opened,
                      timeout=5, message="The listener didn't start")

        with ui.feature(f'{FEATURES}/tunnel reopened'):
            process = daemon._tunnel.process
            process.returncode = 1
            ui.wait_until(lambda: len(opened) == 2, timeout=8,
                          message="An exited tunnel wasn't reopened")
            assert daemon._tunnel.process is not process

        with ui.feature(f'{FEATURES}/listener follows the provider'):
            assert _request(port, '/health')[:2] == (200, 'ok'), (
                "The listener isn't serving on the configured port")
            process = daemon._tunnel.process
            manager.settings['provider'] = ''
            ui.wait_until(lambda: daemon._runner is None, timeout=8,
                          message="The listener didn't stop")
            assert _refused(port), "The port still answers"
            assert process.terminated and daemon._tunnel is None
    finally:
        daemon.stop()
        run.result(10)
    assert daemon._runner is None


class _Cloudflare:
    """Stands in for pycloudflared's try_cloudflare."""

    def __init__(self):
        self.running = {}
        self.calls = []
        self.error = None

    def __call__(self, port, *args):
        self.calls.append(port)
        self.running[port] = 'tunnel'
        if self.error:
            raise self.error
        return SimpleNamespace(tunnel='https://zz.trycloudflare.com',
                               process=_Process())


def test_tunnel(main, ui):
    port = _free_port()
    manager = _Manager(port=port, provider='twilio')
    daemon = _daemon(manager)
    cloudflare = _Cloudflare()
    reach = {'ok': False, 'urls': []}

    async def reachable(url, timeout=120):
        reach['urls'].append(url)
        return reach['ok']

    daemon._wait_reachable = reachable
    original = pycloudflared.try_cloudflare
    pycloudflared.try_cloudflare = cloudflare
    try:
        with ui.feature(f'{FEATURES}/tunnel reachability'):
            cloudflare.error = RuntimeError('no route')
            _tel._await(ui, daemon._open_tunnel())
            assert daemon._tunnel is None and port not in cloudflare.running
            cloudflare.error = None

            _tel._await(ui, daemon._open_tunnel())
            assert reach['urls'] == ['https://zz.trycloudflare.com']
            assert daemon._tunnel is None and manager.registered == [], (
                "An unreachable tunnel was registered")
            assert port not in cloudflare.running

            reach['ok'] = True
            _tel._await(ui, daemon._open_tunnel())
            assert daemon._tunnel.tunnel == 'https://zz.trycloudflare.com'
            assert manager.registered == ['https://zz.trycloudflare.com']
            assert cloudflare.calls == [port] * 3

            _check_wait_reachable(ui, daemon)
    finally:
        pycloudflared.try_cloudflare = original
        daemon._tunnel = None


def _check_wait_reachable(ui, daemon):
    """The real ``_wait_reachable``, over a fake HTTP layer."""
    answers = {'dns': [{'type': 5, 'data': 'cname'},
                       {'type': 1, 'data': '203.0.113.7'}],
               'health': (200, 'ok')}

    def reply(method, url, kwargs):
        if url == 'https://cloudflare-dns.com/dns-query':
            return 200, {'Answer': answers['dns']}
        return answers['health']
    http = _tel._FakeHttp(reply)
    wait = type(daemon)._wait_reachable
    url = 'https://zz.trycloudflare.com'
    with _tel._globals(wait, aiohttp=http.module):
        assert _tel._await(ui, wait(daemon, url))
        (_, _, dns_kwargs, _), (_, health, _, session) = http.requests
        assert dns_kwargs['params'] == {'name': 'zz.trycloudflare.com',
                                        'type': 'A'}
        assert health == f'{url}/health'
        resolver = session['connector'].resolver
        resolved = _tel._await(ui, resolver.resolve('zz.trycloudflare.com',
                                                    443))
        assert resolved[0]['host'] == '203.0.113.7', resolved

        answers['dns'] = []
        http.requests.clear()
        assert not _tel._await(ui, wait(daemon, url, timeout=0.01)), (
            "A hostname that doesn't resolve was reachable")
        assert len(http.requests) == 1, "The health check ran without an IP"
