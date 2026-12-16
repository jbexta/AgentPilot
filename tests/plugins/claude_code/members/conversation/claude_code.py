"""Tests of the Claude Code member. Its SDK client is replaced by a fake
that replays canned CLI messages, so the real ``claude`` CLI never runs."""
import asyncio
import json
import shutil
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import plugins.workflows.utils.workflows as workflows_utils
from gui import system
from utils import sql

F = 'Plugins/claude_code/Claude Code member'
NO_CHAT = -424242  # no chat has this id, so no run tracks it
DEFAULT_TOOLS = ['Bash', 'Read', 'Write', 'Edit', 'Glob', 'Grep']


def test_turn(main, ui):
    mod = _mod()
    write_call = mod.agent_tool_json(
        'tu-1', 'Write', {'file_path': '/tmp/zz.txt', 'content': 'new'})
    saved_write = SimpleNamespace(id=7, role='agent_tool', content=write_call,
                                  log=None)
    workflow = _Workflow(messages=[saved_write])
    member = _member(workflow=workflow)
    script = [
        mod.AssistantMessage(content=[
            mod.ThinkingBlock(thinking='Planning', signature=''),
            mod.ThinkingBlock(thinking='  ', signature=''),
            mod.TextBlock(text='Hello'),
            mod.ToolUseBlock(id='tu-1', name='Write', input={
                'file_path': '/tmp/zz.txt', 'content': 'new'}),
        ], model='zz', session_id='zz-session'),
        _assistant('Subagent text', session='zz-sub', parent='tu-0'),
        mod.UserMessage(
            content=[mod.ToolResultBlock(tool_use_id='tu-1', content='Written',
                                         is_error=False)],
            tool_use_result={'type': 'update', 'originalFile': 'old'}),
        mod.AssistantMessage(content=[
            mod.ServerToolUseBlock(id='st-1', name='web_search',
                                   input={'query': 'zz'}),
            mod.ServerToolResultBlock(tool_use_id='st-1',
                                      content={'type': 'web_search_result'}),
        ], model='zz', session_id='zz-session'),
        _result(),
        _assistant('After the end'),
    ]

    with ui.feature(F):
        blocks, client = _stream(member, script)
        assert client.queries == ['Hi'], f"Sent {client.queries}"
        assert [role for role, _ in blocks] == [
            'thinking', 'assistant', 'agent_tool', 'agent_tool_result',
            'agent_tool', 'agent_tool_result'], f"Turn gave {blocks}"

    with ui.feature(f'{F}/streaming/text and thinking'):
        texts = [b for b in blocks if b[0] in ('assistant', 'thinking')]
        assert texts == [('thinking', 'Planning'), ('assistant', 'Hello')], (
            f"Text and thinking were {texts}")

    with ui.feature(f'{F}/streaming/tool calls'):
        assert blocks[2] == ('agent_tool', write_call)
        assert blocks[3] == ('agent_tool_result', 'Result: Written')
        server_tool = json.loads(blocks[4][1])
        assert (server_tool['name'], server_tool['kind']) == (
            'web_search', 'other')
        assert blocks[5][1] == "Result: {'type': 'web_search_result'}"

    with ui.feature(f'{F}/streaming/write diffs'):
        assert [msg_id for msg_id, _ in workflow.updated] == [7], (
            "The saved Write wasn't updated")
        diff = json.loads(workflow.updated[0][1])['diff']
        assert (diff['old_text'], diff['new_text']) == ('old', 'new')

    with ui.feature(f'{F}/streaming/session resume'):
        assert member._session_id == 'zz-session', (
            f"Kept session {member._session_id!r}")
        assert client.options.resume is None
        mine = {'session_id': 'zz-session',
                'member_id': member.full_member_id()}
        workflow.message_history.messages.append(SimpleNamespace(
            id=8, role='assistant', content='Hello',
            log={**mine, 'uuid': 'zz-a1', 'prompt_uuid': 'zz-p1'}))
        _, client = _stream(member, [_result()])
        assert client.options.resume == 'zz-session', "Didn't resume"
        assert not client.options.fork_session, (
            "Forked a session resumed at its end")
        reset = mod.ConversationResetMessage(
            new_conversation_id='zz-new', uuid='zz-u', session_id='zz-session')
        _stream(member, [reset, _result()])
        assert member._session_id is None, "A reset kept the session"
        _stream(member, [reset, _assistant('Hi', session='zz-next'),
                         _result()])
        assert member._session_id == 'zz-next'

    with ui.feature(f'{F}/streaming/branches'):
        # The session went on past the branch, with the turn of prompt zz-p2
        def later(msg):
            return {'prompt_uuid': 'zz-p2'}

        member.next_in_session = later
        _, client = _stream(member, [_assistant('Hi', session='zz-fork'),
                                     _result()])
        options = client.options
        assert (options.resume, options.resume_session_at,
                options.fork_session) == ('zz-session', 'zz-a1', True), (
            "A branch didn't fork the session where it left it")
        assert not options.enable_file_checkpointing
        assert member._session_id == 'zz-fork', "Kept the forked session"

    with ui.feature(f'{F}/streaming/branches/file rewind'):
        rewinder = _member({'chat.file_rewind': True}, workflow=workflow)
        rewinder.next_in_session = later
        _, client = _stream(rewinder, [_result()])
        rewind = type(client).made[0]
        assert (rewind.options.resume, rewind.options.enable_file_checkpointing,
                rewind.queries, rewind.rewound) == (
            'zz-session', True, [''], ['zz-p2']), (
            "The files weren't rewound in the branched session")
        assert client.options.enable_file_checkpointing
        assert client.rewound == []


