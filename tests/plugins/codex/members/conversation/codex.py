"""Tests of the Codex member. Its JSON-RPC client is replaced by a fake
that answers like ``codex app-server`` and replays canned notifications,
so the real ``codex`` CLI never runs."""
import asyncio
import json
import sys
import tempfile
from types import SimpleNamespace

from gui import system
from gui.tests import _load_mirror

cc = _load_mirror('plugins.claude_code.members.conversation.claude_code')
_Workflow, _patched = cc._Workflow, cc._patched
_instance_attr, _user_answers = cc._instance_attr, cc._user_answers

F = 'Plugins/codex/Codex member'
NO_CHAT = cc.NO_CHAT
TAG = 'zz-codex-test-run'
CWD = tempfile.gettempdir()
THREAD_PARAMS = {'cwd': CWD, 'approvalPolicy': 'on-request',
                 'sandbox': 'workspace-write', 'developerInstructions': 'SYS'}
WORKTREE = {'repo': '/zz/repo', 'path': '/zz/repo/.agentpilot/w'}


def _done(status='completed', **turn):
    return ('notify', 'turn/completed', {'turn': {'status': status, **turn}})


def _item(method, **item):
    return ('notify', method, {'item': item})


def test_turn(main, ui):
    events = [
        _item('item/started', type='agentMessage', id='a1', text=''),
        _item('item/completed', type='reasoning', id='r1',
              summary=['Plan', 'it'], content=[]),
        _item('item/completed', type='reasoning', id='r2', summary=[],
              content=[]),
        _item('item/started', type='commandExecution', id='c1',
              command="/bin/bash -lc 'ls -la'", cwd='/zz',
              status='inProgress'),
        _item('item/completed', type='commandExecution', id='c1',
              command="/bin/bash -lc 'ls -la'", cwd='/zz',
              aggregatedOutput='a.txt', exitCode=0, status='completed'),
        _item('item/completed', type='userMessage', id='u1'),
        ('notify', 'error', {'error': {'message': 'retrying'},
                             'willRetry': True}),
        ('notify', 'error', {'error': {'message': 'zz bad'},
                             'willRetry': False}),
        _item('item/completed', type='agentMessage', id='a1',
              text='All done'),
        _done(),
    ]
    member = _member()

    with ui.feature(F):
        blocks, rpc = _stream(member, events)
        assert [role for role, _ in blocks] == [
            'thinking', 'agent_tool', 'agent_tool_result', 'system',
            'assistant'], f"Turn gave {blocks}"
        assert [method for method, _ in rpc.requests] == [
            'initialize', 'thread/start', 'turn/start'], rpc.requests
        assert rpc.notified == ['initialized']
        assert rpc.requests[2][1] == {
            'threadId': 'zz-thread',
            'input': [{'type': 'text', 'text': 'Hi'}]}
        bubble = json.loads(blocks[1][1])
        assert (bubble['id'], bubble['name'], bubble['kind'],
                bubble['input']) == (
            'c1', 'Shell', 'execute', {'command': 'ls -la', 'cwd': '/zz'}
        ), bubble
        assert blocks[2] == ('agent_tool_result', 'Result: a.txt')

    with ui.feature(f'{F}/messages'):
        assert blocks[0] == ('thinking', 'Plan\n\nit')
        assert blocks[4] == ('assistant', 'All done')

    with ui.feature(f'{F}/errors'):
        assert blocks[3] == ('system', 'Error: zz bad'), (
            "A retried error was shown, or a final one wasn't")
        blocks, _ = _stream(_member(), [
            _done('failed', error={'message': 'zz quota'})])
        assert blocks == [('system', 'Stopped: zz quota')], blocks
        blocks, _ = _stream(_member(), [_done('failed')])
        assert blocks == [('system', 'Stopped: The turn failed')], blocks

    with ui.feature(f'{F}/threads'):
        assert member._session_id == 'zz-thread'
        assert rpc.requests[1][1] == THREAD_PARAMS, rpc.requests[1]
        _, rpc = _stream(member, [_done()])
        assert [m for m, _ in rpc.requests][1] == 'thread/resume'
        assert rpc.requests[1][1] == {
            'threadId': 'zz-thread', 'excludeTurns': True, **THREAD_PARAMS}
        assert 'thread/start' not in [m for m, _ in rpc.requests]
        member._session_id = 'zz-gone'
        _, rpc = _stream(member, [_done()], resumable=False)
        assert [m for m, _ in rpc.requests][1:3] == [
            'thread/resume', 'thread/start'], rpc.requests
        assert rpc.requests[2][1] == THREAD_PARAMS
        assert member._session_id == 'zz-thread'


