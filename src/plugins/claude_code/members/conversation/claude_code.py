import asyncio
import json
import os
import sys
import time
import uuid
from collections import defaultdict
from pathlib import Path

from gui import system
from plugins.projects.utils import worktrees
from plugins.workflows.members.base import AcpAgent, RUN_TAG_VAR, kill_tagged
from utils import module_mirror
from utils.helpers import set_module_type
from claude_agent_sdk import (
    ClaudeAgentOptions, ClaudeSDKClient, AssistantMessage, TextBlock,
    HookMatcher, ThinkingBlock, ToolUseBlock, ToolResultBlock,
    ServerToolUseBlock, ServerToolResultBlock, UserMessage, ResultMessage,
    ConversationResetMessage, SystemMessage,
    PermissionResultAllow, PermissionResultDeny,
    create_sdk_mcp_server, tool,
)
from claude_agent_sdk._internal.sessions import _read_session_file
from plugins.claude_code.utils import api_requests, usage


def format_tool_result_content(content, is_error=False, whole=False):
    """Format a tool-result block's content into a short display string.

    Accepts either a raw content payload (string or list of dict blocks,
    as found in JSONL session logs) or an SDK ``ToolResultBlock``.
    """
    if hasattr(content, 'content'):
        is_error = getattr(content, 'is_error', False)
        content = content.content or ''
    if isinstance(content, list):
        content = '\n'.join(
            s.get('text', '') if isinstance(s, dict) else str(s)
            for s in content
        )
    body = str(content or '').strip()[:None if whole else 500]
    prefix = 'Error: ' if is_error else 'Result: '
    return (prefix + body) if body else prefix.rstrip(': ')


TOOL_KINDS = {
    'Edit': 'edit', 'Write': 'edit', 'MultiEdit': 'edit',
    'NotebookEdit': 'edit', 'Read': 'read', 'Glob': 'search',
    'Grep': 'search', 'Bash': 'execute', 'WebFetch': 'fetch',
    'WebSearch': 'fetch',
}


def agent_tool_json(tool_id, name, tool_input, old_text=''):
    """A Claude tool use as an ``agent_tool`` message payload.
    ``old_text`` is the file's contents before a ``Write``."""
    tool_input = tool_input or {}
    path = tool_input.get('file_path') or tool_input.get('notebook_path')
    payload = {
        'id': tool_id,
        'name': name,
        'kind': TOOL_KINDS.get(name, 'other'),
        'input': tool_input,
        'paths': [path] if path else [],
    }
    if name == 'Edit':
        payload['diff'] = {
            'path': path,
            'old_text': tool_input.get('old_string') or '',
            'new_text': tool_input.get('new_string') or '',
        }
    elif name == 'Write':
        payload['diff'] = {
            'path': path,
            'old_text': old_text,
            'new_text': tool_input.get('content') or '',
        }
    return json.dumps(payload)


CC_SETTINGS_PATH = Path.home() / '.claude' / 'agentpilot_cc_settings.json'


def force_subscription_settings():
    """Write (once) a settings file pinning Claude Code to subscription auth.

    AgentPilot resolves ``$ANTHROPIC_API_KEY`` from the environment for its
    own LiteLLM calls, and the CLI the SDK spawns inherits that environment.
    An API key beats stored OAuth, so without this the session bills the key
    rather than the user's logged-in plan. ``forceLoginMethod`` makes the CLI
    skip the key and use ``~/.claude/.credentials.json`` instead.

    Returns the path to pass as ``--settings``, or None if it can't be written.
    """
    desired = {'forceLoginMethod': 'claudeai'}
    try:
        CC_SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
        try:
            current = json.loads(CC_SETTINGS_PATH.read_text())
        except (OSError, ValueError):
            current = None
        if current != desired:
            CC_SETTINGS_PATH.write_text(json.dumps(desired, indent=2))
        return str(CC_SETTINGS_PATH)
    except OSError:
        return None


CONFIRM_HOOK_TIMEOUT = 7 * 24 * 3600  # the user may approve much later


def print_stderr(line):
    print(f"[claude-code stderr] {line}", file=sys.stderr, flush=True)