def test_turn_endings(main, ui):
    mod = _mod()

    with ui.feature(f'{F}/streaming/stopped turn'):
        blocks, _ = _stream(_member(), [_result(
            is_error=True, subtype='error_during_execution',
            terminal_reason=None, errors=['zz boom'])])
        assert blocks == [
            ('system', 'Stopped: error_during_execution\nzz boom')], blocks
        blocks, _ = _stream(_member(), [_result(terminal_reason='max_turns')])
        assert blocks == [('system', 'Stopped: max_turns')], blocks
        blocks, _ = _stream(_member(), [_result()])
        assert blocks == [], f"A completed turn added {blocks}"

    with ui.feature(f'{F}/streaming/waits until idle'):
        def state(value):
            return mod.SystemMessage(subtype='session_state_changed',
                                     data={'state': value})
        blocks, _ = _stream(_member(), [
            state('running'), _assistant('A'), _result(), _assistant('B'),
            state('idle'), _assistant('C'),
        ])
        assert blocks == [('assistant', 'A'), ('assistant', 'B')], blocks

    with ui.feature(f'{F}/streaming/stop button'):
        workflow = _Workflow()
        workflow.stop_requested = True
        blocks, client = _stream(_member(workflow=workflow),
                                 [_assistant('Ignored'), _result()])
        assert blocks == [], f"A stopped turn gave {blocks}"
        assert client.disconnected, "Stopping didn't disconnect the CLI"

    with ui.feature(f'{F}/queue_message()'):
        member = _member()
        assert asyncio.run(member.queue_message('Too early')) is False

        async def queue():
            assert await member.queue_message('And this') is True

        blocks, client = _stream(member, [
            _assistant('First'), queue, mod.UserMessage(content='Hi'),
            _result(), mod.UserMessage(content='And this'),
            _assistant('Second'), _result(), _assistant('Never'),
        ])
        assert blocks == [('assistant', 'First'), ('user', 'And this'),
                          ('assistant', 'Second')], blocks
        assert client.queries == ['Hi', 'And this'], client.queries
        assert member._client is None, "The client outlived the turn"

    with ui.feature(f'{F}/queue_message()/stopped before taken up'):
        workflow = _Workflow()
        member = _member(workflow=workflow)
        held = []

        async def queue_and_stop():
            await member.queue_message('Never taken')
            assert member.pending == ['Never taken'], member.pending
            workflow.stop_requested = True

        with _patched(system.manager.runs, hold_message=lambda cid, text: held.append(text) or True):
            _stream(member, [_assistant('First'), queue_and_stop, _assistant('Ignored')])
        assert held == ['Never taken'], f"Held {held}"
        assert member.pending == [], "The message stayed pending after the turn"