def test_branches(main, ui):
    mod = _mod()
    turn = SimpleNamespace(id=5, log={'session_id': 'zz-thread',
                                      'uuid': 'zz-turn-1'})
    other = SimpleNamespace(id=6, log={'session_id': 'zz-other',
                                       'uuid': 'zz-turn-9'})

    def first_request(messages, later):
        member = _member(workflow=_Workflow(messages=messages))
        member._session_id = 'zz-thread'
        with _patched(mod, sql=SimpleNamespace(get_scalar=lambda *a: later)):
            _, rpc = _stream(member, [_done()])
        return rpc.requests[1]

    with ui.feature(f'{F}/branches'):
        assert first_request([turn, other], later=1) == ('thread/fork', {
            'threadId': 'zz-thread', 'excludeTurns': True, **THREAD_PARAMS,
            'lastTurnId': 'zz-turn-1'})
        assert first_request([turn], later=None)[0] == 'thread/resume', (
            "Forked a thread the branch didn't leave")
        assert first_request([other], later=1)[0] == 'thread/resume', (
            "Forked after a turn of another thread")


def test_thread_params(main, ui):
    with ui.feature(f'{F}/settings'):
        member = _cls()(config={}, workflow=_Workflow())
        assert member.thread_params('', '/zz') == {
            'cwd': '/zz', 'approvalPolicy': 'on-request',
            'sandbox': 'workspace-write'}
        member = _member(config={
            'chat.approval_policy': 'never', 'chat.sandbox': 'read-only',
            'chat.codex_model': 'gpt-zz', 'chat.effort': 'high',
            'chat.force_subscription': False,
        })
        assert member.thread_params('Be brief', '/zz') == {
            'cwd': '/zz', 'approvalPolicy': 'never', 'sandbox': 'read-only',
            'model': 'gpt-zz', 'developerInstructions': 'Be brief'}
        _, rpc = _stream(member, [_done()])
        assert rpc.command == ['codex', 'app-server'], rpc.command
        assert rpc.requests[2][1]['effort'] == 'high', rpc.requests[2]
        _, rpc = _stream(_member(), [_done()])
        assert rpc.command == [
            'codex', 'app-server', '-c', 'forced_login_method="chatgpt"',
        ], rpc.command
        assert 'effort' not in rpc.requests[2][1], rpc.requests[2]
        assert (rpc.cwd, rpc.env, rpc.jsonrpc_header) == (
            CWD, {'ZZ': '1'}, False)

    with ui.feature(f'{F}/app tools'):
        sessions = system.manager.mcp_server.sessions
        sessions['zz-token'] = []
        try:
            _, rpc = _stream(_member(tools=('http://zz/mcp', 'zz-token')),
                             [_done()])
            assert 'mcp_servers.ui.url="http://zz/mcp"' in rpc.command
            assert 'zz-token' not in sessions, (
                "The tools are still served after the run")
        finally:
            sessions.pop('zz-token', None)

    with ui.feature(f'{F}/not installed'):
        member = _cls()(config={}, workflow=_Workflow())
        with _patched(_cls(), command=('zz-no-such-codex-cli', 'app-server')):
            blocks = asyncio.run(_collect(member.stream()))
        assert blocks == [(
            'system', f'Codex is not installed. {member.install_hint}')], blocks


