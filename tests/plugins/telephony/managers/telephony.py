import asyncio
import json
import time
from contextlib import contextmanager
from types import SimpleNamespace

import aiohttp
import httpx
from openai import NotFoundError
from PySide6.QtWidgets import QInputDialog, QMessageBox

from gui import system
from gui.demo import open_dialog
from gui.tests import _load_mirror
from utils import sql

fh = _load_mirror('utils.fake_http')
FEATURES = 'Plugins/telephony/Telephony manager'
FROM = '+440000000001'
URL = 'https://zz-tunnel.example'
SIP = 'sip:proj_zz@sip.api.openai.com;transport=tls'
TOKEN = 'X-AP-Token'


def _mgr():
    return system.manager.telephony


def _await(ui, coro, timeout=30):
    """Run ``coro`` on the app's event loop and return its result."""
    return _start(ui, coro).result(timeout)


def _start(ui, coro):
    """Start ``coro`` on the app's event loop without waiting for it."""
    loop = ui.run_on_main(asyncio.get_event_loop)
    return asyncio.run_coroutine_threadsafe(coro, loop)


@contextmanager
def _patched(obj, **attrs):
    """Set attributes of ``obj``, restoring (or removing) them after."""
    missing = object()
    saved = {name: vars(obj).get(name, missing) for name in attrs}
    for name, value in attrs.items():
        setattr(obj, name, value)
    try:
        yield obj
    finally:
        for name, value in saved.items():
            if value is missing:
                delattr(obj, name)
            else:
                setattr(obj, name, value)


@contextmanager
def _globals(fn, **values):
    """Replace names in the module globals of the function ``fn``."""
    module = fn.__globals__
    saved = {name: module[name] for name in values}
    module.update(values)
    try:
        yield
    finally:
        module.update(saved)


def _recorder(calls, name, result=None):
    """An async function recording its arguments in ``calls``."""
    async def record(*args, **kwargs):
        calls.append((name, *args))
        return result
    return record


class _FakeProvider:
    """A provider recording each call, raising the errors queued for a
    method in ``errors``."""
    name = 'fake'

    def __init__(self, api_key='key'):
        self.api_key = api_key
        self.calls = []
        self.errors = {}
        self.numbers = []

    def credentials(self):
        return {'api_key': self.api_key}

    def called(self, method):
        return [call[1:] for call in self.calls if call[0] == method]

    def _record(self, method, *args):
        self.calls.append((method, *args))
        if self.errors.get(method):
            raise self.errors[method].pop(0)

    async def place_call(self, from_number, to_number, sip_uri, headers):
        self._record('place_call', from_number, to_number, sip_uri, headers)
        return 'agent-leg'

    async def connect_contact(self, call_id, from_number, to_number):
        self._record('connect_contact', call_id, from_number, to_number)
        return 'contact-leg'

    async def bridge(self, call_id, sip_uri, headers):
        self._record('bridge', call_id, sip_uri, headers)

    async def hangup(self, call_id):
        self._record('hangup', call_id)

    async def caller_ids(self):
        self._record('caller_ids')
        return list(self.numbers)

    def parse_webhook(self, headers, body):
        return body or None

    async def register_webhook(self, public_url):
        self._record('register_webhook', public_url)

    async def ensure_allowed_countries(self, allowed_countries):
        self._record('ensure_allowed_countries', allowed_countries)

    async def create_application(self, public_url, allowed_countries):
        self._record('create_application', public_url, allowed_countries)
        return 'app-zz'

    async def request_number_verification(self, number):
        self._record('request_number_verification', number)
        return '123456'

    async def submit_number_verification(self, number, code):
        self._record('submit_number_verification', number, code)


class _FakeOpenAI:
    """Stands in for the OpenAI client's live sessions and webhooks."""

    def __init__(self):
        self.calls = []
        self.errors = {}
        self.live = SimpleNamespace(sessions=SimpleNamespace(
            accept=self._method('accept'), reject=self._method('reject')))
        self.webhooks = SimpleNamespace(
            update=self._method('update'),
            delete=self._method('delete'),
            list=self._method('list', SimpleNamespace(data=[
                SimpleNamespace(id='we_stale', name='AgentPilot telephony'),
                SimpleNamespace(id='we_other', name='Something else')])),
            create=self._method('create', SimpleNamespace(
                id='we_new', signing_secret='whsec_zz')),
        )

    def called(self, method):
        return [call[1:] for call in self.calls if call[0] == method]

    def _method(self, name, result=None):
        async def call(*args, **kwargs):
            self.calls.append((name, *args, kwargs))
            if self.errors.get(name):
                raise self.errors[name].pop(0)
            return result
        return call


