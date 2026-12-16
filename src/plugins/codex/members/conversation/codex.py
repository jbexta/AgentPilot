import asyncio
import json
import re
from contextlib import suppress

from gui import system
from plugins.codex.utils import usage
from plugins.projects.utils import worktrees
from plugins.workflows.members.base import AcpAgent, kill_tagged
from plugins.workflows.utils.jsonrpc import JsonRpcClient, JsonRpcError
from utils import sql
from utils.helpers import set_module_type

# Codex runs commands as e.g. /bin/bash -lc 'echo hi'
SHELL_WRAPPER = re.compile(r"^\S*/(?:ba|z)?sh -lc '(.*)'$", re.DOTALL)


def diff_texts(diff):
    """The old and new text of a unified diff's hunks, or of a diff that is
    just the new file's content."""
    old, new, in_hunk = [], [], False
    for line in diff.splitlines():
        if line.startswith('@@'):
            in_hunk = True
        elif in_hunk and line[:1] in (' ', '-', '+'):
            if line[0] != '+':
                old.append(line[1:])
            if line[0] != '-':
                new.append(line[1:])
    return ('\n'.join(old), '\n'.join(new)) if in_hunk else ('', diff)


def as_tool_call(item):
    """A Codex thread item as an ACP tool call, as ``AcpAgent`` shows them,
    or None if it isn't a tool call."""
    status = {'completed': 'completed', 'failed': 'failed', 'declined': 'failed'}.get(
        item.get('status'), 'in_progress')
    if item['type'] == 'commandExecution':
        command = item['command']
        if shell := SHELL_WRAPPER.match(command):
            command = shell[1].replace("'\\''", "'")
        output = item.get('aggregatedOutput') or ''
        if item.get('exitCode') not in (None, 0):
            output += f"\n(exit code {item['exitCode']})"
        return {'title': 'Shell', 'kind': 'execute', 'status': status, 'rawOutput': output,
                'rawInput': {'command': command, 'cwd': item['cwd']}}
    if item['type'] == 'fileChange':
        changes = item['changes']
        tool_call = {'title': 'Edit', 'kind': 'edit', 'status': status,
                     'locations': [{'path': c['path']} for c in changes]}
        if changes:
            old, new = diff_texts(changes[0]['diff'])
            tool_call['diff'] = {'path': changes[0]['path'], 'oldText': old, 'newText': new}
        return tool_call
    if item['type'] == 'mcpToolCall':
        output = (item.get('error') or {}).get('message') or '\n'.join(
            c.get('text', '') for c in (item.get('result') or {}).get('content', []))
        return {'title': f"{item['server']}/{item['tool']}", 'kind': 'other', 'status': status,
                'rawInput': item['arguments'] or {}, 'rawOutput': output}
    if item['type'] == 'webSearch':
        return {'title': 'WebSearch', 'kind': 'fetch', 'status': status,
                'rawInput': {'query': item['query']}}
    return None