@set_module_type(module_type='Members', settings='claude_code_settings')
class ClaudeCode(AcpAgent):
    agent_name = 'Claude'
    install_hint = 'Install it with `curl -fsSL https://claude.ai/install.sh | bash`, then run `claude`.'
    self_paced = True
    context_files = ('CLAUDE.md',)
    context_dirs = ('.claude',)
    skills_dir = '.claude/skills'
    plans_dir = '.claude/plans'
    file_editor_config = {
        'chat.permission_mode': 'default',
        'builtin_tools': {
            'bash': False,
            'read': True,
            'write': True,
            'edit': True,
            'glob': True,
            'grep': True,
            'webfetch': False,
            'websearch': False,
        },
    }
    _client = None  # the SDK client while a turn is running
    pending = ()  # queued messages the CLI hasn't taken up yet
    get_usage = staticmethod(usage.get_usage)
    read_tokens = staticmethod(usage.read_tokens)
    message_context = staticmethod(api_requests.message_context)

    async def queue_message(self, text):
        """Send a message into the running turn. The CLI takes it up at the
        next tool call, or after the turn. False when no turn is running."""
        if self._client is None:
            return False
        self.pending.append(text)
        system.manager.runs.signals.item_updated.emit(self.workflow.context_id)
        await self._client.query(text)
        return True

    def _build_allowed_tools(self):
        """Build the list of built-in Claude Code tools from the toggle settings.

        Returns:
            list: List of allowed tool names
        """
        tool_mapping = {
            'bash': 'Bash',
            'read': 'Read',
            'write': 'Write',
            'edit': 'Edit',
            'glob': 'Glob',
            'grep': 'Grep',
            'webfetch': 'WebFetch',
            'websearch': 'WebSearch',
            'agent': 'Agent',
        }

        default_enabled = ('bash', 'read', 'write', 'edit', 'glob', 'grep')
        return [
            name for key, name in tool_mapping.items()
            if self.config.get(f'builtin_tools.{key}', key in default_enabled)
        ]

    def _ui_mcp_server(self):
        """An in-process MCP server serving the selected app and workflow tools,
        with the names to auto-approve and the names requiring the user's
        confirmation. None when no custom tools are selected."""
        app_tools = self.app_tools()
        if not app_tools:
            return None

        def as_mcp(handler):
            async def mcp_handler(args):
                text, is_error = await handler(args)
                return {'content': [{'type': 'text', 'text': text}], 'is_error': is_error}
            return mcp_handler

        sdk_tools = [
            tool(t['name'], t['description'], t['schema'])(as_mcp(t['handler']))
            for t in app_tools
        ]
        confirm_names = {f'mcp__ui__{t["name"]}' for t in app_tools if t['confirm']}
        # Confirmation is enforced by `_confirm_hook` in every permission
        # mode, so all ui tools skip the SDK's own permission prompt.
        auto_approve = [f'mcp__ui__{t.name}' for t in sdk_tools]
        return create_sdk_mcp_server('ui', tools=sdk_tools), auto_approve, confirm_names

    async def _confirm_hook(self, input_dict, tool_use_id, context):
        """PreToolUse hook awaiting the user's approval of a confirm tool.
        Hooks run in every permission mode, unlike `_can_use_tool`."""
        label = input_dict.get('tool_name', '').removeprefix('mcp__ui__')
        approved, reason = await system.manager.runs.confirm(self.workflow.context_id, tool_use_id, label=label)
        return {
            'hookSpecificOutput': {
                'hookEventName': 'PreToolUse',
                'permissionDecision': 'allow' if approved else 'deny',
                'permissionDecisionReason': reason,
            }
        }

    async def _worktree_hook(self, input_dict, tool_use_id, context):
        """PreToolUse hook refusing edits and commands in the main checkout
        of a chat isolated in a worktree."""
        reason = worktrees.refusal(
            worktrees.get(self.workflow.context_id),
            input_dict.get('tool_name', ''),
            input_dict.get('tool_input', {}),
            input_dict.get('cwd'),
        )
        if reason is None:
            return {}
        return {
            'hookSpecificOutput': {
                'hookEventName': 'PreToolUse',
                'permissionDecision': 'deny',
                'permissionDecisionReason': reason,
            }
        }

    async def _model_end_hook(self, input_dict, tool_use_id, context):
        """PreToolUse hook marking the end of the agent's model step."""
        self._model_end.setdefault(input_dict.get('agent_id'), time.monotonic())
        return {}

    async def _speed_hook(self, input_dict, tool_use_id, context):
        """PostToolUse hook pausing for the workflow's `Speed`, in proportion
        to the agent's last model step."""
        agent_id = input_dict.get('agent_id')
        model_end = self._model_end.pop(agent_id, None)
        if model_end is not None:
            model_time = model_end - self._step_start.get(agent_id, model_end)
            await self.workflow.pace(model_time, self.speed)
        self._step_start[agent_id] = time.monotonic()
        return {}

    def _update_tool_use(self, tool_use_id, update):
        """Apply `update` to a saved tool use's payload, with what only
        arrives with the tool's result, and redraw its bubble."""
        for msg in reversed(self.workflow.message_history.messages):
            if msg.role == 'agent_tool' and tool_use_id in msg.content:
                payload = json.loads(msg.content)
                update(payload)
                content = json.dumps(payload)
                self.workflow.update_message(msg.id, content)
                break
        else:
            return
        chat = self.workflow.chat_widget
        if chat:
            for container in chat.message_collection.chat_bubbles:
                if getattr(container.bubble, 'tool_use_id', None) == tool_use_id:
                    container.bubble.setMarkdownText(content)

    def _resume_options(self):
        """The options resuming the session on the current branch, and the
        prompt uuid of the first session turn the branch drops. A branch
        leaving the session before its end forks it there."""
        if not self.restore_session_id():
            return {}, None
        options = {'resume': self._session_id}
        # A turn killed mid-stream can leave uuids the CLI never wrote
        transcript = _read_session_file(self._session_id, None) or ''
        anchor = next((
            m for m in reversed(self.workflow.message_history.messages)
            if m.role in ('assistant', 'agent_tool_result') and m.log
            and m.log.get('session_id') == self._session_id
            and f'"uuid":"{m.log.get("uuid")}"' in transcript
        ), None)
        later = anchor and self.next_in_session(anchor)
        if not later:
            return options, None
        options |= {'resume_session_at': anchor.log['uuid'], 'fork_session': True}
        dropped = later.get('prompt_uuid')
        return options, dropped if dropped != anchor.log.get('prompt_uuid') else None

    def _build_hooks(self):
        """Build SDK hooks dict from config.

        Returns
        -------
        dict or None
            Mapping of HookEvent to list[HookMatcher], or None if no
            hooks are configured.
        """
        hook_rows = self.config.get('hooks.data', [])
        if not hook_rows:
            return None

        def _make_callback(name):
            async def _hook_callback(input_dict, tool_use_id, ctx):
                from gui import system
                from plugins.workflows.utils.workflows import compute_workflow_async
                lookup_name = name.replace('-', '_').replace(' ', '_')
                for mgr in (system.manager.blocks,
                             system.manager.tools,
                             system.manager.agents):
                    if lookup_name in mgr:
                        config = mgr[lookup_name]
                        await compute_workflow_async(
                            config,
                            params={**input_dict, 'context_id': self.workflow.context_id},
                            main=system.manager._main_gui,
                        )
                        return {}
                return {}
            return _hook_callback

        grouped = defaultdict(list)
        for row in hook_rows:
            event = row.get('event', 'PreToolUse')
            matcher = row.get('matcher', 'All')
            entity_val = row.get('entity', '')
            entity_name = entity_val.rsplit(':', 2)[0] if entity_val else ''
            if not entity_name or entity_name == 'Select entity...':
                continue

            grouped[event].append(
                HookMatcher(
                    matcher=None if matcher == 'All' else matcher,
                    hooks=[_make_callback(entity_name)],
                )
            )

        return dict(grouped) if grouped else None

    async def _can_use_tool(self, tool_name, input_dict, context):
        """Callback for Claude Code SDK tool permission requests.

        Shows accept/reject buttons on the matching tool-call bubble and
        waits for user decision.
        ``AskUserQuestion`` is routed to a dedicated question bubble that
        returns the user's selections as ``updated_input`` for the SDK.

        Parameters
        ----------
        tool_name : str
            Name of the tool requesting permission.
        input_dict : dict
            Tool input parameters.
        context : ToolPermissionContext
            Permission context from the SDK.

        Returns
        -------
        PermissionResult
            Allow or Deny based on user's button click.
        """
        if tool_name == 'AskUserQuestion':
            # The SDK expects the original questions plus the answers
            # dict back as ``updated_input``.
            return PermissionResultAllow(updated_input={
                'questions': input_dict.get('questions', []),
                'answers': await self.ask_question(input_dict),
            })

        mode = self.config.get('chat.permission_mode', 'default')
        if mode == 'acceptEdits' and tool_name in (
            'Write', 'Edit', 'NotebookEdit',
        ):
            return PermissionResultAllow()

        prompt = '\n'.join(filter(None, (
            context.title, context.decision_reason, context.blocked_path,
        )))
        approved, reason = await system.manager.runs.confirm(
            self.workflow.context_id, context.tool_use_id, label=prompt or tool_name,
        )
        return PermissionResultAllow() if approved else PermissionResultDeny(message=reason)

    def _skills_options(self, working_dir):
        """Serve the app's Claude skills to this session from their one
        fixed ``app_skills/Claude`` folder, shaped as a local plugin. The
        folder can't vary per session, so the CWD rule — project-scoped
        skills are only available when the session's working_dir is that
        project's — is enforced by disallowing the Skill tool for every
        non-matching project skill.
        """
        from gui import system
        from utils import sql

        mgr = system.manager.skills
        plugin_dir = mgr.skills_dir(self.agent_name).parent
        plugin_json = plugin_dir / '.claude-plugin' / 'plugin.json'
        if not plugin_json.exists():
            plugin_json.parent.mkdir(parents=True, exist_ok=True)
            plugin_json.write_text(
                json.dumps({'name': 'agentpilot', 'version': '0.1.0'}),
                encoding='utf-8',
            )
        wd = os.path.realpath(working_dir) if working_dir else None
        disallowed = []
        rows = sql.get_results(
            "SELECT name, kind FROM skills WHERE kind LIKE 'PROJECT:%:' || ?",
            (self.agent_name,)
        ) or []
        for name, kind in rows:
            project_dir = sql.get_scalar(
                "SELECT json_extract(config, '$.working_dir') FROM projects WHERE id = ?",
                (int(kind.split(':')[1]),)
            )
            if not wd or not project_dir or os.path.realpath(project_dir) != wd:
                disallowed.append(f'Skill(agentpilot:{mgr._slug(name)})')
        return {
            'plugins': [{'type': 'local', 'path': str(plugin_dir)}],
            **({'disallowed_tools': disallowed} if disallowed else {}),
        }

    def _stream_hooks(self, confirm_names):
        """The configured hooks plus the app's own: tool confirmation,
        worktree isolation, module mirroring and pacing."""
        hooks = defaultdict(list, self._build_hooks() or {})
        if confirm_names:
            hooks['PreToolUse'].append(HookMatcher(
                matcher='|'.join(sorted(confirm_names)),
                hooks=[self._confirm_hook],
                timeout=CONFIRM_HOOK_TIMEOUT,
            ))
        if worktrees.get(self.workflow.context_id):
            hooks['PreToolUse'].append(HookMatcher(
                matcher='Edit|Write|MultiEdit|NotebookEdit|Bash',
                hooks=[self._worktree_hook],
            ))
        if module_mirror.is_active():
            matcher = module_mirror.TOOL_MATCHER
            hooks['PreToolUse'].append(HookMatcher(
                matcher=matcher, hooks=[module_mirror.before_tool_hook]))
            for event in ('PostToolUse', 'PostToolUseFailure'):
                hooks[event].append(HookMatcher(
                    matcher=matcher, hooks=[module_mirror.after_tool_hook]))
        hooks['PreToolUse'].append(HookMatcher(hooks=[self._model_end_hook]))
        hooks['PostToolUse'].append(HookMatcher(
            hooks=[self._speed_hook],
            timeout=CONFIRM_HOOK_TIMEOUT,
        ))
        return dict(hooks)

    def _cli_env(self, run_tag):
        """The CLI's extra args and environment. It echoes queued messages
        as it takes them up, and reports when it's idle, so the turn ends
        only once they're all answered."""
        extra_args = {'replay-user-messages': None}
        cc_env = {RUN_TAG_VAR: run_tag, 'CLAUDE_CODE_EMIT_SESSION_STATE_EVENTS': '1'}
        if not self.config.get('chat.force_subscription', True):
            return extra_args, cc_env
        cc_settings = force_subscription_settings()
        if cc_settings:
            extra_args["settings"] = cc_settings
        # Shadow the API-key vars for the spawned CLI only. AgentPilot
        # still needs them in its own environment for LiteLLM; the CLI
        # must not see them or it bills the key instead of the plan.
        cc_env |= {
            "ANTHROPIC_API_KEY": "",
            "ANTHROPIC_AUTH_TOKEN": "",
            "ANTHROPIC_BASE_URL": "",
        }
        return extra_args, cc_env

    async def _rewind_files(self, dropped, working_dir, cc_env, extra_args):
        """Rewind files to before the dropped turn, in the session that
        made their checkpoints. Returns an error message on failure."""
        rewind_options = ClaudeAgentOptions(
            cwd=working_dir, env=cc_env, extra_args=extra_args,
            resume=self._session_id, enable_file_checkpointing=True,
        )
        try:
            async with ClaudeSDKClient(options=rewind_options) as client:
                await client.query('')
                async for _ in client.receive_messages():
                    await client.rewind_files(dropped)
                    break
        except Exception as e:
            return f'Files not rewound: {e}'
        return None

    def _client_options(self, system_msg, working_dir, cc_env, extra_args, resume):
        if self.config.get('chat.sys_msg_mode', 'APPEND') == 'APPEND':
            system_msg = {
                'type': 'preset',
                'preset': 'claude_code',
                'append': system_msg,
            }
        ui_server = self._ui_mcp_server()
        model = self.config.get('chat.claude_model', '')
        return ClaudeAgentOptions(
            system_prompt=system_msg,
            **({"model": model} if model else {}),
            max_turns=self.config.get('chat.max_turns', None),
            max_buffer_size=32 * 1024 * 1024,
            effort=self.config.get('chat.effort', None),
            thinking={"type": "adaptive", "display": "summarized"},
            max_budget_usd=self.config.get('chat.max_budget', None),
            verbatim_prompts=self.config.get('chat.verbatim_prompts', False),
            strict_mcp_config=self.config.get('chat.strict_mcp', False),
            tools=self._build_allowed_tools(),
            can_use_tool=self._can_use_tool,
            permission_mode=self.config.get('chat.permission_mode', 'default'),
            extra_args=extra_args,
            env=cc_env,
            stderr=print_stderr,
            cwd=working_dir,
            hooks=self._stream_hooks(ui_server[2] if ui_server else ()),
            enable_file_checkpointing=self.config.get('chat.file_rewind', False),
            **resume,
            **({"mcp_servers": {'ui': ui_server[0]}, "allowed_tools": ui_server[1]} if ui_server else {}),
            **self._skills_options(working_dir),
        )

    def _assistant_chunks(self, msg, app_tool_ids):
        subagent = msg.parent_tool_use_id is not None
        if msg.session_id and not subagent:
            self._session_id = msg.session_id
        for block in msg.content:
            if isinstance(block, TextBlock):
                # A subagent's text would split the step group,
                # and its report is in the Agent tool's result
                if not subagent:
                    yield 'assistant', block.text
            elif isinstance(block, ThinkingBlock):
                if block.thinking.strip():
                    yield 'thinking', block.thinking
            elif isinstance(block, (ToolUseBlock, ServerToolUseBlock)):
                if block.name.startswith('mcp__ui__'):
                    app_tool_ids.add(block.id)
                yield 'agent_tool', agent_tool_json(
                    block.id, block.name, block.input)
            elif isinstance(block, ServerToolResultBlock):
                yield 'agent_tool_result', format_tool_result_content(block)

    def _tool_result_chunks(self, msg, app_tool_ids):
        tool_result = msg.tool_use_result
        for block in msg.content:
            if not isinstance(block, ToolResultBlock):
                continue
            if isinstance(tool_result, dict) and tool_result.get('type') == 'update':
                self._update_tool_use(block.tool_use_id, lambda p: p['diff'].update(old_text=tool_result['originalFile']))
            if block.is_error:
                self._update_tool_use(block.tool_use_id, lambda p: p.update(failed=True))
            yield 'agent_tool_result', format_tool_result_content(
                block, whole=block.tool_use_id in app_tool_ids)

    def _message_chunks(self, msg, app_tool_ids):
        """The (role, content) chunks of a message from the CLI."""
        if isinstance(msg, AssistantMessage):
            yield from self._assistant_chunks(msg, app_tool_ids)
        elif isinstance(msg, UserMessage) and isinstance(msg.content, list):
            yield from self._tool_result_chunks(msg, app_tool_ids)
        elif isinstance(msg, ConversationResetMessage):
            self._session_id = None
        elif isinstance(msg, ResultMessage) and (
            msg.is_error or msg.terminal_reason not in (None, 'completed')
        ):
            reason = msg.terminal_reason or msg.subtype
            details = '\n'.join(msg.errors or [])
            yield 'system', f'Stopped: {reason}\n{details}'.strip()

    def _take_echo(self, msg, prompt):
        """The queued message a main-session user message echoes, or None.
        Notes the prompt's uuid when it echoes the prompt."""
        blocks = msg.content if isinstance(msg.content, list) else [TextBlock(text=msg.content)]
        text = ''.join(b.text for b in blocks if isinstance(b, TextBlock))
        if text == prompt and self._prompt_uuid is None:
            self._prompt_uuid = msg.uuid
        elif text and self.pending:
            return self.pending.pop(0)
        return None

    async def _receive(self, client, prompt):
        """Send the prompt and yield the turn's chunks until the CLI is
        idle with every queued message answered, or the user stops it."""
        state = None  # the CLI's session state, None if it doesn't report it
        result = False
        app_tool_ids = set()
        # by agent_id, None for the main agent
        self._model_end, self._step_start = {}, {None: time.monotonic()}
        await client.query(prompt)
        self._client = client
        await self.take_held_messages()
        async for msg in client.receive_messages():
            if self.workflow and self.workflow.stop_requested:
                break
            self._parent_tool_use_id = getattr(msg, 'parent_tool_use_id', None)
            # A subagent's entries aren't in the main session
            self._uuid = None if self._parent_tool_use_id else getattr(msg, 'uuid', None)
            for chunk in self._message_chunks(msg, app_tool_ids):
                yield chunk
            if isinstance(msg, ResultMessage):
                result = True
            elif isinstance(msg, SystemMessage) and msg.subtype == 'session_state_changed':
                state = msg.data.get('state')
            elif isinstance(msg, UserMessage) and msg.parent_tool_use_id is None:
                echoed = self._take_echo(msg, prompt)
                if echoed is not None:
                    yield 'user', echoed
                    system.manager.runs.signals.item_updated.emit(self.workflow.context_id)
                    result = False
            if result and not self.pending and state in (None, 'idle'):
                break

    async def stream(self, *args, **kwargs):
        system_msg = await self.system_message()
        messages = await self.get_messages()
        if len(messages) == 0:
            raise NotImplementedError()
        prompt = messages[-1].get('content', None)
        if prompt is None:
            raise NotImplementedError()

        working_dir = await self.format_config_value('working_dir', '{{ cwd }}') or self.default_working_dir()
        resume, dropped = self._resume_options()
        self._uuid = self._prompt_uuid = None
        run_tag = f'{os.getpid()}:{uuid.uuid4().hex}'
        extra_args, cc_env = self._cli_env(run_tag)

        if dropped and self.config.get('chat.file_rewind', False):
            error = await self._rewind_files(dropped, working_dir, cc_env, extra_args)
            if error:
                yield 'system', error

        options = self._client_options(system_msg, working_dir, cc_env, extra_args, resume)
        async with ClaudeSDKClient(options=options) as client:
            # Background watcher: when the user clicks the stop button
            # ``workflow.stop_requested`` flips to True. The SDK may be
            # blocked on a subprocess read, so the ``async for`` in
            # ``_receive`` won't see the flag on its own. Calling
            # ``client.interrupt`` sends a control-request to the CLI which
            # unblocks the current turn; the loop then observes the flag
            # and breaks.
            stop_task = asyncio.create_task(self._watch_stop(client.interrupt, client.disconnect))
            self.pending = []
            try:
                async for chunk in self._receive(client, prompt):
                    yield chunk
            finally:
                self._client = None
                for text in self.pending:  # never taken up, so hold it for the next turn
                    system.manager.runs.hold_message(self.workflow.context_id, text)
                self.pending = []
                stop_task.cancel()
                if self.workflow and self.workflow.stop_requested:
                    await client.disconnect()
                    await asyncio.to_thread(kill_tagged, run_tag)