class _FakeHttp(fh.FakeAiohttp):
    """Patched in as a module's ``aiohttp`` global with ``_globals``."""

    @property
    def module(self):
        return self


def _connection_error():
    key = SimpleNamespace(host='api.zz.example', port=443, ssl=True)
    return aiohttp.ClientConnectorError(key, OSError(-2, 'DNS dropped'))


@contextmanager
def _telephony(provider=None, public_url=URL, **settings):
    """The manager with fake settings, ``provider`` and OpenAI client, and
    its runtime state and messages kept apart. Yields the shown messages
    and the OpenAI client.

    ``provider`` isn't a setting, so the webhook daemon stays off."""
    mgr = _mgr()
    shown = []
    client = _FakeOpenAI()
    settings.setdefault('openai_project_id', 'proj_zz')
    with _patched(
            mgr, setting=lambda key, default='': settings.get(key, default),
            provider=lambda: provider, public_url=public_url,
            providers={'fake': provider, 'telnyx': provider,
                       'twilio': provider},
            openai_client=lambda: client, pending={}, calls={},
            handled_sessions=set()), \
            _globals(type(mgr).start_call, display_message=(
                lambda message='', *args, **kwargs: shown.append(
                    (message, kwargs.get('icon'))))):
        yield SimpleNamespace(shown=shown, client=client)


def _contact(name, phone, nested=True):
    """Add a contact with ``phone``, returning its uuid."""
    config = ({'members': [{'config': {'phone_number': phone}}]}
              if nested else {'phone_number': phone})
    sql.execute("INSERT INTO entities (name, kind, config) "
                "VALUES (?, 'CONTACT', ?)", (name, json.dumps(config)))
    return sql.get_scalar("SELECT uuid FROM entities WHERE name = ?", (name,))


def _delete_entities():
    sql.execute("DELETE FROM entities WHERE name GLOB 'ZZ_tel*'")


def _live_agent():
    uuid = sql.get_scalar(
        "SELECT uuid FROM entities WHERE name = 'Live (Guest)'")
    assert uuid, "The baked Live (Guest) agent is missing"
    return uuid


def _prompt(ui, text=None):
    """Answer the open input dialog with ``text``, or cancel it. Returns
    its label and the text it opened with."""
    dialog = ui.wait_for_modal(QInputDialog, timeout=5)
    shown = ui.run_on_main(lambda: (dialog.labelText(), dialog.textValue()))
    if text is None:
        ui.press('esc')
    else:
        ui.hotkey('ctrl', 'a')
        ui.type_text(text)
        ui.press('enter')
    # the dialog is deleted once answered
    ui.wait_until(lambda: open_dialog() is not dialog,
                  message="The input dialog didn't close")
    return shown


def _token(provider):
    return provider.called('place_call')[-1][3][TOKEN]


def test_state(main, ui):
    mgr = _mgr()
    with ui.feature(f'{FEATURES}/load()'):
        fresh = type(mgr)(system.manager)
        ui.run_on_main(fresh.load)
        assert set(fresh.providers) == {'telnyx', 'twilio'}, fresh.providers
        assert all(p.manager is fresh for p in fresh.providers.values())
        declared = sql.get_results(
            "SELECT name FROM secrets WHERE kind = 'telephony'",
            return_type='list')
        for name in ('TELNYX_API_KEY', 'TELNYX_PUBLIC_KEY',
                     'TWILIO_ACCOUNT_SID', 'TWILIO_AUTH_TOKEN'):
            assert name in declared, f"{name} isn't on the Secrets page"

    with ui.feature(f'{FEATURES}/take_over()'):
        fresh = type(mgr)(system.manager)
        fresh.take_over(mgr)
        for attr in ('pending', 'calls', 'public_url', 'handled_sessions'):
            assert getattr(fresh, attr) is getattr(mgr, attr), attr
        partial = type(mgr)(system.manager)
        partial.take_over(SimpleNamespace(public_url=URL))
        assert (partial.public_url, partial.pending) == (URL, {})

    with ui.feature(f'{FEATURES}/state'), fh.kept_settings('telephony_state'):
        fh.clear_setting('telephony_state')
        assert mgr.state() == {}
        mgr.save_state(openai_webhook_id='we_1')
        mgr.save_state(openai_webhook_secret='whsec_1')
        assert mgr.state() == {'openai_webhook_id': 'we_1',
                               'openai_webhook_secret': 'whsec_1'}
        mgr.save_state(openai_webhook_id='we_2')
        assert mgr.state()['openai_webhook_id'] == 'we_2'
        assert sql.get_scalar(
            "SELECT COUNT(*) FROM settings "
            "WHERE field = 'telephony_state'") == 1

    with ui.feature(f'{FEATURES}/sip_uri()'):
        with _telephony():
            assert mgr.sip_uri() == SIP, mgr.sip_uri()

    with ui.feature(f'{FEATURES}/allowed_countries()'):
        with _telephony():
            assert mgr.allowed_countries() == ['GB']
        with _telephony(allowed_countries=' gb, us ,, Fr '):
            assert mgr.allowed_countries() == ['GB', 'US', 'FR']
        with _telephony(allowed_countries=''):
            assert mgr.allowed_countries() == []


