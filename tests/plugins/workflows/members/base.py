import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid

from gui import system
from gui.tests import _load_mirror

_wf = _load_mirror('plugins.workflows.members.workflow')
F = 'Plugins/workflows/Members/Coding agents'
KEY_VAR = 'AP_TEST_ACP_KEY'

# A stand-in agent CLI speaking ACP over stdio, logging what it gets
FAKE_AGENT = r'''
import json, os, sys
log_path = sys.argv[1]

def log(entry):
    with open(log_path, 'a') as f:
        f.write(json.dumps(entry) + '\n')

def send(msg):
    sys.stdout.write(json.dumps({'jsonrpc': '2.0', **msg}) + '\n')
    sys.stdout.flush()

def update(update):
    send({'method': 'session/update',
          'params': {'sessionId': 'S1', 'update': update}})

def chunk(kind, text, type_='text'):
    update({'sessionUpdate': kind, 'content': {'type': type_, 'text': text}})

log({'tag': os.environ.get('AP_AGENT_RUN', ''),
     'key': os.environ.get('AP_TEST_ACP_KEY')})
while True:
    line = sys.stdin.readline()
    if not line:
        break
    msg = json.loads(line)
    method, params = msg.get('method'), msg.get('params') or {}
    log({'method': method, 'params': params})
    reply = {'id': msg.get('id')}
    if method == 'initialize':
        send({**reply, 'result': {
            'agentCapabilities': {'sessionCapabilities': {'resume': {}}},
            'authMethods': [{'id': 'ap-sub'}]}})
    elif method in ('authenticate', 'session/resume'):
        send({**reply, 'result': {}})
    elif method == 'session/new':
        send({**reply, 'result': {'sessionId': 'S1'}})
    elif method == 'session/prompt':
        if params['prompt'][-1]['text'] == 'stop early':
            send({**reply, 'result': {'stopReason': 'max_tokens'}})
            continue
        chunk('agent_thought_chunk', 'Think')
        chunk('agent_message_chunk', 'Hel')
        chunk('agent_message_chunk', 'lo')
        chunk('agent_message_chunk', 'img', 'image')
        update({'sessionUpdate': 'tool_call', 'toolCallId': 't1',
                'title': 'Read', 'kind': 'read', 'status': 'in_progress',
                'rawInput': {'path': 'a.txt'},
                'locations': [{'path': 'a.txt'}]})
        done = {'sessionUpdate': 'tool_call_update', 'toolCallId': 't1',
                'status': 'completed', 'content': [{'type': 'content',
                'content': {'type': 'text', 'text': 'file body'}}]}
        update(done)
        update(done)
        send({'id': 99, 'method': 'session/request_permission', 'params': {
            'sessionId': 'S1',
            'toolCall': {'toolCallId': 't3', 'title': 'Edit',
                         'kind': 'edit'},
            'options': [{'optionId': 'yes', 'kind': 'allow_once'},
                        {'optionId': 'no', 'kind': 'reject_once'}]}})
        log({'permission': json.loads(sys.stdin.readline())})
        update({'sessionUpdate': 'tool_call', 'toolCallId': 't2',
                'title': 'Later', 'status': 'pending'})
        chunk('agent_message_chunk', ' done')
        send({**reply, 'result': {'stopReason': 'end_turn'}})
'''


def _agent_class(command, install_hint='Install it.'):
    from plugins.workflows.members.base import AcpAgent
    return type('ApFakeAgent', (AcpAgent,), {
        'agent_name': 'ApFake', 'command': tuple(command),
        'install_hint': install_hint, 'api_key_env_vars': (KEY_VAR,),
        'subscription_auth_method': 'ap-sub'})


def _chat(main):
    return _wf._make(main, _wf._config(
        _wf._member(1, {'_TYPE': 'user'}), _wf._member(2, _wf._text('A', 'a')),
        inputs=[_wf._link(1, 2)]))


def _agent(main, wf, cls, member_id='2', **config):
    """Put a ``cls`` member in ``wf`` in place of ``member_id``."""
    async def build():
        member = cls(main=main, workflow=wf, member_id=member_id, inputs=['1'],
                     config={'name': 'Ace', **config})
        wf.members[member_id] = member
        return member
    return _wf._on_loop(build())


def _collect(blocks):
    async def collect():
        return [block async for block in blocks]
    return _wf._on_loop(collect(), timeout=60)


def _tool(tool_call_id, name, kind='other', input_=None, paths=()):
    return ('agent_tool', json.dumps({
        'id': tool_call_id, 'name': name, 'kind': kind,
        'input': input_ or {}, 'paths': list(paths)}))


def _log(path):
    with open(path) as f:
        return [json.loads(line) for line in f]