def test_session_options(main, ui):
    mod = _mod()

    with ui.feature(f'{F}/session options'):
        _, client = _stream(
            _member({'chat.force_subscription': False}), [_result()])
        options = client.options
        assert options.system_prompt == {
            'type': 'preset', 'preset': 'claude_code', 'append': 'SYS'}
        assert (options.model, options.max_turns, options.permission_mode,
                str(options.cwd)) == (
            None, None, 'default', tempfile.gettempdir()), options
        assert options.tools == DEFAULT_TOOLS, options.tools
        assert options.extra_args == {'replay-user-messages': None}
        assert mod.RUN_TAG_VAR in options.env
        assert options.env['CLAUDE_CODE_EMIT_SESSION_STATE_EVENTS'] == '1'
        assert 'ANTHROPIC_API_KEY' not in options.env

        member = _member({
            'chat.claude_model': 'claude-zz', 'chat.sys_msg_mode': 'REPLACE',
            'chat.max_turns': 3, 'chat.effort': 'low',
            'chat.max_budget': 2.5, 'chat.verbatim_prompts': True,
            'chat.strict_mcp': True, 'chat.permission_mode': 'plan',
            'builtin_tools.bash': False, 'builtin_tools.write': False,
            'builtin_tools.edit': False, 'builtin_tools.glob': False,
            'builtin_tools.grep': False, 'builtin_tools.agent': True,
        })
        member.workflow.message_history.messages.append(SimpleNamespace(
            id=1, role='assistant', content='Hi', log={
                'session_id': 'zz-earlier',
                'member_id': member.full_member_id()}))
        _, client = _stream(member, [_result()])
        options = client.options
        assert options.system_prompt == 'SYS', "REPLACE kept the preset"
        assert (options.model, options.max_turns, options.effort,
                options.max_budget_usd, options.verbatim_prompts,
                options.strict_mcp_config, options.permission_mode,
                options.resume) == (
            'claude-zz', 3, 'low', 2.5, True, True, 'plan', 'zz-earlier')
        assert options.tools == ['Read', 'Agent'], options.tools

    tmp = Path(tempfile.mkdtemp(prefix='ap_cc_member_'))
    try:
        with ui.feature(f'{F}/subscription login'):
            path = tmp / 'agentpilot_cc_settings.json'
            _, client = _stream(
                _member({'chat.force_subscription': True}), [_result()],
                CC_SETTINGS_PATH=path)
            options = client.options
            assert options.extra_args.get('settings') == str(path)
            hidden = ('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN',
                      'ANTHROPIC_BASE_URL')
            assert [options.env.get(k) for k in hidden] == ['', '', ''], (
                "The CLI can see the API key")

        with ui.feature(f'{F}/subscription login/settings file'):
            path = tmp / '.claude' / 'agentpilot_cc_settings.json'
            desired = {'forceLoginMethod': 'claudeai'}
            with _patched(mod, CC_SETTINGS_PATH=path):
                assert mod.force_subscription_settings() == str(path)
                assert json.loads(path.read_text()) == desired
                written = path.stat().st_mtime_ns
                time.sleep(0.05)
                mod.force_subscription_settings()
                assert path.stat().st_mtime_ns == written, (
                    "An unchanged file was rewritten")
                path.write_text('{"forceLoginMethod": "console"}')
                mod.force_subscription_settings()
                assert json.loads(path.read_text()) == desired, (
                    "A changed file wasn't rewritten")
            blocker = tmp / 'a_file'
            blocker.write_text('')
            with _patched(mod, CC_SETTINGS_PATH=blocker / 'settings.json'):
                assert mod.force_subscription_settings() is None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    with ui.feature(f'{F}/built-in tools'):
        keys = ('bash', 'read', 'write', 'edit', 'glob', 'grep', 'webfetch',
                'websearch', 'agent')
        assert _member()._build_allowed_tools() == DEFAULT_TOOLS
        picked = {f'builtin_tools.{k}': k in ('websearch', 'agent')
                  for k in keys}
        assert _member(picked)._build_allowed_tools() == [
            'WebSearch', 'Agent']
        none = {f'builtin_tools.{k}': False for k in keys}
        assert _member(none)._build_allowed_tools() == ['Bash']