def test_contacts_and_rules(main, ui):
    mgr = _mgr()
    try:
        with ui.feature(f'{FEATURES}/contact()'):
            ann = _contact('ZZ_tel_Ann', '+44 7700 900111')
            bob = _contact('ZZ_tel_Bob', '07700900222', nested=False)
            assert mgr.contact('+447700900111') == (ann, 'ZZ_tel_Ann')
            assert mgr.contact('sip:+447700900222@sip.telnyx.com') == (
                bob, 'ZZ_tel_Bob'), "A SIP address didn't match"
            assert mgr.contact('+15550000099') == (None, None)

        with ui.feature(f'{FEATURES}/rule_agent()'):
            rules = [
                {'direction': 'Incoming', 'contacts': [ann], 'agent': 'a1'},
                {'direction': 'Outgoing', 'contacts': ['unsaved'],
                 'agent': 'a2'},
                {'direction': 'Incoming', 'contacts': None, 'agent': 'a3'},
                {'direction': 'Incoming', 'contacts': [ann, 'unsaved'],
                 'agent': 'a4'},
            ]
            with _telephony(**{'rules.data': rules}):
                assert mgr.rule_agent('Incoming', ann) == 'a1', (
                    "The first matching rule didn't win")
                assert mgr.rule_agent('Incoming', None) == 'a4'
                assert mgr.rule_agent('Outgoing', None) == 'a2'
                assert mgr.rule_agent('Outgoing', ann) is None
                assert mgr.rule_agent('Incoming', bob) is None
            with _telephony():
                assert mgr.rule_agent('Incoming', None) is None
    finally:
        _delete_entities()


def test_caller_ids(main, ui):
    mgr = _mgr()
    with ui.feature(f'{FEATURES}/caller_ids()'):
        with _telephony() as t:
            assert _await(ui, mgr.caller_ids()) == []
            assert t.shown == []
        provider = _FakeProvider()
        provider.numbers = [FROM, '+440000000002']
        with _telephony(provider) as t:
            assert _await(ui, mgr.caller_ids()) == provider.numbers
            provider.errors['caller_ids'] = [RuntimeError('offline')]
            assert _await(ui, mgr.caller_ids()) == []
            assert t.shown == [('Could not list the fake caller IDs: '
                                'offline', QMessageBox.Warning)], t.shown


