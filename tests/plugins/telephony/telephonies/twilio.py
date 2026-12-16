import base64
import hashlib
import hmac
import json
from types import SimpleNamespace

from gui import system
from gui.tests import _load_mirror

FEATURES = 'Plugins/telephony/Twilio'
API = 'https://api.twilio.com/2010-04-01/Accounts/AC_zz'
VOICE_API = 'https://voice.twilio.com/v1'
_tel = _load_mirror('plugins.telephony.managers.telephony')


def _twilio(token='TOKEN_zz', **settings):
    """A Twilio provider apart from the app's, with fake settings and
    credentials."""
    cls = type(system.manager.telephony.providers['twilio'])
    manager = SimpleNamespace(
        setting=lambda key, default='': settings.get(key, default),
        public_url=_tel.URL)
    twilio = cls(manager)
    twilio.credentials = lambda: {'client_key': 'AC_zz', 'api_key': token}
    return twilio


def _http(routes):
    """A fake HTTP layer answering ``routes[(method, path)]``, a
    (status, body) or a body for 200."""
    def reply(method, url, kwargs):
        answer = routes[(method, url.removeprefix(API))]
        return answer if isinstance(answer, tuple) else (200, answer)
    return _tel._FakeHttp(reply)


def _run(ui, twilio, http, coro_fn):
    with _tel._globals(type(twilio)._request, aiohttp=http.module):
        return _tel._await(ui, coro_fn())


def _sent(http):
    """Each request as (method, path, query params, form)."""
    return [(method, url.removeprefix(API), kwargs.get('params'),
             kwargs.get('data')) for method, url, kwargs, _ in http.requests]


def _signature(token, url, form):
    signed = url + ''.join(f'{k}{v}' for k, v in sorted(form.items()))
    return base64.b64encode(hmac.new(
        token.encode(), signed.encode(), hashlib.sha1).digest()).decode()


def test_requests(main, ui):
    twilio = _twilio()
    with ui.feature(f'{FEATURES}/requests'):
        http = _http({
            ('GET', '/Thing.json'): {'sid': 'X1'},
            ('GET', f'{VOICE_API}/Other'): {'ok': True},
            ('POST', '/Bad.json'): (400, {'message': 'Invalid number'}),
        })
        assert _run(ui, twilio, http, lambda: twilio._request(
            'GET', '/Thing.json', params={'a': 1})) == {'sid': 'X1'}
        assert _run(ui, twilio, http, lambda: twilio._request(
            'GET', f'{VOICE_API}/Other')) == {'ok': True}
        assert http.requests[-1][1] == f'{VOICE_API}/Other', (
            "A full URL wasn't used as it is")
        try:
            _run(ui, twilio, http, lambda: twilio._request('POST', '/Bad.json'))
            raise AssertionError("An error response didn't raise")
        except Exception as e:
            assert str(e) == 'Invalid number', e


def test_twiml(main, ui):
    cls = type(system.manager.telephony.providers['twilio'])
    with ui.feature(f'{FEATURES}/TwiML'):
        assert cls.sip_address(_tel.SIP, {}) == f'{_tel.SIP};secure=true'
        address = cls.sip_address(_tel.SIP, {'X-AP-Token': 'a b',
                                             'X-AP-Caller': '+441'})
        assert address == (f'{_tel.SIP};secure=true'
                           '?X-AP-Token=a+b&X-AP-Caller=%2B441'), address
        assert cls.twiml(_tel.SIP, {'A': '1', 'B': '2'}) == (
            f'<Response><Dial><Sip>{_tel.SIP};secure=true?A=1&amp;B=2'
            '</Sip></Dial></Response>')


def test_account_setup(main, ui):
    twilio = _twilio(from_number=_tel.FROM)
    with ui.feature(f'{FEATURES}/ensure_allowed_countries()'):
        url = f'{VOICE_API}/DialingPermissions/BulkCountryUpdates'
        http = _http({('POST', url): {}})
        _run(ui, twilio, http,
             lambda: twilio.ensure_allowed_countries(['GB', 'US']))
        (_, path, _, form), = _sent(http)
        assert path == url
        assert json.loads(form['UpdateRequest']) == [
            {'iso_code': 'GB', 'low_risk_numbers_enabled': 'true'},
            {'iso_code': 'US', 'low_risk_numbers_enabled': 'true'}]

    with ui.feature(f'{FEATURES}/caller_ids()'):
        http = _http({
            ('GET', '/IncomingPhoneNumbers.json'): {
                'incoming_phone_numbers': [{'phone_number': '+441'}]},
            ('GET', '/OutgoingCallerIds.json'): {
                'outgoing_caller_ids': [{'phone_number': '+442'}]},
        })
        assert _run(ui, twilio, http, twilio.caller_ids) == ['+441', '+442']

    with ui.feature(f'{FEATURES}/register_webhook()'):
        unset = _twilio()
        http = _http({})
        _run(ui, unset, http, lambda: unset.register_webhook(_tel.URL))
        assert http.requests == [], "A webhook was set without a From number"


def test_webhooks(main, ui):
    twilio = _twilio()
    url = f'{_tel.URL}/telephony/twilio'
    form = {'CallSid': 'CA1', 'CallStatus': 'completed', 'From': '+441'}

    with ui.feature(f'{FEATURES}/verify_webhook()'):
        good = {'X-Twilio-Signature': _signature('TOKEN_zz', url, form)}
        assert twilio.verify_webhook(url, good, b'', form)
        assert not twilio.verify_webhook(
            url, good, b'', {**form, 'CallStatus': 'busy'})
        assert not twilio.verify_webhook(url + '?x=1', good, b'', form)
        assert not twilio.verify_webhook(url, {}, b'', form)
        assert not _twilio(token='').verify_webhook(url, good, b'', form), (
            "Without an auth token webhooks should be refused")

    with ui.feature(f'{FEATURES}/parse_webhook()'):
        for status in ('completed', 'busy', 'failed', 'no-answer',
                       'canceled'):
            assert twilio.parse_webhook({}, {
                **form, 'CallStatus': status, 'Direction': 'outbound-api',
                'To': '+442'}) == {
                'event': 'ended', 'call_id': 'CA1',
                'direction': 'outbound-api', 'from': '+441', 'to': '+442'}
        for status in ('queued', 'ringing', 'in-progress', None):
            assert twilio.parse_webhook({}, {**form,
                                             'CallStatus': status}) is None
