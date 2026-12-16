import asyncio
import copy
import json
import os
import uuid
from typing import Any

from gui import system
from plugins.workflows.members import LlmMember
from utils import sql
from utils.filesystem import get_application_path
from utils.helpers import set_module_type, convert_model_json_to_obj

DELEGATE_PROMPT = (
    'You are working for a live voice agent, which delegated to you during '
    'its conversation. Do what the conversation below asks for. Your final '
    'reply is spoken aloud by the voice agent, so keep it brief.'
)
DELEGATE_ROLES = 'thinking, block, tool, assistant'


@set_module_type(module_type='Members', settings='live_agent_settings')
class LiveAgent(LlmMember):
    """A full duplex voice conversation with a GPT-Live model.

    Running the member opens the session and streams the microphone into it
    until the run is stopped. Both sides of the conversation are saved as
    message rows as they are spoken, so the transcript is the member's output.
    """
    default_role = 'assistant'
    avatar_key = 'avatar_path'
    default_avatar = ':/resources/icon-mic-member.png'
    default_name = 'Live Agent'
    workflow_insert_mode = 'list'
    conversational = True
    live_client = True
    OUTPUT = Any

    @property
    def INPUTS(self):
        return {
            'MESSAGE': Any,
            'CONFIG': {
                'live.sys_msg': str,
            },
        }

    @property
    def OUTPUTS(self):
        return {
            'OUTPUT': Any,
            'DELEGATE OUT': Any,
        }

    def __init__(self, **kwargs):
        super().__init__(**kwargs, model_config_key='live.model')
        self.name = self.config.get('name', self.default_name)
        self._row = {'role': None, 'id': None, 'text': ''}
        self._pcm = bytearray()
        self._backend_model = ''
        self._delegations = set()  # running delegation tasks
        self._delegate_locks = {}  # member_id: Lock, a delegate runs one turn at a time
        self._delegated_upto = {}  # member_id: id of the last message it was sent
        self._delegate_chats = {}  # member_id: Workflow of the delegate's own chat
    async def system_message(self, msgs_in_system=None, response_instruction='', msgs_in_system_len=0):
        builtin_blocks = {
            'char_name': self.name,
            'full_name': self.name,
            'response_type': 'response',
            'verb': '',
        }
        return await self.format_config_value('live.sys_msg', additional_blocks=builtin_blocks)

    def _live_config(self, model_obj):
        """Voice, delegation, backend model and api_key: the agent's model params,
        overridden by the Models page row (same precedence as run_model)."""
        model_key = (model_obj['provider'], model_obj['kind'], model_obj['_model_name'])
        return {**model_obj.get('model_params', {}), **system.manager.models.get(model_key, {})}

    def _delegation_config(self, cfg, system_msg):
        if cfg.get('delegation', 'Client') != 'Responses' or self._delegates():
            return {'type': 'client'}
        backend = cfg.get('backend_model', '')
        if not backend:
            raise ValueError('Responses delegation requires a backend model.')
        return {
            'type': 'responses',
            'responses': {
                'model': convert_model_json_to_obj(backend)['_model_name'],
                'instructions': system_msg or '',
            },
        }

    async def session_params(self):
        """Everything needed to start, accept or attach a session for this agent."""
        model_obj = convert_model_json_to_obj(self.config.get(self.model_config_key))
        cfg = self._live_config(model_obj)
        system_msg = await self.system_message()
        self._backend_model = (cfg.get('backend_model')
                               or system.manager.config.get('system.default_chat_model', ''))
        return {
            'api_key': cfg.get('api_key'),
            'model_name': model_obj['_model_name'],
            'voice': cfg.get('voice', 'marin'),
            'instructions': system_msg or '',
            'delegation': self._delegation_config(cfg, system_msg),
        }

    async def receive(self):
        client = self.workflow.live_clients[self.member_id]
        params = await self.session_params()
        session_id, client.pending_session_id = client.pending_session_id, None
        await client.start(session_id=session_id, **params)
        self._row = {'role': None, 'id': None, 'text': ''}
        self._pcm = bytearray()
        reported = set()
        try:
            while True:
                if self.workflow.stop_requested:
                    # self.workflow.stop_requested = False
                    break
                run = system.manager.runs.runs.get(self.workflow.context_id)
                pending = run.pending_confirms if run else {}
                for key in pending.keys() - reported:
                    await client.session.append_thinking(
                        f'Background work is waiting for the user to approve this in the app: {pending[key][1]}')
                reported = set(pending)
                try:
                    tag, payload = await asyncio.wait_for(client.events.get(), timeout=0.5)
                except asyncio.TimeoutError:
                    continue
                if tag == 'transcript':
                    self._append('assistant', payload)
                elif tag == 'user_transcript':
                    self._append('user', payload)
                elif tag == 'audio':
                    self._pcm.extend(payload)
                    client.play(payload)
                elif tag == 'delegation':
                    task = asyncio.create_task(self._delegate(client, payload))
                    self._delegations.add(task)
                    task.add_done_callback(self._delegations.discard)
                    task.add_done_callback(self._report_task)
                elif tag == 'error':
                    print(f'GPT-Live error: {payload}')
                elif tag == 'closed':
                    break
        finally:
            await client.stop()
            self._flush_audio()
            delegations = list(self._delegations)
            if self.workflow.stop_requested:
                for task in delegations:
                    task.cancel()
            await asyncio.gather(*delegations, return_exceptions=True)
            for member in self._delegates():
                if member.turn_output is None:
                    self.workflow.ensure_context()
                    self.workflow.message_history.add('hidden', '', member_id=member.full_member_id())
        return
        yield  # pragma: no cover  (marks this an async generator)

    def _append(self, role, delta):
        """Grow the current row for ``role``; start a new row when the speaker changes."""
        member_id = self.full_member_id()
        chat_widget = self.workflow.chat_widget
        row = self._row
        if row['role'] != role:
            if row['role'] == 'assistant':
                self._flush_audio()
            msg = self.workflow.save_message(role, delta, member_id)
            self._row = {'role': role, 'id': getattr(msg, 'id', None), 'text': delta}
            if chat_widget:
                chat_widget.message_collection.last_member_bubbles.pop((role, member_id), None)
        else:
            row['text'] += delta
            if row['id'] is not None:
                self.workflow.update_message(row['id'], row['text'])
        if chat_widget:
            chat_widget.new_sentence(role, member_id, delta)

    def _flush_audio(self):
        if not self._pcm:
            return
        from plugins.workflows.utils.live import AudioHandler
        base = os.path.join(get_application_path(), 'audio')
        os.makedirs(base, exist_ok=True)
        path = os.path.join(base, f'live_{uuid.uuid4().hex}.wav')
        AudioHandler.write_wav(path, bytes(self._pcm))
        self._pcm = bytearray()
        self.save_output('audio', json.dumps({'filepath': path}))

    def _delegates(self):
        """The members wired to this agent's `DELEGATE OUT`, or to that of
        a workflow it is nested in."""
        delegates = []
        member = self
        while member.workflow is not None:
            delegates += [
                member.workflow.members[input_info['target_member_id']]
                for input_info in member.workflow.delegate_inputs()
                if input_info['source_member_id'] == member.member_id
            ]
            member = member.workflow
        return delegates

    def _delegate_prompt(self, member):
        """The conversation since the member's last delegation, as its next prompt."""
        transcript = [
            msg for msg in self.workflow.message_history.messages
            if msg.member_id == self.full_member_id()
            and msg.role in ('user', 'assistant')
            and msg.id > self._delegated_upto.get(member.member_id, 0)
        ]
        if transcript:
            self._delegated_upto[member.member_id] = transcript[-1].id
        instructions = self.config.get('live.delegate_prompt', DELEGATE_PROMPT)
        return instructions + '\n\n' + '\n'.join(f'{msg.role}: {msg.content}' for msg in transcript)

    def _delegate_chat(self, member):
        """The delegate's own chat for this conversation, made on first use."""
        chat = self._delegate_chats.get(member.member_id)
        if chat is None:
            from plugins.workflows.members.workflow import Workflow
            chat = Workflow(main=system.manager._main_gui, config=copy.deepcopy(member.config), kind='CHAT',
                            chat_title=member.config.get('name', 'Background agent'))
            sql.execute("UPDATE contexts SET metadata = json_set(metadata, '$.delegated_from', ?) WHERE id = ?",
                        (self.workflow.context_id, chat.ensure_context()))
            self._delegate_chats[member.member_id] = chat
        return chat

    async def _run_delegate(self, client, member, delegation_id):
        """Run a delegate in its own chat over the conversation and speak its
        reply, giving the agent its messages as they are saved. A delegate
        that is still working takes the new conversation into its turn."""
        prompt = self._delegate_prompt(member)
        chat = self._delegate_chat(member)
        if await system.manager.runs.queue_message(chat.context_id, prompt):
            return
        async with self._delegate_locks.setdefault(member.member_id, asyncio.Lock()):
            first = next(iter(chat.members.values()))
            last_msg_id = sent_id = chat.save_message(
                'user', prompt, first.member_id if first.config.get('_TYPE') == 'user' else None).id
            roles = {r.strip() for r in self.config.get('live.delegate_roles', DELEGATE_ROLES).split(',')}

            async def forward():
                nonlocal sent_id
                for msg in chat.message_history.messages:
                    if msg.id <= sent_id:
                        continue
                    sent_id = msg.id
                    if msg.role in roles:
                        await client.append_thinking(f'{msg.role}: {msg.content[:2000]}', delegation_id)

            async def poll():
                while True:
                    await forward()
                    await asyncio.sleep(0.5)

            poller = asyncio.create_task(poll())
            try:
                await system.manager.runs.start(chat)
            except Exception as e:
                await client.append_commentary(f'The delegate failed: {e}', delegation_id)
                raise
            finally:
                poller.cancel()
            await forward()
        reply = next((
            msg.content for msg in reversed(chat.message_history.messages)
            if msg.id > last_msg_id and msg.role == 'assistant'
        ), '')
        if reply.strip():
            await client.append_commentary(reply, delegation_id)

    async def _delegate(self, client, delegation_id):
        """Client delegation: run the wired delegates, or else the backend
        model, over the transcript and speak the result."""
        delegates = self._delegates()
        print(f'GPT-Live delegating {delegation_id} to {[m.member_id for m in delegates] or "the backend model"}')
        if delegates:
            await asyncio.gather(*(
                self._run_delegate(client, member, delegation_id)
                for member in delegates
            ))
            return
        if not self._backend_model:
            return
        messages = await self.get_messages()
        system_msg = await self.system_message()
        if system_msg != '':
            messages.insert(0, {'role': 'system', 'content': system_msg})
        text = ''
        async for key, chunk in self.stream(model=convert_model_json_to_obj(self._backend_model), messages=messages):
            if key not in ('tools', 'usage'):
                text += chunk or ''
        if text.strip():
            await client.append_commentary(text, delegation_id)

    @staticmethod
    def _report_task(task):
        """Background task errors are otherwise only reported at garbage collection."""
        if not task.cancelled() and task.exception() is not None:
            task.print_stack()