def test_start_call(main, ui):
    mgr = _mgr()
    feature = f'{FEATURES}/start_call()'
    provider = _FakeProvider()

    def start(*args):
        return ui.run_on_main(lambda: mgr.start_call('+447700900123', *args))

    def placed_agent(count):
        ui.wait_until(lambda: len(provider.called('place_call')) == count,
                      message="No call was placed")
        return mgr.pending[_token(provider)]['agent_uuid']

    with ui.feature(feature):
        rules = [{'direction': 'Outgoing', 'contacts': ['unsaved'],
                  'agent': 'rule-agent'}]
        with _telephony(provider, from_number=FROM, call_agent='default'):
            assert isinstance(start('explicit'), asyncio.Future)
            assert placed_agent(1) == 'explicit'
            start()
            assert placed_agent(2) == 'default'
        with _telephony(provider, from_number=FROM, call_agent='default',
                        **{'rules.data': rules}):
            start()
            assert placed_agent(3) == 'rule-agent', (
                "The Outgoing rule's agent didn't hold the call")

    with ui.feature(f'{feature}/not set up'):
        provider.calls.clear()
        cases = [
            (None, URL, FROM, 'Telephony is not set up'),
            (provider, '', FROM, 'The call webhook is not reachable yet'),
            (provider, URL, '', 'Choose a From number'),
        ]
        for case_provider, url, from_number, warning in cases:
            with _telephony(case_provider, url, from_number=from_number,
                            call_agent='default') as t:
                assert start() is None
                assert t.shown[0][0].startswith(warning), t.shown
                assert t.shown[0][1] == QMessageBox.Warning
        with _telephony(provider, from_number=FROM) as t:
            assert start() is None, "A call without an agent was placed"
            assert t.shown[0][0].startswith('Choose a From number')
        time.sleep(0.3)
        assert provider.calls == [], provider.calls

    with ui.feature(f'{feature}/placed'):
        with _telephony(provider, from_number=FROM) as t:
            done = start('agent-zz', 'Hello')
            ui.wait_until(lambda: 'agent-leg' in mgr.calls,
                          message="The call isn't tracked")
            from_number, to, sip, headers = provider.called('place_call')[-1]
            assert (from_number, to, sip) == (FROM, '+447700900123', SIP)
            pending = mgr.pending[headers[TOKEN]]
            assert (pending['agent_uuid'], pending['instructions'],
                    pending['to']) == ('agent-zz', 'Hello', '+447700900123')
            assert mgr.calls['agent-leg'] is pending['call']
            assert mgr.calls['agent-leg']['done'] is done
            assert not done.done()
            assert ('Calling +447700900123...', None) in t.shown

    with ui.feature(f'{feature}/failed'):
        provider.errors['place_call'] = [RuntimeError('no credit')]
        with _telephony(provider, from_number=FROM) as t:
            done = start('agent-zz')
            ui.wait_until(done.done, message="The call's future didn't end")
            assert done.result() is None
            assert mgr.pending == {} and mgr.calls == {}
            assert t.shown == [('Call failed: no credit',
                                QMessageBox.Critical)], t.shown

    with ui.feature(f'{feature}/retry'):
        provider.calls.clear()
        provider.errors['place_call'] = [_connection_error()]
        with _telephony(provider, from_number=FROM) as t:
            began = time.monotonic()
            start('agent-zz')
            ui.wait_until(lambda: 'agent-leg' in mgr.calls, timeout=8,
                          message="The call wasn't retried")
            assert time.monotonic() - began >= 2.9, "It retried at once"
            assert len(provider.called('place_call')) == 2
            assert not any('failed' in m for m, _ in t.shown), t.shown
        provider.errors['place_call'] = [_connection_error()] * 2
        with _telephony(provider, from_number=FROM) as t:
            done = start('agent-zz')
            ui.wait_until(done.done, timeout=8,
                          message="A second failure wasn't given up on")
            assert done.result() is None
            assert t.shown[-1][0].startswith('Call failed'), t.shown


def test_telephony_call(main, ui):
    mgr = _mgr()
    feature = f'{FEATURES}/telephony_call()'
    started = []
    context_id = -424242
    workflow = SimpleNamespace(
        context_id=context_id,
        members={'2': SimpleNamespace(config={'name': 'Ava'})},
        message_history=SimpleNamespace(messages=[
            SimpleNamespace(role='user', member_id='1', content='Hello?'),
            SimpleNamespace(role='system', member_id='1', content='hidden'),
            SimpleNamespace(role='assistant', member_id='2',
                            content='Hi, a table for two please.'),
        ]))
    result = {'workflow': workflow}

    def start_call(number, agent_uuid=None, instructions=None):
        started.append((number, agent_uuid, instructions))
        if result['workflow'] is False:
            return None
        done = asyncio.get_event_loop().create_future()
        done.set_result(result['workflow'])
        return done

    def call(*args):
        return _await(ui, mgr.call(*args))

    delegate = None
    try:
        _contact('ZZ_tel_Bistro', '+447700900444')
        delegate = sql.execute(
            "INSERT INTO contexts (kind, name, metadata) "
            "VALUES ('CHAT', 'ZZ_tel_delegate', ?)",
            (json.dumps({'delegated_from': context_id}),))
        for msg in ('Booked it', 'For 8pm'):
            sql.execute(
                "INSERT INTO contexts_messages (context_id, member_id, "
                "role, msg) VALUES (?, '1', 'assistant', ?)", (delegate, msg))
        with ui.feature(feature), _telephony(), \
                _patched(mgr, start_call=start_call):
            transcript = call('ZZ_tel_Bistro', 'book a table')
            assert started[-1] == (
                '+447700900444', '',
                'You placed this phone call to ZZ_tel_Bistro. '
                'Its purpose: book a table'), started[-1]
            assert transcript == (
                'ZZ_tel_Bistro: Hello?\n'
                'Ava: Hi, a table for two please.\n'
                f'\nZZ_tel_delegate worked in chat #{delegate}:\n'
                'ZZ_tel_delegate: Booked it\n'
                'ZZ_tel_delegate: For 8pm'), transcript

            call('+447700900555', 'ask', 'Live (Guest)')
            assert started[-1][:2] == ('+447700900555', _live_agent()), (
                "A number or a named agent wasn't used")

            errors = {}
            for args in (('ZZ_tel_Nobody', 'x'),
                         ('+447700900555', 'x', 'ZZ_tel_no_agent')):
                try:
                    call(*args)
                except ValueError as e:
                    errors[args[-1]] = str(e)
            assert errors == {'x': 'No phone number for ZZ_tel_Nobody',
                              'ZZ_tel_no_agent':
                                  'No agent named ZZ_tel_no_agent'}, errors
            for failure in (None, False):
                result['workflow'] = failure
                try:
                    call('+447700900555', 'x')
                    raise AssertionError("A failed call returned")
                except ValueError as e:
                    assert str(e) == 'The call failed'

            result['workflow'] = workflow
            with _telephony(call_opener='{purpose} with {to}'):
                call('+447700900555', 'Chat')
            assert started[-1][2] == 'Chat with +447700900555', (
                "The Call opener setting wasn't used")
    finally:
        if delegate:
            sql.execute("DELETE FROM contexts_messages WHERE context_id = ?",
                        (delegate,))
            sql.execute("DELETE FROM contexts WHERE id = ?", (delegate,))
        _delete_entities()