def test_tool_approval(main, ui):
    titled = SimpleNamespace(title='Claude wants to run ls',
                             decision_reason=None, blocked_path='/etc',
                             tool_use_id='tu-1')
    plain = SimpleNamespace(title=None, decision_reason=None,
                            blocked_path=None, tool_use_id='tu-2')

    def decide(member, tool_name, context):
        return asyncio.run(member._can_use_tool(tool_name, {}, context))

    with ui.feature(f'{F}/tool approval'):
        member = _member()
        with _user_answers(True) as asked:
            decide(member, 'Bash', titled)
            decide(member, 'Bash', plain)
        assert asked == [
            (NO_CHAT, 'tu-1', 'Claude wants to run ls\n/etc'),
            (NO_CHAT, 'tu-2', 'Bash'),
        ], f"Asked {asked}"

    with ui.feature(f'{F}/tool approval/approve'):
        with _user_answers(True):
            result = decide(_member(), 'Bash', plain)
        assert type(result).__name__ == 'PermissionResultAllow', result

    with ui.feature(f'{F}/tool approval/reject'):
        with _user_answers(False):
            result = decide(_member(), 'Bash', plain)
        assert type(result).__name__ == 'PermissionResultDeny', result
        assert result.message == 'User rejected tool use'

    with ui.feature(f'{F}/tool approval/no approval available'):
        result = decide(_member(), 'Bash', plain)
        assert type(result).__name__ == 'PermissionResultDeny', result
        assert 'unavailable' in result.message

    with ui.feature(f'{F}/tool approval/accept edits mode'):
        member = _member({'chat.permission_mode': 'acceptEdits'})
        with _user_answers(False) as asked:
            results = [decide(member, name, plain) for name in
                       ('Write', 'Edit', 'NotebookEdit', 'Bash')]
        assert [type(r).__name__ for r in results] == [
            'PermissionResultAllow'] * 3 + ['PermissionResultDeny']
        assert len(asked) == 1, "acceptEdits asked about edits"

    with ui.feature(f'{F}/tool approval/ask user question'):
        member = _member()
        questions = [{'question': 'Which?',
                      'options': [{'label': 'A'}, {'label': 'B'}]}]

        async def answer():
            task = asyncio.ensure_future(member._can_use_tool(
                'AskUserQuestion', {'questions': questions}, plain))
            for _ in range(200):
                if member._question_future is not None:
                    break
                await asyncio.sleep(0.01)
            member._question_future.set_result({'Which?': 'B'})
            return await task

        with _user_answers(False) as asked:
            result = asyncio.run(answer())
        assert result.updated_input == {
            'questions': questions, 'answers': {'Which?': 'B'}}, result
        assert not asked, "A question asked for tool approval"


def test_app_tools(main, ui):
    mod = _mod()
    calls = []

    async def view(args):
        calls.append(args)
        return 'out', False

    async def delete(args):
        return 'bad', True

    tools = [
        {'name': 'zz_view', 'description': 'View', 'schema': {'x': str},
         'confirm': False, 'handler': view},
        {'name': 'zz_delete', 'description': 'Delete', 'schema': {},
         'confirm': True, 'handler': delete},
    ]

    with ui.feature(f'{F}/app tools'):
        member = _member()
        assert member._ui_mcp_server() is None, "A server without tools"
        member.app_tools = lambda: tools
        made = []
        create = mod.create_sdk_mcp_server

        def capture(name, tools=None, **kwargs):
            made.append(tools)
            return create(name, tools=tools, **kwargs)

        with _patched(mod, create_sdk_mcp_server=capture):
            server, allowed, confirm = member._ui_mcp_server()
        assert server['name'] == 'ui'
        assert allowed == ['mcp__ui__zz_view', 'mcp__ui__zz_delete']
        assert confirm == {'mcp__ui__zz_delete'}
        outputs = [asyncio.run(t.handler({'x': '1'})) for t in made[0]]
        assert outputs == [
            {'content': [{'type': 'text', 'text': 'out'}], 'is_error': False},
            {'content': [{'type': 'text', 'text': 'bad'}], 'is_error': True},
        ], outputs
        assert calls == [{'x': '1'}]

        _, client = _stream(member, [_result()])
        options = client.options
        assert list(options.mcp_servers) == ['ui']
        assert options.allowed_tools == allowed
        hook = options.hooks['PreToolUse'][0]
        assert (hook.matcher, hook.hooks, hook.timeout) == (
            'mcp__ui__zz_delete', [member._confirm_hook],
            mod.CONFIRM_HOOK_TIMEOUT), hook

    with ui.feature(f'{F}/app tools/confirmation'):
        event = {'tool_name': 'mcp__ui__zz_delete', 'tool_input': {}}

        def decision(approved):
            if approved is None:
                out = asyncio.run(member._confirm_hook(event, 'tu-9', None))
            else:
                with _user_answers(approved) as asked:
                    out = asyncio.run(
                        member._confirm_hook(event, 'tu-9', None))
                assert asked == [(NO_CHAT, 'tu-9', 'zz_delete')], asked
            return out['hookSpecificOutput']['permissionDecision']

        assert [decision(True), decision(False), decision(None)] == [
            'allow', 'deny', 'deny']