def test_turn_endings(main, ui):
    with ui.feature(f'{F}/exited early'):
        rpc = _fake_rpc([('exit',)])
        with _patched(_mod(), JsonRpcClient=rpc):
            try:
                asyncio.run(_collect(_member().stream()))
            except ConnectionError as exc:
                assert 'exited before finishing' in str(exc), exc
            else:
                raise AssertionError("A turn Codex exited from succeeded")

    with ui.feature(f'{F}/stop button'):
        workflow = _Workflow()
        member = _member(workflow=workflow)
        blocks, rpc = _stream(member, [
            _item('item/completed', type='agentMessage', id='a1',
                  text='Partial'),
            ('call', lambda: setattr(workflow, 'stop_requested', True)),
        ])
        assert blocks == [('assistant', 'Partial')], blocks
        assert ('turn/interrupt', {'threadId': 'zz-thread',
                                   'turnId': 'zz-turn'}) in rpc.requests, (
            "Stopping didn't interrupt the turn")
        assert rpc.disconnected, "Stopping didn't disconnect Codex"

    with ui.feature(f'{F}/queue_message()'):
        member = _member()
        assert asyncio.run(member.queue_message('Too early')) is False
        queued = []

        async def queue():
            queued.append(await member.queue_message('And this'))

        blocks, rpc = _stream(member, [
            _item('item/completed', type='agentMessage', id='a1',
                  text='First'),
            ('call', queue),
            _item('item/completed', type='agentMessage', id='a2',
                  text='Second'),
            _done(),
        ])
        assert queued == [True], queued
        assert blocks == [('assistant', 'First'), ('user', 'And this'),
                          ('assistant', 'Second')], blocks
        assert ('turn/steer', {
            'threadId': 'zz-thread',
            'input': [{'type': 'text', 'text': 'And this'}],
            'expectedTurnId': 'zz-turn'}) in rpc.requests, rpc.requests
        assert asyncio.run(member.queue_message('Too late')) is False


def test_approvals(main, ui):
    command = 'item/commandExecution/requestApproval'
    file_change = 'item/fileChange/requestApproval'

    with ui.feature(f'{F}/approvals'):
        with _user_answers(True) as asked:
            blocks, rpc = _stream(_member(), [
                ('ask', command, {'itemId': 'c9', 'command': 'rm zz',
                                  'cwd': '/zz', 'reason': 'Delete a file'}),
                _done(),
            ])
        assert asked == [(NO_CHAT, 'c9', 'Delete a file')], asked
        assert rpc.answers == [{'decision': 'accept'}], rpc.answers
        bubble = json.loads(blocks[0][1])
        assert (blocks[0][0], bubble['name'], bubble['input']) == (
            'agent_tool', 'Shell', {'command': 'rm zz', 'cwd': '/zz'}), blocks

    with ui.feature(f'{F}/approvals/approve'):
        with _user_answers(True):
            answer, shown = _ask(_member(), command, {
                'itemId': 'c1', 'command': 'ls', 'cwd': '/zz'})
        assert answer == {'decision': 'accept'}
        assert json.loads(shown[0][1])['input'] == {
            'command': 'ls', 'cwd': '/zz'}

    with ui.feature(f'{F}/approvals/reject'):
        with _user_answers(False) as asked:
            answer, shown = _ask(_member(), file_change, {'itemId': 'f1'})
        assert answer == {'decision': 'decline'}
        assert asked == [(NO_CHAT, 'f1', 'Edit')], (
            "The prompt isn't the tool's title without a reason")
        assert json.loads(shown[0][1])['name'] == 'Edit'

    with ui.feature(f'{F}/approvals/no approval available'):
        answer, _ = _ask(_member(), command, {
            'itemId': 'c2', 'command': 'ls', 'cwd': '/zz'})
        assert answer == {'decision': 'decline'}

    with ui.feature(f'{F}/approvals/stopped while asking'):
        workflow = _Workflow()

        def stop_then_approve(context_id, tool_call_id, label=''):
            workflow.stop_requested = True
            future = asyncio.get_running_loop().create_future()
            future.set_result(True)
            return future

        with _instance_attr(system.manager.runs, 'request_confirm',
                            stop_then_approve):
            answer, _ = _ask(_member(workflow=workflow), command,
                             {'itemId': 'c3', 'command': 'ls', 'cwd': '/zz'})
        assert answer == {'decision': 'cancel'}

    with ui.feature(f'{F}/approvals/other requests'):
        with _user_answers(True) as asked:
            answer, shown = _ask(_member(), 'item/zz/unknownRequest',
                                 {'itemId': 'q1'})
        assert (answer, shown, asked) == (None, [], [])