def test_incoming(main, ui):
    mgr = _mgr()
    provider = _FakeProvider()
    answered = []
    try:
        ann = _contact('ZZ_tel_Ann', '+447700900111')
        with ui.feature(f'{FEATURES}/on_openai_incoming()'), \
                _telephony(provider, from_number=FROM), \
                _patched(mgr, answer=_recorder(answered, 'answer', 'WF')):
            done = ui.run_on_main(
                lambda: mgr.start_call('+447700900111', 'agent-zz', 'Hi'))
            ui.wait_until(lambda: provider.called('place_call'),
                          message="No call was placed")
            headers = [{'name': 'x-ap-token', 'value': _token(provider)}]
            _await(ui, mgr.on_openai_incoming('sess_zz_out', headers))
            assert answered == [('answer', 'sess_zz_out', 'agent-zz', 'Hi',
                                 'ZZ_tel_Ann')], answered
            ui.wait_until(done.done, message="The call's future didn't end")
            assert done.result() == 'WF'
            assert mgr.pending == {} and 'done' not in mgr.calls['agent-leg']
            _await(ui, mgr.on_openai_incoming('sess_zz_out', headers))
            assert len(answered) == 1, "A redelivered session was handled"

            asked = []
            with _patched(mgr, _ask_to_answer=lambda *args: asked.append(
                    args)):
                for session_id, sip_headers in (
                        ('sess_zz_in1', [
                            {'name': 'X-AP-Caller', 'value': '+4477001'},
                            {'name': 'From', 'value': 'sip:x@y'}]),
                        ('sess_zz_in2', [{'name': 'From', 'value': 'sip:x@y'}]),
                        ('sess_zz_in3', [{'name': TOKEN, 'value': 'stale'}])):
                    _await(ui, mgr.on_openai_incoming(session_id,
                                                      sip_headers))
            assert asked == [('sess_zz_in1', '+4477001'),
                             ('sess_zz_in2', 'sip:x@y'),
                             ('sess_zz_in3', 'unknown caller')], asked
            assert len(answered) == 1

        feature = f'{FEATURES}/Incoming call box'

        def ring(session_id, caller):
            ui.run_on_main(lambda: mgr._ask_to_answer(session_id, caller))
            box = mgr._incoming_box
            ui.wait_until(box.isVisible, message="No incoming call box")
            return box, ui.run_on_main(
                lambda: {b.text().replace('&', ''): b for b in box.buttons()})

        rules = [{'direction': 'Incoming', 'contacts': [ann],
                  'agent': 'rule-agent'}]
        with _telephony(answer_agent='default-agent',
                        auto_accept_after=1) as t, \
                _patched(mgr, answer=_recorder(answered, 'answer')):
            answered.clear()
            with ui.feature(feature):
                box, buttons = ring('sess_zz_box', '+447700900999')
                assert ui.run_on_main(lambda: (
                    box.windowTitle(), box.text())) == (
                    'Incoming call', 'Incoming call from +447700900999')
                assert sorted(buttons) == ['Answer', 'Reject'], buttons
                time.sleep(1.5)
                assert ui.run_on_main(box.isVisible) and not answered, (
                    "A call no rule covers was answered automatically")
                ui.click_widget(buttons['Reject'])

            with ui.feature(f'{feature}/answer'):
                box, buttons = ring('sess_zz_answer', '+447700900999')
                ui.click_widget(buttons['Answer'])
                ui.wait_until(lambda: answered, message="Answer didn't answer")
                assert answered[-1] == (
                    'answer', 'sess_zz_answer', 'default-agent',
                    'You have just answered an incoming phone call from '
                    '+447700900999: they are on the line now. Greet them.',
                    '+447700900999'), answered[-1]
                assert not ui.run_on_main(box.isVisible)

            with ui.feature(f'{feature}/reject'):
                box, buttons = ring('sess_zz_reject', '+447700900999')
                count = len(answered)
                ui.click_widget(buttons['Reject'])
                ui.wait_until(lambda: t.client.called('reject'),
                              message="Reject didn't reject the session")
                assert t.client.called('reject')[-1][0] == 'sess_zz_reject'
                assert len(answered) == count

        with _telephony(answer_agent='default-agent', auto_accept_after=1,
                        **{'rules.data': rules}), \
                _patched(mgr, answer=_recorder(answered, 'answer')):
            with ui.feature(f'{feature}/auto-accept'):
                answered.clear()
                box, _ = ring('sess_zz_auto', 'sip:+447700900111@carrier')
                assert ui.run_on_main(box.text) == (
                    'Incoming call from ZZ_tel_Ann'), "The contact isn't named"
                ui.wait_until(lambda: answered, timeout=4,
                              message="The call wasn't answered automatically")
                assert answered[0][1:3] == ('sess_zz_auto', 'rule-agent'), (
                    "The Incoming rule's agent didn't answer")
                assert answered[0][4] == 'ZZ_tel_Ann'
                ui.wait_until(lambda: not box.isVisible(),
                              message="The box stayed open")
    finally:
        ui.dismiss_modals()
        _delete_entities()


