import base64
import time
from types import SimpleNamespace

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
)
from cryptography.hazmat.primitives.serialization import (
    Encoding, PublicFormat,
)

from gui import system
from gui.tests import _load_mirror

FEATURES = 'Plugins/telephony/Telnyx'
API = 'https://api.telnyx.com/v2'
_tel = _load_mirror('plugins.telephony.managers.telephony')


def _telnyx(public_key='', **settings):
    """A Telnyx provider apart from the app's, with fake settings and
    credentials."""
    cls = type(system.manager.telephony.providers['telnyx'])
    manager = SimpleNamespace(
        setting=lambda key, default='': settings.get(key, default),
        public_url=_tel.URL)
    telnyx = cls(manager)
    telnyx.credentials = lambda: {'api_key': 'KEY_zz',
                                  'public_key': public_key}
    return telnyx


def _http(routes):
    """A fake HTTP layer answering ``routes[(method, path)]``, a
    (status, body) or a body for 200."""
    def reply(method, url, kwargs):
        answer = routes[(method, url.removeprefix(API))]
        return answer if isinstance(answer, tuple) else (200, answer)
    return _tel._FakeHttp(reply)


def _run(ui, telnyx, http, coro_fn):
    with _tel._globals(type(telnyx)._request, aiohttp=http.module):
        return _tel._await(ui, coro_fn())


def _sent(http):
    """Each request as (method, path, json payload)."""
    return [(method, url.removeprefix(API), kwargs.get('json'))
            for method, url, kwargs, _ in http.requests]


def test_requests(main, ui):
    telnyx = _telnyx()
    with ui.feature(f'{FEATURES}/requests'):
        http = _http({
            ('GET', '/thing'): {'data': {'id': 1}, 'meta': {}},
            ('DELETE', '/thing'): (204, None),
            ('POST', '/bad'): (422, {'errors': [{'detail': 'Invalid'}]}),
        })
        assert _run(ui, telnyx, http,
                    lambda: telnyx._request('GET', '/thing')) == {'id': 1}
        assert _run(ui, telnyx, http,
                    lambda: telnyx._request('DELETE', '/thing')) == {}
        try:
            _run(ui, telnyx, http,
                 lambda: telnyx._request('POST', '/bad', {'x': 1}))
            raise AssertionError("An error response didn't raise")
        except Exception as e:
            assert e.args == ([{'detail': 'Invalid'}],), e.args