def test_coding_agents(main, ui):
    from plugins.workflows.members.base import AcpAgent
    folder = tempfile.mkdtemp()
    script = os.path.join(folder, 'fake_agent.py')
    log_path = os.path.join(folder, 'log.jsonl')
    with open(script, 'w') as f:
        f.write(FAKE_AGENT)
    fake = _agent_class([sys.executable, script, log_path])
    old_key = os.environ.get(KEY_VAR)
    os.environ[KEY_VAR] = 'ap-secret'

    try:
        with _wf._scratch():
            wf = _chat(main)
            ui.run_on_main(lambda: wf.save_message('user', 'hi', '1'))
            member = _agent(main, wf, fake, **{
                'chat.sys_msg': 'Be {{ char_name }}', 'working_dir': folder})

            with ui.feature(F):
                blocks = _collect(member.receive())
                assert ('assistant', 'Hello') in blocks, (
                    f"The agent's reply wasn't relayed: {blocks}")
                saved = _wf._messages(wf)[1:]
                assert [m[1:] for m in saved] == blocks, (
                    f"The blocks weren't each saved: {saved}")
                log = _log(log_path)
                prompt = next(e['params']['prompt'] for e in log
                              if e.get('method') == 'session/prompt')
                assert prompt == [{'type': 'text', 'text': 'Be Ace'},
                                  {'type': 'text', 'text': 'hi'}], (
                    f"A new session was prompted with {prompt}")
                new = next(e['params'] for e in log
                           if e.get('method') == 'session/new')
                assert new['cwd'] == folder, f"It ran in {new['cwd']!r}"

            with ui.feature(F + '/updates'):
                assert blocks == [
                    ('thinking', 'Think'), ('assistant', 'Hello'),
                    _tool('t1', 'Read', 'read', {'path': 'a.txt'},
                          ['a.txt']),
                    ('agent_tool_result', 'Result: file body'),
                    _tool('t3', 'Edit', 'edit'),
                    ('assistant', ' done'),
                    _tool('t2', 'Later'),
                ], f"The agent's updates were relayed as {blocks}"

            with ui.feature(F + '/approval unavailable'):
                [permission] = [e['permission'] for e in _log(log_path)
                                if 'permission' in e]
                assert permission['result'] == {'outcome': {
                    'outcome': 'selected', 'optionId': 'no'}}, (
                    f"A permission request outside a run got {permission}")

                async def ran(args):
                    return 'ran', False
                handler = member._confirmed_handler(
                    {'name': 'ap_tool', 'handler': ran})
                result = _wf._on_loop(handler({}))
                assert result == (
                    'This tool requires user approval, which is unavailable '
                    'in this run', True), f"The tool gave {result}"
                assert not member._queue.empty(), (
                    "The tool call needing approval got no bubble")

            with ui.feature(F + '/subscription'):
                [env] = [e for e in _log(log_path) if 'tag' in e]
                assert env['key'] is None, "The agent saw the app's API key"
                methods = [e.get('method') for e in _log(log_path)]
                assert 'authenticate' in methods, (
                    "The agent didn't sign in with its subscription")

            with ui.feature(F + '/stopped processes'):
                assert env['tag'].startswith(f'{os.getpid()}:'), (
                    f"The agent's run tag is {env['tag']!r}")
                _stopped_processes()

            with ui.feature(F + '/sessions'):
                ui.run_on_main(
                    lambda: wf.save_message('user', 'stop early', '1'))
                os.remove(log_path)
                member = _agent(main, wf, fake, working_dir=folder,
                                **{'chat.force_subscription': False})
                blocks = _collect(member.receive())
                log = _log(log_path)
                methods = [e.get('method') for e in log]
                assert 'session/resume' in methods and (
                    'session/new' not in methods), (
                    f"The saved session wasn't resumed: {methods}")
                resume = next(e['params'] for e in log
                              if e.get('method') == 'session/resume')
                assert resume['sessionId'] == 'S1'
                prompt = next(e['params']['prompt'] for e in log
                              if e.get('method') == 'session/prompt')
                assert prompt == [{'type': 'text', 'text': 'stop early'}], (
                    f"A resumed session was prompted with {prompt}")
                assert blocks == [('system', 'Stopped: max_tokens')], (
                    f"A turn that stopped early gave {blocks}")
                assert log[0]['key'] == 'ap-secret', (
                    "Without 'use subscription login' the key was hidden")
                assert 'authenticate' not in methods

                ui.run_on_main(lambda: wf.save_message(
                    'assistant', 'other', '5',
                    {'session_id': 'S9', 'shared_session': 'ApFake'}))
                own = _agent(main, wf, fake)
                assert own.restore_session_id() == 'S1', (
                    "A member didn't resume its own session")
                shared = _agent(main, wf, fake,
                                **{'chat.share_session': True})
                assert shared.restore_session_id() == 'S9', (
                    "A member sharing sessions didn't take the agent's "
                    "latest one")

        with ui.feature(F + '/not installed'):
            wf = _chat(main)
            for hint, expected in (
                    ('Install it.', 'ApFake is not installed. Install it.'),
                    ('', 'ApFake is not installed.')):
                missing = _agent_class(['ap-no-such-cli-xyz'], hint)
                member = _agent(main, wf, missing)
                assert _collect(member.stream()) == [('system', expected)]
            assert _agent(main, wf, fake).not_installed_message() is None

        with ui.feature(F + '/tool results'):
            def text(**tool_call):
                return AcpAgent._tool_result_text(tool_call)
            content = [{'type': 'content',
                        'content': {'type': 'text', 'text': ' out '}},
                       {'type': 'diff', 'path': 'x'}]
            assert text(content=content, status='completed') == 'Result: out'
            assert text(content=content, status='failed') == 'Error: out'
            assert text(rawOutput={'a': 1}) == 'Result: {"a": 1}'
            assert text(rawOutput='y' * 900) == 'Result: ' + 'y' * 500
            assert text(status='failed') == 'Error'
            assert text() == 'Result'

        with ui.feature(F + '/approvals'):
            _approvals(main, ui, fake)

        with ui.feature(F + '/agent kinds'):
            from plugins.workflows.members.base import agent_of, scope_of
            assert agent_of('PROJECT:9:Claude') == 'Claude'
            assert scope_of('PROJECT:9:Claude') == 'PROJECT:9'
            assert (agent_of('Claude'), scope_of('Claude')) == ('Claude', '')
            assert (agent_of(None), scope_of(None)) == ('', '')

        with ui.feature(F + '/member types'):
            from plugins.workflows.members.base import (
                acp_agents, acp_members, agent_member_type, is_acp_agent)
            members = acp_members()
            assert all(issubclass(c, AcpAgent) for c in members.values())
            for name, cls in members.items():
                assert agent_member_type(cls.agent_name) == name
                assert acp_agents()[cls.agent_name] is cls
                assert is_acp_agent(name)
            assert agent_member_type('ApNoSuchAgent') is None
            assert not is_acp_agent('agent') and not is_acp_agent('text')
    finally:
        if old_key is None:
            os.environ.pop(KEY_VAR, None)
        else:
            os.environ[KEY_VAR] = old_key
        shutil.rmtree(folder, ignore_errors=True)