def test_answer(main, ui):
    mgr = _mgr()
    feature = f'{FEATURES}/answer()'
    started = []
    before = sql.get_scalar("SELECT MAX(id) FROM contexts") or 0
    try:
        plain = None
        with ui.feature(f'{feature}/no agent'), _telephony() as t:
            assert _await(ui, mgr.answer('sess_zz_1', '')) is None
            assert t.shown == [('No live agent set to answer calls in '
                                'Settings > Telephony.', QMessageBox.Warning)]
            assert t.client.called('reject')[0][0] == 'sess_zz_1'

        with ui.feature(f'{feature}/no live agent member'), \
                _telephony() as t:
            sql.execute("INSERT INTO entities (name, kind, config) "
                        "VALUES ('ZZ_tel_plain', 'AGENT', ?)",
                        (json.dumps({'_TYPE': 'agent'}),))
            plain = sql.get_scalar(
                "SELECT uuid FROM entities WHERE name = 'ZZ_tel_plain'")
            assert _await(ui, mgr.answer('sess_zz_2', plain)) is None
            assert t.shown == [('The chosen agent has no Live Agent member.',
                                QMessageBox.Warning)], t.shown
            assert t.client.called('reject')[0][0] == 'sess_zz_2'

        with ui.feature(f'{feature}/accept fails'), _telephony() as t, \
                _patched(system.manager.runs,
                         start=_recorder(started, 'start')):
            t.client.errors['accept'] = [RuntimeError('session gone')]
            assert _await(ui, mgr.answer('sess_zz_3', _live_agent())) is None
            assert t.shown == [('Could not accept the call: session gone',
                                QMessageBox.Critical)], t.shown
            assert started == [], "A call that wasn't accepted was run"

        with ui.feature(feature), _telephony() as t, \
                _patched(system.manager.runs,
                         start=_recorder(started, 'start')):
            workflow = _await(ui, mgr.answer(
                'sess_zz_4', _live_agent(), 'Greet them', '+447700900111'))
            assert workflow is not None, "The call wasn't answered"
            session_id, kwargs = t.client.called('accept')[0]
            assert session_id == 'sess_zz_4'
            assert kwargs['session']['type'] == 'live', kwargs
            agent_id = next(
                i for i, m in workflow.members.items()
                if m.config.get('_TYPE') == 'live_agent')
            client = workflow.live_clients[agent_id]
            assert (client.pending_session_id,
                    client.pending_instructions) == ('sess_zz_4',
                                                     'Greet them')
            assert started == [('start', workflow)], started
            assert sql.get_scalar(
                "SELECT json_extract(metadata, '$.caller') FROM contexts "
                "WHERE id = ?", (workflow.context_id,)) == '+447700900111'
    finally:
        sql.execute("DELETE FROM contexts_messages WHERE context_id IN "
                    "(SELECT id FROM contexts WHERE id > ?)", (before,))
        sql.execute("DELETE FROM contexts WHERE id > ?", (before,))
        _delete_entities()