def test_questions(main, ui):
    with ui.feature(f'{F}/questions'):
        member = _member()
        asked = []

        async def ask_question(input_dict):
            asked.append(input_dict)
            return {'Colour?': 'Red'}

        member.ask_question = ask_question
        answer, _ = _ask(member, 'item/tool/requestUserInput', {
            'itemId': 'q1', 'questions': [
                {'id': 'q-a', 'question': 'Colour?', 'header': 'Pick',
                 'options': [{'label': 'Red'}]},
                {'id': 'q-b', 'question': 'Size?', 'header': 'Size'},
            ]})
        assert asked == [{'questions': [
            {'question': 'Colour?', 'header': 'Pick',
             'options': [{'label': 'Red'}]},
            {'question': 'Size?', 'header': 'Size', 'options': []},
        ]}], asked
        assert answer == {'answers': {'q-a': {'answers': ['Red']}}}, (
            f"An unanswered question was sent, or an answer wasn't: {answer}")


def test_worktree_guard(main, ui):
    command = 'item/commandExecution/requestApproval'
    tree = WORKTREE['path']

    with ui.feature(f'{F}/worktree guard'):
        with _patched(_mod().worktrees, get=lambda context_id: WORKTREE):
            with _user_answers(True) as asked:
                answer, _ = _ask(_member(), command, {
                    'itemId': 'c1', 'command': 'cd /zz/repo && ls',
                    'cwd': tree})
                assert answer == {'decision': 'decline'}, answer
                answer, _ = _ask(_member(), command, {
                    'itemId': 'c2', 'command': 'ls', 'cwd': tree})
                assert answer == {'decision': 'accept'}, answer
                answer, _ = _ask(_member(), 'item/fileChange/requestApproval',
                                 {'itemId': 'f1', 'grantRoot': '/zz/repo'})
                assert answer == {'decision': 'decline'}, answer
            assert [tool for _, tool, _ in asked] == ['c2'], (
                f"Asked about touching the main checkout: {asked}")
            danger = _member(config={'chat.sandbox': 'danger-full-access'})
            assert danger.thread_params('', tree)['sandbox'] == (
                'workspace-write')
        assert danger.thread_params('', tree)['sandbox'] == (
            'danger-full-access'), "Lowered the sandbox without a worktree"


def test_tool_calls(main, ui):
    mod = _mod()

    with ui.feature(f'{F}/tool calls'):
        command = mod.as_tool_call({
            'type': 'commandExecution', 'command': 'make', 'cwd': '/zz',
            'status': 'failed', 'aggregatedOutput': 'oops', 'exitCode': 2})
        assert command == {
            'title': 'Shell', 'kind': 'execute',
            'rawInput': {'command': 'make', 'cwd': '/zz'},
            'rawOutput': 'oops\n(exit code 2)', 'status': 'failed'}, command
        wrapped = mod.as_tool_call({
            'type': 'commandExecution', 'cwd': '/zz',
            'command': "/bin/bash -lc 'echo it'\\''s'"})
        assert wrapped['rawInput']['command'] == "echo it's", wrapped
        statuses = [mod.as_tool_call({
            'type': 'webSearch', 'query': 'zz', 'status': s})['status']
            for s in ('declined', 'completed', 'inProgress', None)]
        assert statuses == ['failed', 'completed', 'in_progress',
                            'in_progress'], statuses
        change = mod.as_tool_call({
            'type': 'fileChange', 'status': 'completed', 'changes': [
                {'path': '/a.py', 'diff': '@@ -1 +1 @@\n-x\n+y'},
                {'path': '/b.py', 'diff': 'whole'}]})
        assert change['locations'] == [{'path': '/a.py'}, {'path': '/b.py'}]
        assert change['diff'] == {
            'path': '/a.py', 'oldText': 'x', 'newText': 'y'}, change
        assert 'diff' not in mod.as_tool_call({
            'type': 'fileChange', 'changes': []})
        mcp = mod.as_tool_call({
            'type': 'mcpToolCall', 'server': 'ui', 'tool': 'view_ui',
            'arguments': {'a': 1}, 'error': {'message': 'nope'},
            'status': 'failed'})
        assert (mcp['title'], mcp['rawInput'], mcp['rawOutput']) == (
            'ui/view_ui', {'a': 1}, 'nope'), mcp
        mcp = mod.as_tool_call({
            'type': 'mcpToolCall', 'server': 'ui', 'tool': 'view_ui',
            'arguments': None, 'error': None, 'result': {'content': [
                {'type': 'text', 'text': 'a'}, {'type': 'text', 'text': 'b'}]}})
        assert (mcp['rawInput'], mcp['rawOutput']) == ({}, 'a\nb'), mcp
        search = mod.as_tool_call({'type': 'webSearch', 'query': 'zz'})
        assert (search['title'], search['kind'], search['rawInput']) == (
            'WebSearch', 'fetch', {'query': 'zz'})
        assert mod.as_tool_call({'type': 'agentMessage'}) is None

    with ui.feature(f'{F}/diffs'):
        diff = '--- a/f\n+++ b/f\n@@ -1,3 +1,3 @@\n keep\n-old\n+new\n'
        assert mod.diff_texts(diff) == ('keep\nold', 'keep\nnew')
        assert mod.diff_texts('brand new\n') == ('', 'brand new\n')
        assert mod.diff_texts('') == ('', '')