def _stopped_processes():
    from plugins.workflows.members.base import RUN_TAG_VAR, kill_tagged
    prefix = f'{os.getpid()}:ap-test-{uuid.uuid4().hex}'
    sleep = [sys.executable, '-c', 'import time; time.sleep(60)']
    tagged = subprocess.Popen(
        sleep, env={**os.environ, RUN_TAG_VAR: f'{prefix}:1'})
    other = subprocess.Popen(
        sleep, env={**os.environ, RUN_TAG_VAR: 'ap-other-run'})
    try:
        kill_tagged(prefix)
        assert tagged.wait(timeout=10) is not None, (
            "The tagged process wasn't killed")
        assert other.poll() is None, "An untagged process was killed"
    finally:
        for proc in (tagged, other):
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=10)


def _approvals(main, ui, cls):
    from gui import main as gui_main
    runs = system.manager.runs

    async def ran(args):
        return f'ran {args}', False

    with _wf._scratch():
        wf = _wf._make(main, _wf._config(
            _wf._member(1, _wf._wait(3)), _wf._member(2, _wf._text('B', 'b')),
            inputs=[_wf._link(1, 2)]))
        future = _wf._start(wf, notify=False)
        cid = wf.context_id
        try:
            member = _agent(main, wf, cls, member_id='3')
            member._tool_calls['tc9'] = {'title': 'ap_tool',
                                         'status': 'in_progress'}
            handler = member._confirmed_handler(
                {'name': 'ap_tool', 'handler': ran})
            for approved, expected in (
                    (False, ('User rejected tool use', True)),
                    (True, ("ran {'a': 1}", False))):
                call = asyncio.run_coroutine_threadsafe(
                    handler({'a': 1}), gui_main.loop)
                ui.wait_until(lambda: runs.is_awaiting_confirm(cid, 'tc9'),
                              message="The tool call isn't awaiting approval")
                assert runs.confirm_label(cid, 'tc9') == 'ap_tool'
                ui.run_on_main(
                    lambda: runs.resolve_confirm(cid, 'tc9', approved))
                assert call.result(10) == expected, (
                    f"Approving {approved} gave {call.result()}")
        finally:
            ui.run_on_main(lambda: runs.stop(cid))
            future.result(30)