def test_provider_events(main, ui):
    mgr = _mgr()
    feature = f'{FEATURES}/on_provider_event()'
    provider = _FakeProvider()

    def event(kind, call_id, provider_name='fake', **extra):
        _await(ui, mgr.on_provider_event(provider_name, {}, {
            'event': kind, 'call_id': call_id, **extra}))

    with _telephony(provider) as t:
        with ui.feature(feature):
            _await(ui, mgr.on_provider_event('fake', {}, {}))
            event('answered', 'agent-leg', provider_name='nope')
            mgr.calls['agent-leg'] = {'from': FROM, 'to': '+447700900111'}
            event('started', 'agent-leg')
            assert provider.calls == [], provider.calls

        with ui.feature(f'{feature}/answered'):
            event('answered', 'agent-leg')
            assert provider.called('connect_contact') == [
                ('agent-leg', FROM, '+447700900111')]
            assert mgr.calls['agent-leg']['partner'] == 'contact-leg'
            assert mgr.calls['contact-leg'] == {'partner': 'agent-leg'}
            event('answered', 'agent-leg')
            event('answered', 'contact-leg')
            assert len(provider.called('connect_contact')) == 1, (
                "The contact was rung twice")

            mgr.calls['agent-2'] = {'from': FROM, 'to': '+447700900222'}
            provider.errors['connect_contact'] = [RuntimeError('busy')]
            event('answered', 'agent-2')
            assert provider.called('hangup') == [('agent-2',)]
            assert t.shown == [('Call failed: busy', QMessageBox.Critical)]
            assert 'partner' not in mgr.calls['agent-2']

        with ui.feature(f'{feature}/incoming'):
            event('incoming', 'in-leg', **{'from': '+447700900333'})
            assert provider.called('bridge') == [
                ('in-leg', SIP, {'X-AP-Caller': '+447700900333'})]

        with ui.feature(f'{feature}/ended'):
            provider.calls.clear()
            event('ended', 'contact-leg')
            assert provider.called('hangup') == [('agent-leg',)], (
                "The agent's leg wasn't hung up")
            assert 'agent-leg' not in mgr.calls

            done = ui.run_on_main(
                lambda: asyncio.get_event_loop().create_future())
            mgr.calls['agent-3'] = {'from': FROM, 'to': 'x', 'done': done}
            event('ended', 'agent-3')
            ui.wait_until(done.done, message="The future wasn't resolved")
            assert done.result() is None and 'agent-3' not in mgr.calls

            mgr.calls.update({'a4': {'partner': 'c4'}, 'c4': {'partner': 'a4'}})
            provider.errors['hangup'] = [RuntimeError('already gone')]
            event('ended', 'a4')
            assert mgr.calls.keys() == {'agent-2'}, mgr.calls
            event('ended', 'never-seen')


def test_register_public_url(main, ui):
    mgr = _mgr()
    provider = _FakeProvider()
    feature = f'{FEATURES}/register_public_url()'
    events = ['live.transport.incoming', 'realtime.call.incoming']
    with ui.feature(feature), fh.kept_settings('telephony_state'), \
            _telephony(provider, '') as t:
        mgr.save_state(openai_webhook_id='we_kept')
        _await(ui, mgr.register_public_url(URL))
        assert mgr.public_url == URL
        assert t.client.called('update') == [
            ('we_kept', {'url': f'{URL}/openai', 'event_types': events})]
        assert not t.client.called('create')
        assert provider.called('register_webhook') == [(URL,)]
        assert t.shown == []

        t.client.errors['update'] = [NotFoundError(
            'gone', response=httpx.Response(404, request=httpx.Request(
                'POST', 'https://api.zz.example')), body=None)]
        _await(ui, mgr.register_public_url(URL))
        assert t.client.called('delete') == [('we_stale', {})], (
            "Only stale AgentPilot endpoints should be deleted")
        assert t.client.called('create') == [(
            {'name': 'AgentPilot telephony', 'url': f'{URL}/openai',
             'event_types': events},)]
        assert mgr.state()['openai_webhook_id'] == 'we_new'
        assert mgr.state()['openai_webhook_secret'] == 'whsec_zz'

        t.client.calls.clear()
        mgr.save_state(openai_webhook_id='')
        _await(ui, mgr.register_public_url(URL))
        assert not t.client.called('update')
        assert t.client.called('create'), "A missing endpoint wasn't made"

        t.client.errors['create'] = [RuntimeError('quota')]
        provider.errors['register_webhook'] = [RuntimeError('denied')]
        mgr.save_state(openai_webhook_id='')
        _await(ui, mgr.register_public_url(URL))
        assert t.shown == [
            ('Could not register the OpenAI call webhook: quota',
             QMessageBox.Warning),
            ('Could not register the fake webhook: denied',
             QMessageBox.Warning)], t.shown