def _cls():
    return system.manager.modules.get_module_class('Members', 'codex')


def _mod():
    return sys.modules[_cls().__module__]


def _member(config=None, workflow=None, tools=(None, None)):
    """A Codex member that is installed, with a fixed prompt, system
    message, working dir and environment, serving ``tools``."""
    member = _cls()(config=config or {}, workflow=workflow or _Workflow(),
                    member_id='2')

    async def start_turn():
        member._reset_turn()
        return 'Hi', 'SYS', CWD, TAG, {'ZZ': '1'}

    async def register_app_tools():
        return tools

    member._start_turn = start_turn
    member._register_app_tools = register_app_tools
    member.not_installed_message = lambda: None
    return member


def _fake_rpc(events, resumable=True):
    """A JSON-RPC client class answering like ``codex app-server``. Once a
    turn starts it plays ``events``: ``('notify', method, params)``,
    ``('ask', method, params)`` to await the member's answer, ``('exit',)``
    for Codex exiting, and ``('call', fn)``, awaiting what ``fn`` returns
    if it's a coroutine. Interrupting the turn completes it."""
    class FakeRpc:
        made = []

        def __init__(self, command, cwd, env, on_notification, on_request,
                     on_stderr=None, jsonrpc_header=True):
            self.command, self.cwd, self.env = command, cwd, env
            self.on_notification = on_notification
            self.on_request = on_request
            self.jsonrpc_header = jsonrpc_header
            self.requests, self.notified, self.answers = [], [], []
            self.disconnected = False
            FakeRpc.made.append(self)

        async def __aenter__(self):
            self.exited = asyncio.get_running_loop().create_future()
            return self

        async def __aexit__(self, *exc):
            return False

        async def notify(self, method, params):
            self.notified.append(method)

        async def disconnect(self):
            self.disconnected = True

        async def request(self, method, params):
            self.requests.append((method, params))
            if method in ('thread/resume', 'thread/fork'):
                if not resumable:
                    raise _mod().JsonRpcError({'message': 'no such thread'})
                return {'thread': {'id': params['threadId']}}
            if method == 'thread/start':
                return {'thread': {'id': 'zz-thread'}}
            if method == 'turn/start':
                asyncio.ensure_future(self.play())
                return {'turn': {'id': 'zz-turn'}}
            if method == 'turn/interrupt':
                self.on_notification(*_done('interrupted')[1:])
            return {}

        async def play(self):
            for kind, *args in events:
                await asyncio.sleep(0.02)
                if kind == 'notify':
                    self.on_notification(*args)
                elif kind == 'ask':
                    self.answers.append(await self.on_request(*args))
                elif kind == 'exit':
                    self.exited.set_result(None)
                elif asyncio.iscoroutine(result := args[0]()):
                    await result

    return FakeRpc


async def _collect(stream):
    return [block async for block in stream]


def _stream(member, events, resumable=True):
    """Run a turn of ``member`` against ``events``. Returns the blocks it
    yielded and the fake client."""
    rpc = _fake_rpc(events, resumable)
    with _patched(_mod(), JsonRpcClient=rpc):
        blocks = asyncio.run(_collect(member.stream()))
    return blocks, rpc.made[-1]


def _ask(member, method, params):
    """The member's answer to a request from Codex, and the blocks it
    queued for the chat meanwhile."""
    async def run():
        member._reset_turn()
        answer = await member._on_codex_request(method, params)
        queued = member._queue
        return answer, [queued.get_nowait() for _ in range(queued.qsize())]
    return asyncio.run(run())