def test_hooks(main, ui):
    with ui.feature(f'{F}/hooks'):
        key = next((k for k in system.manager.blocks if '_' in k), None)
        assert key, "No block to run as a hook"
        rows = [
            {'event': 'PreToolUse', 'matcher': 'Bash',
             'entity': f"{key.replace('_', '-')}:blocks:zz-uuid"},
            {'event': 'Stop', 'matcher': 'All',
             'entity': 'zz no such entity:tools:zz-uuid'},
            {'event': 'PostToolUse', 'matcher': 'All', 'entity': ''},
            {'event': 'PostToolUse', 'matcher': 'All',
             'entity': 'Select entity...'},
        ]
        assert _member()._build_hooks() is None
        member = _member({'hooks.data': rows})
        hooks = member._build_hooks()
        assert sorted(hooks) == ['PreToolUse', 'Stop'], hooks
        assert [hooks['PreToolUse'][0].matcher, hooks['Stop'][0].matcher] == [
            'Bash', None]

        ran = []

        async def receive_workflow(config, params=None, main=None):
            ran.append((config, params))
            return
            yield

        with _patched(workflows_utils, receive_workflow=receive_workflow):
            outputs = [
                asyncio.run(hooks[event][0].hooks[0](
                    {'tool_name': 'Bash'}, 'tu', None))
                for event in ('PreToolUse', 'Stop')
            ]
        assert outputs == [{}, {}]
        assert ran == [(system.manager.blocks[key],
                        {'tool_name': 'Bash', 'context_id': NO_CHAT})], (
            f"Hooks ran {ran}")

        _, client = _stream(member, [_result()])
        assert sorted(client.options.hooks) == ['PreToolUse', 'Stop']


def test_worktree_guard(main, ui):
    tmp = Path(tempfile.mkdtemp(prefix='ap_cc_worktree_'))
    repo = tmp / 'repo'
    tree = repo / '.worktrees' / 'zz'
    tree.mkdir(parents=True)
    sql.execute(
        "INSERT INTO contexts (kind, name, config, worktree) "
        "VALUES (?, ?, ?, ?)",
        ('ZZ_TEST', 'zz worktree chat', '{}',
         json.dumps({'repo': str(repo), 'path': str(tree)})))
    chat_id = sql.get_scalar(
        "SELECT MAX(id) FROM contexts WHERE kind = 'ZZ_TEST'")
    try:
        with ui.feature(f'{F}/worktree guard'):
            member = _member(workflow=_Workflow(chat_id))

            def decide(tool_name, tool_input):
                out = asyncio.run(member._worktree_hook(
                    {'tool_name': tool_name, 'tool_input': tool_input,
                     'cwd': str(tree)}, 'tu', None))
                return out.get('hookSpecificOutput', {}).get(
                    'permissionDecision')

            assert decide('Edit', {'file_path': str(repo / 'a.py')}) == 'deny'
            assert decide('Write', {'file_path': str(tree / 'a.py')}) is None
            assert decide('Bash', {'command': f'cd {repo} && ls'}) == 'deny'
            assert decide('Bash', {'command': 'ls'}) is None

            _, client = _stream(member, [_result()])
            matchers = [h.matcher for h in client.options.hooks['PreToolUse']]
            assert 'Edit|Write|MultiEdit|NotebookEdit|Bash' in matchers, (
                "The session has no worktree guard")
    finally:
        sql.execute("DELETE FROM contexts WHERE id = ?", (chat_id,))
        shutil.rmtree(tmp, ignore_errors=True)


