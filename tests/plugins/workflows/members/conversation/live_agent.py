import asyncio
import json

from gui.tests import _load_mirror
from utils import sql

_wf = _load_mirror('plugins.workflows.members.workflow')
F = 'Plugins/workflows/Members/Live Agent'
LIVE_MODEL = {'_model_name': 'ap-test-live', 'kind': 'LIVE',
              'provider': 'openai', 'model_params': {'voice': 'cedar'}}
DELEGATE = {'mappings.data': [{'source': 'DELEGATE OUT', 'target': 'Message'}]}


def _live(**model_params):
    return {'_TYPE': 'live_agent', 'name': 'Vee',
            'live.sys_msg': 'I am {{ char_name }}',
            'live.model': {**LIVE_MODEL, 'model_params': {
                **LIVE_MODEL['model_params'], **model_params}}}


def _with_fake_client(workflow, member_id='1'):
    """Swap a member's live client for a fake with an event queue."""
    client = _wf._FakeLiveClient(is_open=False)

    async def make_queue():
        client.events = asyncio.Queue()
    _wf._on_loop(make_queue())
    workflow.live_clients[member_id] = client
    return client


def _send(client, *events):
    from gui import main as gui_main
    for event in events:
        gui_main.loop.call_soon_threadsafe(client.events.put_nowait, event)


def test_live_agent(main, ui):
    from plugins.workflows.members.conversation.live_agent import (
        DELEGATE_PROMPT)

    with _wf._scratch():
        with ui.feature(F + '/session params'):
            wf = _wf._make(main, _wf._config(_wf._member(1, _live())))
            member = wf.members['1']
            params = _wf._on_loop(member.session_params())
            assert {k: params[k] for k in (
                'model_name', 'voice', 'instructions', 'delegation')} == {
                'model_name': 'ap-test-live', 'voice': 'cedar',
                'instructions': 'I am Vee', 'delegation': {'type': 'client'},
            }, f"The session params are {params}"

        with ui.feature(F + '/responses delegation'):
            backend = {'_model_name': 'ap-backend', 'kind': 'CHAT',
                       'provider': 'litellm', 'model_params': {}}
            wf = _wf._make(main, _wf._config(_wf._member(1, _live(
                delegation='Responses', backend_model=backend))))
            params = _wf._on_loop(wf.members['1'].session_params())
            assert params['delegation'] == {'type': 'responses', 'responses': {
                'model': 'ap-backend', 'instructions': 'I am Vee'}}, (
                f"The delegation is {params['delegation']}")
            wf = _wf._make(main, _wf._config(_wf._member(1, _live(
                delegation='Responses'))))
            try:
                _wf._on_loop(wf.members['1'].session_params())
                raise AssertionError("No backend model didn't fail")
            except ValueError as e:
                assert 'requires a backend model' in str(e), str(e)
            wf = _wf._make(main, _wf._config(
                _wf._member(1, _live(delegation='Responses')),
                _wf._member(2, {'_TYPE': 'agent'}),
                inputs=[_wf._link(1, 2, **DELEGATE)]))
            params = _wf._on_loop(wf.members['1'].session_params())
            assert params['delegation'] == {'type': 'client'}, (
                "Responses delegation was used with wired delegates")

        with ui.feature(F + '/delegates'):
            delegate = wf.members['2']
            assert wf.members['1']._delegates() == [delegate]
            outer = _wf._make(main, _wf._config(
                _wf._member(1, _wf._config(_wf._member(1, _live()))),
                _wf._member(2, {'_TYPE': 'agent'}),
                inputs=[_wf._link(1, 2, **DELEGATE)]))
            inner = outer.members['1'].members['1']
            assert inner._delegates() == [outer.members['2']], (
                "A delegate of the workflow the agent is in wasn't found")

            live = wf.members['1']

            def save(role, content):
                ui.run_on_main(lambda: wf.save_message(role, content, '1'))
            save('user', 'book a table')
            save('assistant', 'sure')
            save('thinking', 'not spoken')
            prompt = ui.run_on_main(lambda: live._delegate_prompt(delegate))
            assert prompt == (DELEGATE_PROMPT + '\n\nuser: book a table\n'
                              'assistant: sure'), f"The prompt is {prompt!r}"
            save('user', 'for two')
            live.config['live.delegate_prompt'] = 'Go'
            prompt = ui.run_on_main(lambda: live._delegate_prompt(delegate))
            assert prompt == 'Go\n\nuser: for two', (
                f"The next prompt isn't only what's new: {prompt!r}")

        with ui.feature(F):
            wf = _wf._make(main, _wf._config(
                _wf._member(1, _live()),
                _wf._member(2, {'_TYPE': 'agent', 'name': 'Helper'}),
                inputs=[_wf._link(1, 2, **DELEGATE)]))
            client = _with_fake_client(wf)
            future = _wf._start(wf, notify=False)
            _send(client, ('user_transcript', 'Hel'), ('user_transcript', 'lo'),
                  ('transcript', 'Hi '), ('transcript', 'there'),
                  ('delegation', 'd1'))
            reply = ('commentary', 'Dummy test response.', 'd1')
            ui.wait_until(lambda: reply in client.calls, timeout=30,
                          message=f"The delegate's reply wasn't spoken: "
                                  f"{client.calls}")
            assert ('thinking', 'assistant: Dummy test response.', 'd1') in (
                client.calls), "The delegate's progress wasn't given"
            assert client.started['voice'] == 'cedar', (
                f"The session started with {client.started}")
            _send(client, ('closed', ''))
            future.result(30)
            assert ('stop',) in client.calls, "The client wasn't stopped"
            chat_id = sql.get_scalar(
                "SELECT id FROM contexts WHERE "
                "json_extract(metadata, '$.delegated_from') = ?",
                (wf.context_id,))
            assert chat_id, "The delegate got no chat of its own"
            delegated = _wf._messages(None, context_id=chat_id)
            assert delegated[0][1] == 'user' and delegated[0][2].endswith(
                'user: Hello\nassistant: Hi there'), (
                f"The delegate was sent {delegated[0]}")
            assert delegated[-1][1:] == ('assistant', 'Dummy test response.')

        with ui.feature(F + '/transcript'):
            messages = _wf._messages(wf)
            assert messages == [('1', 'user', 'Hello'),
                                ('1', 'assistant', 'Hi there'),
                                ('2', 'hidden', '')], (
                f"The transcript is {messages}")

        with ui.feature(F + '/backend delegation'):
            wf = _wf._make(main, _wf._config(_wf._member(1, _live())))
            client = _with_fake_client(wf)
            future = _wf._start(wf, notify=False)
            _send(client, ('user_transcript', 'What time is it?'),
                  ('delegation', 'd2'), ('closed', 'bye'))
            future.result(30)
            assert ('commentary', 'Dummy test response.', 'd2') in (
                client.calls), (
                f"The backend model's reply wasn't spoken: {client.calls}")
            assert json.dumps(client.started['delegation']) == (
                '{"type": "client"}')