def test_apply_allowed_countries(main, ui):
    mgr = _mgr()
    with ui.feature(f'{FEATURES}/apply_allowed_countries()'):
        with _telephony(allowed_countries='gb,us'):
            _await(ui, mgr.apply_allowed_countries())
        keyless = _FakeProvider(api_key='')
        with _telephony(keyless, allowed_countries='gb,us'):
            _await(ui, mgr.apply_allowed_countries())
        assert keyless.calls == [], "A provider without credentials was used"
        provider = _FakeProvider()
        with _telephony(provider, allowed_countries='gb,us') as t:
            _await(ui, mgr.apply_allowed_countries())
            assert provider.called('ensure_allowed_countries') == [
                (['GB', 'US'],)]
            provider.errors['ensure_allowed_countries'] = [
                RuntimeError('refused')]
            _await(ui, mgr.apply_allowed_countries())
            assert t.shown == [('Could not update the fake allowed '
                                'countries: refused', QMessageBox.Warning)]


@contextmanager
def _config_key(key):
    """Restore the app config's ``key`` after."""
    config = system.manager.config
    missing = key not in config
    value = config.get(key)
    try:
        yield
    finally:
        if missing:
            config.pop(key, None)
            config.save()
        else:
            config[key] = value


def test_setup_telnyx(main, ui):
    mgr = _mgr()
    feature = f'{FEATURES}/setup_telnyx()'
    key = 'telephony.telnyx_connection_id'

    def setup(*answers):
        run = _start(ui, mgr.setup_telnyx())
        prompts = [_prompt(ui, answer) for answer in answers]
        run.result(10)
        return prompts

    with ui.feature(feature), _config_key(key):
        keyless = _FakeProvider(api_key='')
        with _telephony(keyless):
            setup()
            assert keyless.calls == [], "Set up without an API key"

        provider = _FakeProvider()
        with _telephony(provider, from_number=FROM) as t:
            number = '+447700900333'
            prompts = setup(number, '654321')
            assert prompts[0][1] == FROM, "The From number wasn't offered"
            assert system.manager.config.get(key) == 'app-zz'
            assert provider.called('submit_number_verification') == [
                (number, '654321')]

            provider.numbers = [number]
            provider.calls.clear()
            setup(number)
            assert not provider.called('request_number_verification'), (
                "A verified number was verified again")

            provider.numbers = []
            provider.calls.clear()
            setup(number, None)
            assert provider.called('request_number_verification')
            assert not provider.called('submit_number_verification'), (
                "A cancelled code was submitted")

            provider.errors['create_application'] = [RuntimeError('401')]
            setup()
            assert t.shown[-1][1] == QMessageBox.Critical, t.shown[-1]


def test_setup_twilio(main, ui):
    mgr = _mgr()
    number = '+447700900333'

    def setup(*answers):
        run = _start(ui, mgr.setup_twilio())
        for answer in answers:
            _prompt(ui, answer)
        run.result(10)

    with ui.feature(f'{FEATURES}/setup_twilio()'):
        keyless = _FakeProvider(api_key='')
        with _telephony(keyless):
            setup()
            assert keyless.calls == [], "Set up without credentials"

        provider = _FakeProvider()
        with _telephony(provider, from_number=FROM,
                        allowed_countries='GB,US') as t:
            setup(number)
            assert provider.called('ensure_allowed_countries') == [
                (['GB', 'US'],)]
            assert provider.called('register_webhook') == [(URL,)]
            assert '123456' in t.shown[-1][0], "The code wasn't shown"

            provider.numbers = [number]
            provider.calls.clear()
            setup(number)
            assert not provider.called('request_number_verification'), (
                "A verified number was verified again")

            provider.errors['ensure_allowed_countries'] = [
                RuntimeError('20003')]
            setup()
            assert t.shown[-1][1] == QMessageBox.Critical, t.shown[-1]

        provider.calls.clear()
        with _telephony(provider, '', from_number=FROM):
            setup(None)
            assert not provider.called('register_webhook'), (
                "The webhook was registered without a tunnel")