def test_speed(main, ui):
    with ui.feature(f'{F}/speed'):
        member = _member()
        member._slowdown = 1.0
        member._model_end = None
        member._step_start = time.monotonic() - 0.3

        async def tool_round():
            await member._model_end_hook({}, 'tu', None)
            started = time.monotonic()
            await member._speed_hook({}, 'tu', None)
            return time.monotonic() - started

        paused = asyncio.run(tool_round())
        assert 0.25 <= paused < 2, f"Paused {paused:.2f}s after a 0.3s step"
        started = time.monotonic()
        asyncio.run(member._speed_hook({}, 'tu', None))
        assert time.monotonic() - started < 0.2, "Paused without a step"

        with _instance_attr(member.workflow, 'speed_override', lambda: 0.5):
            _, client = _stream(member, [_result()])
        hooks = client.options.hooks
        assert hooks['PreToolUse'][-1].hooks == [member._model_end_hook]
        assert hooks['PostToolUse'][-1].hooks == [member._speed_hook]
        _, client = _stream(_member(), [_result()])
        assert client.options.hooks is None, "Full speed added hooks"


def test_skills(main, ui):
    tmp = Path(tempfile.mkdtemp(prefix='ap_cc_skills_'))
    project_dir = tmp / 'zz_project'
    project_dir.mkdir()
    sql.execute("INSERT INTO projects (name, config) VALUES (?, ?)",
                ('ZZ_cc_skills_project',
                 json.dumps({'working_dir': str(project_dir)})))
    project_id = sql.get_scalar(
        "SELECT id FROM projects WHERE name = 'ZZ_cc_skills_project'")
    sql.execute("INSERT INTO skills (name, kind) VALUES (?, ?)",
                ('ZZ cc skill', f'PROJECT:{project_id}:Claude'))
    skills = system.manager.skills
    try:
        with ui.feature(f'{F}/skills'), _instance_attr(
                skills, 'skills_dir', lambda agent: tmp / 'skills' / agent):
            member = _cls()(config={}, workflow=_Workflow())
            skill = f"Skill(agentpilot:{skills._slug('ZZ cc skill')})"
            inside = member._skills_options(str(project_dir))
            assert inside['plugins'] == [
                {'type': 'local', 'path': str(tmp / 'skills')}], inside
            assert skill not in inside.get('disallowed_tools', []), (
                "The project's skill is disallowed in the project")
            manifest = tmp / 'skills' / '.claude-plugin' / 'plugin.json'
            assert json.loads(manifest.read_text())['name'] == 'agentpilot'
            assert skill in member._skills_options(str(tmp))[
                'disallowed_tools'], "The skill is allowed elsewhere"
            assert skill in member._skills_options(None)['disallowed_tools']
    finally:
        sql.execute("DELETE FROM skills WHERE name = 'ZZ cc skill'")
        sql.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        shutil.rmtree(tmp, ignore_errors=True)


def test_tool_display(main, ui):
    mod = _mod()

    def shown(*args, **kwargs):
        return json.loads(mod.agent_tool_json(*args, **kwargs))

    with ui.feature(f'{F}/tool call display'):
        edit_input = {'file_path': '/a.py', 'old_string': 'x',
                      'new_string': 'y'}
        assert shown('t1', 'Edit', edit_input) == {
            'id': 't1', 'name': 'Edit', 'kind': 'edit', 'input': edit_input,
            'paths': ['/a.py'],
            'diff': {'path': '/a.py', 'old_text': 'x', 'new_text': 'y'},
        }
        write = shown('t2', 'Write', {'file_path': '/b.py', 'content': 'new'},
                      old_text='old')
        assert write['diff'] == {
            'path': '/b.py', 'old_text': 'old', 'new_text': 'new'}
        kinds = {name: shown('t', name, {})['kind'] for name in (
            'Read', 'Grep', 'Bash', 'WebSearch', 'mcp__ui__view_ui')}
        assert kinds == {'Read': 'read', 'Grep': 'search', 'Bash': 'execute',
                         'WebSearch': 'fetch', 'mcp__ui__view_ui': 'other'}
        notebook = shown('t3', 'NotebookEdit', {'notebook_path': '/n.ipynb'})
        assert notebook['paths'] == ['/n.ipynb'] and 'diff' not in notebook
        empty = shown('t4', 'Bash', None)
        assert (empty['input'], empty['paths']) == ({}, [])

    with ui.feature(f'{F}/tool results'):
        fmt = mod.format_tool_result_content
        assert fmt('  done  ') == 'Result: done'
        assert fmt([{'type': 'text', 'text': 'a'},
                    {'type': 'text', 'text': 'b'}]) == 'Result: a\nb'
        assert fmt('bad', is_error=True) == 'Error: bad'
        assert fmt('x' * 600) == 'Result: ' + 'x' * 500
        assert fmt('x' * 600, whole=True) == 'Result: ' + 'x' * 600
        assert (fmt(''), fmt(None, is_error=True)) == ('Result', 'Error')
        block = mod.ToolResultBlock(tool_use_id='t', content='nope',
                                    is_error=True)
        assert fmt(block) == 'Error: nope'