def test_account_setup(main, ui):
    telnyx = _telnyx(telnyx_connection_id='conn_zz')
    profile = {'id': 'prof_1', 'whitelisted_destinations': ['GB']}

    with ui.feature(f'{FEATURES}/create_application()'):
        http = _http({
            ('GET', '/outbound_voice_profiles'): {'data': []},
            ('POST', '/outbound_voice_profiles'): {
                'data': {'id': 'prof_1'}},
            ('PATCH', '/outbound_voice_profiles/prof_1'): {'data': profile},
            ('GET', '/call_control_applications'): {'data': [
                {'id': 'other', 'application_name': 'Other'}]},
            ('POST', '/call_control_applications'): {'data': {'id': 'app_1'}},
        })
        assert _run(ui, telnyx, http, lambda: telnyx.create_application(
            _tel.URL, ['GB'])) == 'app_1'

        unbound = {'id': 'app_2', 'application_name': 'AgentPilot'}
        http = _http({
            ('GET', '/outbound_voice_profiles'): {'data': [profile]},
            ('GET', '/call_control_applications'): {'data': [unbound]},
            ('PATCH', '/call_control_applications/app_2'): {'data': {}},
        })
        assert _run(ui, telnyx, http, lambda: telnyx.create_application(
            '', ['GB'])) == 'app_2', "The existing application wasn't reused"
        assert _sent(http)[-1][:2] == (
            'PATCH', '/call_control_applications/app_2'), (
            "The unbound application wasn't bound to the profile")

        bound = {**unbound, 'outbound': {'outbound_voice_profile_id': 'p'}}
        http = _http({
            ('GET', '/outbound_voice_profiles'): {'data': [profile]},
            ('GET', '/call_control_applications'): {'data': [bound]},
        })
        assert _run(ui, telnyx, http, lambda: telnyx.create_application(
            _tel.URL, ['GB'])) == 'app_2'
        assert len(http.requests) == 2, _sent(http)

    with ui.feature(f'{FEATURES}/ensure_allowed_countries()'):
        widened = {**profile, 'whitelisted_destinations': ['FR', 'GB', 'US']}
        http = _http({
            ('GET', '/outbound_voice_profiles'): {'data': [profile]},
            ('PATCH', '/outbound_voice_profiles/prof_1'): {'data': widened},
        })
        assert _run(ui, telnyx, http, lambda: telnyx.ensure_allowed_countries(
            ['US', 'GB', 'FR'])) == widened
        assert _sent(http)[-1] == (
            'PATCH', '/outbound_voice_profiles/prof_1',
            {'whitelisted_destinations': ['FR', 'GB', 'US']})
        http = _http({('GET', '/outbound_voice_profiles'): {'data': [
            profile]}})
        assert _run(ui, telnyx, http, lambda: telnyx.ensure_allowed_countries(
            ['GB'])) == profile
        assert len(http.requests) == 1, "An unchanged whitelist was updated"

    with ui.feature(f'{FEATURES}/caller_ids()'):
        http = _http({
            ('GET', '/phone_numbers'): {'data': [{'phone_number': '+441'}]},
            ('GET', '/verified_numbers'): {'data': [
                {'phone_number': '+442', 'verified_at': '2026-01-01'},
                {'phone_number': '+443', 'verified_at': None}]},
        })
        assert _run(ui, telnyx, http, telnyx.caller_ids) == ['+441', '+442']

    with ui.feature(f'{FEATURES}/register_webhook()'):
        unset = _telnyx()
        http = _http({})
        _run(ui, unset, http, lambda: unset.register_webhook(_tel.URL))
        assert http.requests == [], "A webhook was set without a connection"


def test_webhooks(main, ui):
    key = Ed25519PrivateKey.generate()
    public_key = base64.b64encode(key.public_key().public_bytes(
        Encoding.Raw, PublicFormat.Raw)).decode()
    telnyx = _telnyx(public_key=public_key)
    body = b'{"data": {"event_type": "call.answered"}}'

    def signed(timestamp, raw_body=body):
        signature = key.sign(f'{timestamp}|'.encode() + raw_body)
        return {'telnyx-timestamp': str(timestamp),
                'telnyx-signature-ed25519': base64.b64encode(
                    signature).decode()}

    def verify(headers, raw_body=body, provider=telnyx):
        return provider.verify_webhook(_tel.URL, headers, raw_body, {})

    with ui.feature(f'{FEATURES}/verify_webhook()'):
        now = int(time.time())
        assert verify(signed(now)), "A good signature was refused"
        assert not verify(signed(now), body + b' '), "A changed body passed"
        assert not verify(signed(now - 400)), "An old webhook passed"
        assert not verify({**signed(now), 'telnyx-signature-ed25519': '!!'})
        assert not verify({'telnyx-timestamp': str(now)})
        other = Ed25519PrivateKey.generate().sign(f'{now}|'.encode() + body)
        assert not verify({'telnyx-timestamp': str(now),
                           'telnyx-signature-ed25519':
                               base64.b64encode(other).decode()})
        assert verify({}, provider=_telnyx()), (
            "Without a public key webhooks should be accepted")

    with ui.feature(f'{FEATURES}/parse_webhook()'):
        def event(event_type, direction='outgoing'):
            return telnyx.parse_webhook({}, {'data': {
                'event_type': event_type, 'payload': {
                    'call_control_id': 'leg_1', 'direction': direction,
                    'from': '+441', 'to': '+442'}}})

        call = {'call_id': 'leg_1', 'from': '+441', 'to': '+442'}
        assert event('call.initiated', 'incoming') == {
            'event': 'incoming', 'direction': 'incoming', **call}
        assert event('call.initiated') == {
            'event': 'started', 'direction': 'outgoing', **call}
        assert event('call.answered')['event'] == 'answered'
        assert event('call.hangup')['event'] == 'ended'
        assert event('call.bridged') is None
        assert telnyx.parse_webhook({}, {}) is None