@set_module_type(module_type='Members', settings='codex_settings')
class Codex(AcpAgent):
    """Runs the official ``codex app-server`` (JSON-RPC over stdio) instead
    of ACP. The member's settings go with each thread request, and the
    login and app tools with ``-c`` config overrides."""
    agent_name = 'Codex'
    context_files = ('AGENTS.md',)
    skills_dir = '.agents/skills'
    file_editor_config = {'chat.sandbox': 'workspace-write', 'chat.approval_policy': 'never'}
    command = ('codex', 'app-server')
    install_hint = 'Install it with `npm i -g @openai/codex`, then run `codex login`.'
    api_key_env_vars = ('OPENAI_API_KEY', 'CODEX_API_KEY')

    _client = None  # the app-server client while a turn is running
    _turn_id = None
    _turn_done = None

    get_usage = classmethod(usage.get_usage)
    read_tokens = staticmethod(usage.read_tokens)

    async def queue_message(self, text):
        """Steer the running turn with a message. False when no turn is
        running."""
        if self._client is None or self._turn_id is None:
            return False
        try:
            await self._client.request('turn/steer', {
                'threadId': self._session_id,
                'input': [{'type': 'text', 'text': text}],
                'expectedTurnId': self._turn_id,
            })
        except JsonRpcError:  # the turn ended meanwhile
            return False
        self._put('user', text)
        return True

    def thread_params(self, system_msg, working_dir):
        """The member's settings, for starting, resuming or forking a
        thread."""
        sandbox = self.config.get('chat.sandbox', 'workspace-write')
        if sandbox == 'danger-full-access' and worktrees.get(self.workflow.context_id):
            # The sandbox keeps writes in the working dir, the worktree
            sandbox = 'workspace-write'
        params = {
            'cwd': working_dir,
            'approvalPolicy': self.config.get('chat.approval_policy', 'on-request'),
            'sandbox': sandbox,
        }
        if model := self.config.get('chat.codex_model', ''):
            params['model'] = model
        if system_msg:
            params['developerInstructions'] = system_msg
        return params

    def _fork_turn(self):
        """The turn to fork the thread after, when the current branch left
        the thread before its end, else None."""
        if not self._session_id:
            return None
        anchor = next((
            m for m in reversed(self.workflow.message_history.messages)
            if m.log and m.log.get('session_id') == self._session_id and m.log.get('uuid')
        ), None)
        later = anchor and sql.get_scalar(
            "SELECT 1 FROM contexts_messages "
            "WHERE id > ? AND json_extract(log, '$.session_id') = ? "
            "AND json_extract(log, '$.context_id') = ? "
            "AND json_extract(log, '$.uuid') != ? LIMIT 1",
            (anchor.id, self._session_id, self.workflow.context_id, anchor.log['uuid']))
        return anchor.log['uuid'] if later else None

    async def stream(self, *args, **kwargs):
        if message := self.not_installed_message():
            yield 'system', message
            return
        prompt, system_msg, working_dir, run_tag, env = await self._start_turn()
        self._turn_id = self._uuid = self._prompt_uuid = None
        self._turn_done = asyncio.get_running_loop().create_future()
        mcp_url, mcp_token = await self._register_app_tools()
        command = list(self.command)
        if self.config.get('chat.force_subscription', True):
            command += ['-c', 'forced_login_method="chatgpt"']
        if mcp_url:
            command += ['-c', f'mcp_servers.ui.url={json.dumps(mcp_url)}']  # TOML reads JSON strings
        thread_params = self.thread_params(system_msg, working_dir)
        fork_turn = self._fork_turn()
        try:
            async with JsonRpcClient(
                command, working_dir, env,
                on_notification=self._on_codex_notification,
                on_request=self._on_codex_request,
                on_stderr=self.print_stderr,
                jsonrpc_header=False,
            ) as client:
                stop_task = asyncio.create_task(self._watch_stop(
                    lambda: client.request('turn/interrupt', {'threadId': self._session_id, 'turnId': self._turn_id}),
                    client.disconnect))
                client.exited.add_done_callback(lambda _: self._turn_done.done() or self._turn_done.set_exception(
                    ConnectionError('Codex exited before finishing the turn')))
                try:
                    await client.request('initialize', {
                        'clientInfo': {'name': 'agentpilot', 'title': 'AgentPilot', 'version': '0.6.0'},
                    })
                    await client.notify('initialized', {})
                    thread = None
                    if self._session_id:
                        with suppress(JsonRpcError):
                            thread = await client.request(
                                'thread/fork' if fork_turn else 'thread/resume',
                                {'threadId': self._session_id, 'excludeTurns': True, **thread_params,
                                 **({'lastTurnId': fork_turn} if fork_turn else {})})
                    thread = thread or await client.request('thread/start', thread_params)
                    self._session_id = thread['thread']['id']
                    turn_params = {'threadId': self._session_id, 'input': [{'type': 'text', 'text': prompt}]}
                    if effort := self.config.get('chat.effort', None):
                        turn_params['effort'] = effort
                    turn = await client.request('turn/start', turn_params)
                    # Saved with the turn's messages, where a branch can fork
                    self._turn_id = self._uuid = self._prompt_uuid = turn['turn']['id']
                    self._client = client
                    await self.take_held_messages()
                    async for block in self._relay(self._turn_done):
                        yield block
                    if self.workflow.stop_requested:
                        return
                    turn = self._turn_done.result()
                    if turn['status'] == 'failed':
                        yield 'system', f"Stopped: {(turn.get('error') or {}).get('message', 'The turn failed')}"
                finally:
                    self._client = None
                    stop_task.cancel()
                    if self.workflow.stop_requested:
                        await client.disconnect()
                        await asyncio.to_thread(kill_tagged, run_tag)
        finally:
            if mcp_token:
                system.manager.mcp_server.unregister(mcp_token)

    def _on_codex_notification(self, method, params):
        if method == 'turn/completed':
            if not self._turn_done.done():
                self._turn_done.set_result(params['turn'])
        elif method == 'error' and not params['willRetry']:
            self._put('system', f"Error: {params['error']['message']}")
        elif method in ('item/started', 'item/completed'):
            item, completed = params['item'], method == 'item/completed'
            if item['type'] in ('agentMessage', 'reasoning'):
                text = item.get('text') or '\n\n'.join(item.get('summary') or item.get('content') or [])
                if completed and text.strip():
                    self._put('assistant' if item['type'] == 'agentMessage' else 'thinking', text)
            elif tool_call := as_tool_call(item):
                self._tool_calls.setdefault(item['id'], {}).update(tool_call)
                self._show_tool_call(item['id'])
                if completed:
                    self._put('agent_tool_result', self._tool_result_text(self._tool_calls[item['id']]))

    async def _on_codex_request(self, method, params):
        """Ask the user to approve a command or file change on its bubble,
        or to answer Codex's questions in a question bubble."""
        if method == 'item/tool/requestUserInput':
            return await self._ask_user(params['questions'])
        if method not in ('item/commandExecution/requestApproval', 'item/fileChange/requestApproval'):
            return None
        command = 'commandExecution' in method
        tool_call = self._tool_calls.setdefault(params['itemId'], {
            'title': 'Shell' if command else 'Edit',
            'kind': 'execute' if command else 'edit',
            'rawInput': {'command': params.get('command') or '', 'cwd': params.get('cwd')} if command else {},
        })
        self._show_tool_call(params['itemId'])
        # Writing outside the working dir asks to grant its root
        grant = [{'path': params['grantRoot']}] if params.get('grantRoot') else []
        if self._touches_main_checkout({**tool_call, 'locations': (tool_call.get('locations') or []) + grant}):
            approved = False
        else:
            approved, _ = await system.manager.runs.confirm(
                self.workflow.context_id, params['itemId'], label=params.get('reason') or tool_call['title'])
        if self.workflow.stop_requested:
            return {'decision': 'cancel'}
        return {'decision': 'accept' if approved else 'decline'}

    async def _ask_user(self, questions):
        """Ask Codex's questions in a question bubble, answering each by its
        id. Unanswered on stop."""
        answers = await self.ask_question({'questions': [
            {'question': q['question'], 'header': q['header'], 'options': q.get('options') or []}
            for q in questions
        ]})
        return {'answers': {
            q['id']: {'answers': [answers[q['question']]]}
            for q in questions if answers.get(q['question'])
        }}