def _cls():
    return system.manager.modules.get_module_class('Members', 'claude_code')


def _mod():
    return sys.modules[_cls().__module__]


class _Workflow:
    """Stands in for the workflow of the member."""

    def __init__(self, context_id=NO_CHAT, messages=()):
        self.context_id = context_id
        self.stop_requested = False
        self.chat_widget = None
        self._parent_workflow = None
        self.message_history = SimpleNamespace(messages=list(messages))
        self.updated = []

    def update_message(self, msg_id, content):
        self.updated.append((msg_id, content))

    def speed(self):
        return 1.0


def _member(config=None, workflow=None):
    """A Claude Code member with a fixed system message, prompt and
    working dir, and no app tools or skills."""
    member = _cls()(config=config or {}, workflow=workflow or _Workflow(),
                    member_id='2')

    async def system_message(**kwargs):
        return 'SYS'

    async def get_messages():
        return [{'role': 'user', 'content': 'Hi'}]

    async def format_config_value(key, default=''):
        return tempfile.gettempdir()

    member.system_message = system_message
    member.get_messages = get_messages
    member.format_config_value = format_config_value
    member.app_tools = lambda: []
    member._skills_options = lambda working_dir: {}
    return member


def _assistant(text, session='zz-session', parent=None):
    mod = _mod()
    return mod.AssistantMessage(
        content=[mod.TextBlock(text=text)], model='zz', session_id=session,
        parent_tool_use_id=parent)


def _result(**fields):
    return _mod().ResultMessage(**{
        'subtype': 'success', 'duration_ms': 1, 'duration_api_ms': 1,
        'is_error': False, 'num_turns': 1, 'session_id': 'zz-session',
        'terminal_reason': 'completed', **fields,
    })


def _fake_client(script):
    """An SDK client class replaying ``script``, the CLI's messages. A
    callable in it is awaited instead of sent."""
    class FakeClient:
        made = []

        def __init__(self, options):
            self.options = options
            self.queries = []
            self.rewound = []
            self.disconnected = False
            FakeClient.made.append(self)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def query(self, text):
            self.queries.append(text)

        async def interrupt(self):
            pass

        async def rewind_files(self, user_message_id):
            self.rewound.append(user_message_id)

        async def disconnect(self):
            self.disconnected = True

        async def receive_messages(self):
            for item in script:
                if callable(item):
                    await item()
                else:
                    yield item

    return FakeClient


def _stream(member, script, **module_attrs):
    """Run a turn of ``member`` against ``script``. Returns the blocks it
    yielded and the fake client, holding the session's options."""
    client = _fake_client(script)

    async def collect():
        return [block async for block in member.stream()]

    with _patched(_mod(), ClaudeSDKClient=client, **module_attrs):
        blocks = asyncio.run(collect())
    return blocks, client.made[-1]


@contextmanager
def _patched(obj, **attrs):
    saved = {name: getattr(obj, name) for name in attrs}
    for name, value in attrs.items():
        setattr(obj, name, value)
    try:
        yield
    finally:
        for name, value in saved.items():
            setattr(obj, name, value)


@contextmanager
def _instance_attr(obj, name, value):
    """Shadow a method of a live manager instance."""
    setattr(obj, name, value)
    try:
        yield
    finally:
        delattr(obj, name)


@contextmanager
def _user_answers(approved):
    """The user approves (True) or rejects (False) each tool. Yields the
    ``(chat id, tool call id, label)`` of each request."""
    asked = []

    def request_confirm(context_id, tool_call_id, label=''):
        asked.append((context_id, tool_call_id, label))
        future = asyncio.get_running_loop().create_future()
        future.set_result(approved)
        return future

    with _instance_attr(system.manager.runs, 'request_confirm',
                        request_confirm):
        yield asked
