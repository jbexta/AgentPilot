
import json
import os
import time
import traceback
from abc import abstractmethod
from fnmatch import fnmatch
from typing import Any, AsyncIterable, Dict, List, Optional

import asyncio

# from plugins.realtimeai.modules.client import RealtimeAIClientWrapper

from gui import system as gui_system  # todo rename, naming conflict

from utils import sql
from utils.filesystem import get_application_path
from utils.helpers import convert_model_json_to_obj
from utils.media import AUDIO_EXTS, VIDEO_EXTS

UNLIMITED = 8.0  # a speed of this many agents running at once isn't slowed


class Member:
    default_role = 'block'
    allow_async = True
    allow_condition = False
    self_paced = False  # applies the task's `Speed` itself

    def __init__(self, **kwargs):
        self.main = kwargs.get('main')
        self.workflow = kwargs.get('workflow', None)
        self.config: Dict[str, Any] = kwargs.get('config', {})

        self.member_id: str = kwargs.get('member_id', '1')
        self.loc_x: int = kwargs.get('loc_x', 0)
        self.loc_y: int = kwargs.get('loc_y', 0)
        self.inputs: List[str] = kwargs.get('inputs', [])

        self.last_output: Optional[str] = None
        self.turn_output: Optional[str] = None
        # self.condition_passed: bool = True

        self.receivable_function = getattr(self, 'receive', None)
        self.run_started: Optional[float] = None

    def load(self):
        pass

    def speed(self) -> float:
        """The agent-seconds per second the member's chat may use: the
        workflow's `Speed` when it's on, else the auto speed keeping the
        member's agent within its plan limits."""
        override = self.workflow.speed_override()
        if override is not None:
            return UNLIMITED if override >= 1 else max(override, 0.01)
        pacer = gui_system.manager.daemons.running_daemons.get('usage_pacer')
        return pacer.speeds.get(getattr(self, 'agent_name', None), UNLIMITED) if pacer else UNLIMITED

    # def available_blocks(self):
    #     from gui import system as gui_system
    #     all_blocks = system.manager.blocks.to_dict()
    #
    #     if self.workflow:
    #         members = self.workflow.members
    #         member_names = {m_id: member.config.get('info.name', 'Assistant') for m_id, member in members.items()}
    #         member_placeholders = {
    #             m_id: member.config.get('group.output_placeholder', f'{member_names[m_id]}_{str(m_id)}')
    #             for m_id, member in members.items()}
    #         member_last_outputs = {member.member_id: member.last_output for k, member in self.workflow.members.items()
    #                                if member.last_output != ''}
    #         member_blocks = {member_placeholders[k]: v for k, v in member_last_outputs.items() if v is not None}
    #
    #         all_blocks.update(member_blocks)
    #         all_blocks.update(self.workflow.params)  # these can overwrite base blocks
    #
    #     return all_blocks

    def loop_count(self):
        """How many times the innermost loop the member is in has gone round
        this turn, 0 when it's in none."""
        root = self.workflow.message_history.workflow
        top_id = self.full_member_id().split('.')[0]
        loops = []
        for inp in root.config.get('inputs', []):
            key = (inp['source_member_id'], inp['target_member_id'])
            if inp['config'].get('looper', False) and top_id in (members := root.loop_members(*key)):
                loops.append((len(members), root.message_history.loop_counts.get(key, 0)))
        return min(loops)[1] if loops else 0

    async def format_config_value(self, key, default='',
                                   additional_blocks=None):
        """Get a config value, applying Jinja2 rendering."""
        value = self.config.get(key, default)
        if value:
            value = await gui_system.manager.blocks.format_string(
                value,
                ref_workflow=self.workflow,
                additional_blocks={'loop_count': self.loop_count(), **(additional_blocks or {})},
            )
        return value

    async def _format_dict(self, d, additional_blocks=None):
        """Format all _format_block_keys in a dict, returning a clean copy."""
        additional_blocks = {'loop_count': self.loop_count(), **(additional_blocks or {})}
        format_keys = d.get('_format_block_keys', [])
        result = {k: v for k, v in d.items()
                  if k != '_format_block_keys'}
        for key in format_keys:
            if isinstance(key, str):
                value = result.get(key, '')
                if value:
                    result[key] = (
                        await gui_system.manager.blocks.format_string(
                            value,
                            ref_workflow=self.workflow,
                            additional_blocks=additional_blocks,
                        ))
            elif isinstance(key, list) and len(key) > 1:
                target = result
                for part in key[:-1]:
                    if part not in target \
                            or not isinstance(target[part], dict):
                        target = None
                        break
                    target[part] = dict(target[part])
                    target = target[part]
                if target is not None:
                    final_key = key[-1]
                    value = target.get(final_key, '')
                    if value:
                        target[final_key] = (
                            await gui_system.manager.blocks
                            .format_string(
                                value,
                                ref_workflow=self.workflow,
                                additional_blocks=additional_blocks,
                            ))
        return result

    async def get_computed_config(self, additional_blocks=None):
        """Return a copy of the config with all format_blocks fields rendered."""
        return await self._format_dict(self.config, additional_blocks)

    async def get_content(self, run_sub_blocks=True):
        if run_sub_blocks:
            content = await self.format_config_value('data')
        else:
            content = self.config.get('data', '')
        return content

    def full_member_id(self):
        parent = self.workflow
        if getattr(parent, '_parent_workflow', None) is None:
            return str(self.member_id)
        ids = [str(self.member_id)]
        while parent._parent_workflow is not None:
            ids.append(str(parent.member_id))
            parent = parent._parent_workflow
        return '.'.join(reversed(ids))

    def _streams_to_chat(self):
        """Stream either the original members or the top-level outputs, never both."""
        if self.workflow is None:
            return False
        root = self.workflow.message_history.workflow
        if root.config.get('options', {}).get('show_nested_bubbles'):
            return self.config.get('_TYPE') != 'workflow'
        return self.workflow is root

    def save_output(self, role, content, log=None):
        """Save a message of the member, logging its context, type and the
        seconds since it started running. A logged model's api_key is
        removed."""
        log = dict(log or {})
        model = log.get('model')
        if model:
            params = model.get('model_params', {})
            log['model'] = {**model, 'model_params': {k: v for k, v in params.items() if k != 'api_key'}}
        self.workflow.ensure_context()
        full_member_id = self.full_member_id()
        base = {
            'context_id': self.workflow.context_id,
            'member_id': full_member_id,
            'member_type': self.config.get('_TYPE', 'agent'),
        }
        if self.run_started is not None:
            base['duration'] = round(time.monotonic() - self.run_started, 3)
        return self.workflow.save_message(role, content, full_member_id, {**base, **log})

    async def run(self):
        """The entry response method for the member."""
        if self.receivable_function:
            self.run_started = time.monotonic()
            run_manager = gui_system.manager.runs if self._streams_to_chat() else None
            if run_manager is not None:
                member_id = self.full_member_id()
            try:
                async for key, chunk in self.receivable_function():
                    if self.workflow and self.workflow.stop_requested:
                        break
                    yield key, chunk
                    if run_manager is not None:
                        run_manager.on_chunk(self.workflow.context_id, key, member_id, chunk)
            except Exception as e:
                if self.workflow and self.workflow.stop_requested:
                    return
                if self.workflow and not getattr(e, 'saved_to_chat', False):
                    self.save_output('error', str(e) or type(e).__name__,
                                      {'traceback': traceback.format_exc()})
                    e.saved_to_chat = True
                raise
            finally:
                if run_manager is not None:
                    run_manager.clear_tail(self.workflow.context_id, member_id)


class LlmMember(Member):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.model_config_key: str = kwargs.get('model_config_key', '')
        self.tools_config_key: str = 'tools.data'

        self.tools = []
        self.ui_refs = []
        # self.load()
        self.receivable_function = self.receive

    # class MemberRealtimeClient:
    #     """
    #     A class to handle the realtime client for the member.
    #     Initializes the realtime client instance.
    #     """
    #     def __init__(self, member, model_obj):
    #         self.member = member
    #         self.model = model_obj
    #         self.audio_handler = AudioHandler()
    #         self.output_audio_queue = asyncio.Queue()
    #         self.client = RealtimeClient(
    #             # on_text_delta=lambda text: print(f"\nAssistant: {text}", end="", flush=True),
    #             on_audio_delta=lambda audio: self.on_audio_delta(audio),  # self.audio_handler.play_audio(audio),
    #             # on_input_transcript=lambda transcript: self.on_input_transcript(transcript),
    #             # on_output_transcript=lambda transcript: print(f"{transcript}", end="", flush=True),
    #             on_interrupt=lambda: self.audio_handler.stop_playback_immediately(),
    #             turn_detection_mode=TurnDetectionMode.SERVER_VAD,
    #             # tools=tools,
    #         )
    #
    #     def load(self):
    #         from gui import system as gui_system
    #         model_params = system.manager.providers.get_model_parameters(self.model)
    #         api_key = model_params.get('api_key', None)
    #         voice = None
    #         temperature = None
    #         turn_detection_mode = None
    #         instructions = None
    #         self.client.api_key = api_key
    #
    #     # def on_text_delta(self, text):
    #     #     print(f"\nAssistant: {text}", end="", flush=True)
    #
    #     # def on_input_transcript(self, transcript):
    #     #     print(f"\nYou said: {transcript}\nAssistant: ", end="", flush=True)
    #
    #     # def on_output_transcript(self, transcript):
    #     #     print(f"{transcript}", end="", flush=True)
    #
    #     def on_audio_delta(self, audio):
    #         self.output_audio_queue.put_nowait(audio)
    #         self.audio_handler.play_audio(audio)
    #
    #     async def stream_realtime(self, model, messages):
    #         try:
    #             await self.client.connect()
    #             asyncio.create_task(self.client.handle_messages())
    #
    #             # Create a queue to store incoming text deltas
    #             output_transcript_queue = asyncio.Queue()
    #             self.output_audio_queue = asyncio.Queue()  # clear queue
    #
    #             self.client.on_output_transcript = lambda text: output_transcript_queue.put_nowait(text)
    #             # self.client.on_audio_delta = lambda audio: output_audio_queue.put_nowait(audio)
    #             # Send the message to the realtime client
    #             await self.client.send_text('who are you')
    #
    #             responding = True
    #             while responding or not output_transcript_queue.empty():
    #                 try:
    #                     # Wait for text deltas with a timeout
    #                     text = await asyncio.wait_for(output_transcript_queue.get(), timeout=1.0)
    #                     yield self.member.default_role(), text
    #                 except asyncio.TimeoutError:
    #                     responding = False
    #
    #             all_audio_bytes = []
    #             while not self.output_audio_queue.empty():
    #                 audio_bytes = await self.output_audio_queue.get()
    #                 all_audio_bytes.append(audio_bytes)
    #
    #             # Combine all audio bytes
    #             all_audio = b''.join(all_audio_bytes)
    #
    #             # Write audio to WAV file
    #             with wave.open('/home/jb/Documents/output.wav', 'wb') as wav_file:
    #                 # Set parameters (adjust these based on your audio format)
    #                 n_channels = 1
    #                 sample_width = 2  # Assuming 16-bit audio
    #                 frame_rate = 24000  # Adjust this to match your audio's sample rate
    #                 n_frames = len(all_audio) // (n_channels * sample_width)
    #                 comp_type = 'NONE'
    #                 comp_name = 'not compressed'
    #
    #                 wav_file.setparams((n_channels, sample_width, frame_rate, n_frames, comp_type, comp_name))
    #                 wav_file.writeframes(all_audio)
    #
    #             base64_audio = base64.b64encode(all_audio).decode('utf-8')
    #             # # write audio to file
    #             # with open('/home/jb/Documents/output.wav', 'wb') as f:
    #             #     for audio in all_audio_bytes:
    #             #         f.write(audio)
    #             #     f.flush()
    #             # all_audio = b''.join(all_audio_bytes)
    #             # str_all_audio = all_audio.decode('utf-8')
    #             yield 'audio', base64_audio
    #
    #         except Exception as e:
    #             raise e
    #
    # # class MemberRealtimeClient:
    # #     """
    # #     A class to handle the realtime client for the member.
    # #     Initializes the realtime client instance.
    # #     """
    # #     def __init__(self, member, model_obj):
    # #         self.member = member
    # #         self.model = model_obj
    # #         self.audio_handler = AudioHandler()
    # #         self.output_audio_queue = asyncio.Queue()
    # #         self.client = RealtimeClient(
    # #             # on_text_delta=lambda text: print(f"\nAssistant: {text}", end="", flush=True),
    # #             on_audio_delta=lambda audio: self.on_audio_delta(audio),  # self.audio_handler.play_audio(audio),
    # #             # on_input_transcript=lambda transcript: self.on_input_transcript(transcript),
    # #             # on_output_transcript=lambda transcript: print(f"{transcript}", end="", flush=True),
    # #             on_interrupt=lambda: self.audio_handler.stop_playback_immediately(),
    # #             turn_detection_mode=TurnDetectionMode.SERVER_VAD,
    # #             # tools=tools,
    # #         )
    # #
    # #     def load(self):
    # #         from gui import system as gui_system
    # #         model_params = system.manager.providers.get_model_parameters(self.model)
    # #         api_key = model_params.get('api_key', None)
    # #         voice = None
    # #         temperature = None
    # #         turn_detection_mode = None
    # #         instructions = None
    # #         self.client.api_key = api_key
    # #
    # #     # def on_text_delta(self, text):
    # #     #     print(f"\nAssistant: {text}", end="", flush=True)
    # #
    # #     # def on_input_transcript(self, transcript):
    # #     #     print(f"\nYou said: {transcript}\nAssistant: ", end="", flush=True)
    # #
    # #     # def on_output_transcript(self, transcript):
    # #     #     print(f"{transcript}", end="", flush=True)
    # #
    # #     def on_audio_delta(self, audio):
    # #         self.output_audio_queue.put_nowait(audio)
    # #         self.audio_handler.play_audio(audio)
    # #
    # #     async def stream_realtime(self, model, messages):
    # #         try:
    # #             await self.client.connect()
    # #             asyncio.create_task(self.client.handle_messages())
    # #
    # #             # Create a queue to store incoming text deltas
    # #             output_transcript_queue = asyncio.Queue()
    # #             self.output_audio_queue = asyncio.Queue()  # clear queue
    # #
    # #             self.client.on_output_transcript = lambda text: output_transcript_queue.put_nowait(text)
    # #             # self.client.on_audio_delta = lambda audio: output_audio_queue.put_nowait(audio)
    # #             # Send the message to the realtime client
    # #             await self.client.send_text('who are you')
    # #
    # #             responding = True
    # #             while responding or not output_transcript_queue.empty():
    # #                 try:
    # #                     # Wait for text deltas with a timeout
    # #                     text = await asyncio.wait_for(output_transcript_queue.get(), timeout=1.0)
    # #                     yield self.member.default_role(), text
    # #                 except asyncio.TimeoutError:
    # #                     responding = False
    # #
    # #             all_audio_bytes = []
    # #             while not self.output_audio_queue.empty():
    # #                 audio_bytes = await self.output_audio_queue.get()
    # #                 all_audio_bytes.append(audio_bytes)
    # #
    # #             # Combine all audio bytes
    # #             all_audio = b''.join(all_audio_bytes)
    # #
    # #             # Write audio to WAV file
    # #             with wave.open('/home/jb/Documents/output.wav', 'wb') as wav_file:
    # #                 # Set parameters (adjust these based on your audio format)
    # #                 n_channels = 1
    # #                 sample_width = 2  # Assuming 16-bit audio
    # #                 frame_rate = 24000  # Adjust this to match your audio's sample rate
    # #                 n_frames = len(all_audio) // (n_channels * sample_width)
    # #                 comp_type = 'NONE'
    # #                 comp_name = 'not compressed'
    # #
    # #                 wav_file.setparams((n_channels, sample_width, frame_rate, n_frames, comp_type, comp_name))
    # #                 wav_file.writeframes(all_audio)
    # #
    # #             base64_audio = base64.b64encode(all_audio).decode('utf-8')
    # #             # # write audio to file
    # #             # with open('/home/jb/Documents/output.wav', 'wb') as f:
    # #             #     for audio in all_audio_bytes:
    # #             #         f.write(audio)
    # #             #     f.flush()
    # #             # all_audio = b''.join(all_audio_bytes)
    # #             # str_all_audio = all_audio.decode('utf-8')
    # #             yield 'audio', base64_audio
    # #
    # #         except Exception as e:
    # #             raise e

    def load(self):
        self.load_tools()

    def load_tools(self):
        self.tools = gui_system.manager.tools.build_tools(self.config.get(self.tools_config_key, []), self)

    @abstractmethod
    async def system_message(self, msgs_in_system=None, response_instruction='', msgs_in_system_len=0):
        return ''

    # def default_role(self):  # todo clean
    #     return self.config.get(self.default_role_key, 'assistant')

    @abstractmethod
    async def get_messages(self):  # todo
        return self.workflow.message_history.get_llm_messages(calling_member_id=self.full_member_id())

    async def receive(self):
        model_json = self.config.get(self.model_config_key, gui_system.manager.config.get('system.default_chat_model', 'mistral/mistral-large-latest'))
        model_obj = convert_model_json_to_obj(model_json)
        structured_data = model_obj.get('model_params', {}).get('structure.data', [])

        if self.config.get('computer_use.enabled', False):
            if not getattr(self, '_computer_use_browser', None):
                from plugins.computer_use.utils.desktop import (
                    ComputerUseDesktop,
                )
                grace = self.config.get(
                    'computer_use.grace_period', 3.0
                )
                self._computer_use_browser = ComputerUseDesktop(
                    grace_period=grace,
                )
                await self._computer_use_browser.launch()

        while True:
            messages = await self.get_messages()
            system_msg = await self.system_message()

            if system_msg != '':
                messages.insert(0, {'role': 'system', 'content': system_msg})
            if len(structured_data) > 0:
                stream = self.stream_structured_output(model=model_obj, messages=messages)
            else:
                stream = self.stream(model=model_obj, messages=messages)

            role_responses = {}
            usage = None
            async for key, chunk in stream:
                if key == 'usage':
                    usage = chunk
                    continue
                if key not in role_responses:
                    role_responses[key] = ''
                if key == 'tools':
                    tool_list = chunk
                    role_responses['tools'] = tool_list
                else:
                    chunk = chunk or ''
                    role_responses[key] += chunk
                    yield key, chunk

            logging_obj = {
                'model': model_obj,
                'messages': messages,
                'role_responses': role_responses,
                'usage': usage,  # popped once logged, to count it once
            }

            for key, response in role_responses.items():
                if key != 'tools' and response != '':
                    self.save_output(key, response, logging_obj)
                    logging_obj.pop('usage', None)

            tool_calls = role_responses.get('tools', [])
            if not tool_calls:
                return
            await self.run_tool_calls(tool_calls, logging_obj)
            if self.workflow.stop_requested:
                return

    async def run_tool_calls(self, tool_calls, logging_obj):
        """Save each tool call with its result, in order. Once a stop is
        requested the remaining calls get a cancelled result, so every call
        in the history keeps a matching result."""
        for tool in tool_calls:
            tool_args_json = tool['function']['arguments']
            # tool_name = tool_name.replace('_', ' ').capitalize()
            tool_def = next((t for t in self.tools if t['name'] == tool['function']['name']), None)
            tool_ref = tool_def['ref'] if tool_def else {}
            msg_content = json.dumps({  #!toolcall!#
                **tool_ref,
                'tool_call_id': tool['id'], # str(uuid.uuid4()),  #
                'name': tool['function']['name'],
                'args': tool_args_json,
                'text': tool['function']['name'].replace('_', ' ').capitalize(),
            })
            self.save_output('tool', msg_content, logging_obj)
            logging_obj.pop('usage', None)
            self.refresh_display()

            if self.workflow.stop_requested:
                result = {'output': 'Cancelled by the user', 'status': 'error'}
            else:
                result = await self.run_tool_call(tool, tool_def)
            result.update(tool_ref, tool_call_id=tool['id'])
            self.save_output('result', json.dumps(result))
            self.refresh_display()

    async def run_tool_call(self, tool, tool_def):
        """Run a tool call, first awaiting the user's approval if the tool
        requires confirmation. Returns the result dict."""
        if not tool_def:
            return {'output': f"Unknown tool {tool['function']['name']!r}", 'status': 'error'}
        try:
            args = json.loads(tool['function']['arguments'] or '{}')
        except json.JSONDecodeError as e:
            return {'output': f'Invalid tool arguments: {e}', 'status': 'error'}

        if tool_def['confirm']:
            approved, reason = await gui_system.manager.runs.confirm(
                self.workflow.context_id, tool['id'], label=tool_def['name'])
            if not approved:
                return {'output': reason, 'status': 'error'}

        output, is_error = await tool_def['handler'](args)
        return {'output': output, 'status': 'error' if is_error else 'success'}

    def refresh_display(self):
        chat_widget = self.workflow.chat_widget
        if chat_widget:
            chat_widget.message_collection.refresh(block_autorun=True)

    async def stream(self, model, messages):
        tools = self.get_function_call_tools()

        xml_tag_roles = model.get('model_params', {}).get('xml_roles.data', [])
        xml_tag_roles = {tag_dict['xml_tag']: tag_dict['map_to_role'] for tag_dict in xml_tag_roles}
        # default_role = self.config.get(self.default_role_key, 'assistant')
        processor = CharProcessor(tag_roles=xml_tag_roles, default_role=self.default_role)

        stream = await gui_system.manager.models.run_model(
            model_obj=model,
            messages=messages,
            tools=tools
        )
        collected_tools = []
        last_resp = stream

        is_aiter = isinstance(stream, AsyncIterable)
        if is_aiter:
            async for resp in stream:
                last_resp = resp  # LiteLLM sets its hidden usage, also after yielding it
                delta = resp.choices[0].get('delta', {})
                if not delta:
                    continue
                content = delta.get('content', None) or ''
                tool_calls = delta.get('tool_calls', None)
                if tool_calls:
                    tool_chunks = delta.tool_calls
                    for t_chunk in tool_chunks:
                        if len(collected_tools) <= t_chunk.index:
                            collected_tools.append({"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                        tc = collected_tools[t_chunk.index]

                        if t_chunk.id:
                            tc["id"] += t_chunk.id
                        if t_chunk.function.name:
                            tc["function"]["name"] += t_chunk.function.name
                        if t_chunk.function.arguments:
                            tc["function"]["arguments"] += t_chunk.function.arguments

                if content != '':
                    async for role, content in processor.process_chunk(content):
                        yield role, content
            async for role, content in processor.process_chunk(None):
                yield role, content  # todo to get last char
        else:  # this is used when falling back to non-streaming response, patch for openai
            message = stream.choices[0].message.content
            yield 'text', message

        usage = getattr(last_resp, 'usage', None) or getattr(last_resp, '_hidden_params', {}).get('usage')
        if usage:
            from litellm import cost_per_token
            tokens = {k: getattr(usage, k, 0) or 0 for k in ('prompt_tokens', 'completion_tokens', 'total_tokens')}
            try:
                tokens['cost_usd'] = sum(cost_per_token(
                    model=model['_model_name'], prompt_tokens=tokens['prompt_tokens'],
                    completion_tokens=tokens['completion_tokens']))
            except Exception:  # no prices for the model
                pass
            yield 'usage', tokens

        if len(collected_tools) > 0:
            if self.config.get('computer_use.enabled', False):
                computer_tools = [
                    t for t in collected_tools
                    if t.get('function', {}).get('name') == 'computer'
                ]
                regular_tools = [
                    t for t in collected_tools
                    if t.get('function', {}).get('name') != 'computer'
                ]
                if computer_tools:
                    async for role, chunk in self._handle_computer_use(
                        model, messages, computer_tools, tools
                    ):
                        yield role, chunk
                if regular_tools:
                    yield 'tools', regular_tools
            else:
                yield 'tools', collected_tools

    async def _handle_computer_use(
        self, model, messages, computer_tool_calls, all_tools
    ):
        """Execute computer use actions inline and continue the loop."""
        browser = self._computer_use_browser
        max_iter = self.config.get('computer_use.max_iterations', 50)

        from plugins.computer_use.widgets.overlay import (
            ComputerUseOverlay,
        )
        overlay = ComputerUseOverlay()
        browser.overlay = overlay
        overlay.show_overlay()
        browser.start_esc_listener()

        try:
            async for key, chunk in self._computer_use_loop(
                browser, model, messages, computer_tool_calls,
                all_tools, max_iter,
            ):
                yield key, chunk
        finally:
            browser.stop_esc_listener()
            overlay.hide_overlay()
            overlay.deleteLater()
            browser.overlay = None

    async def _computer_use_loop(
        self, browser, model, messages, computer_tool_calls,
        all_tools, max_iter,
    ):
        """Inner computer use loop, separated for try/finally in caller."""
        iteration = 0

        while computer_tool_calls and iteration < max_iter:
            iteration += 1

            for tool_call in computer_tool_calls:
                action = json.loads(
                    tool_call['function']['arguments']
                )
                yield 'computer_action', json.dumps(action)

                if self.workflow and self.workflow.stop_requested:
                    browser.cancelled = True
                    return

                screenshot_b64 = await browser.execute_action(action)

                if browser.cancelled:
                    return

                messages.append({
                    'role': 'assistant',
                    'tool_calls': [{
                        'id': tool_call['id'],
                        'type': 'function',
                        'function': {
                            'name': 'computer',
                            'arguments': json.dumps(action),
                        },
                    }],
                })
                messages.append({
                    'role': 'tool',
                    'tool_call_id': tool_call['id'],
                    'content': [{
                        'type': 'image_url',
                        'image_url': {
                            'url': (
                                f'data:image/png;base64,'
                                f'{screenshot_b64}'
                            ),
                        },
                    }],
                })

            if self.workflow and self.workflow.stop_requested:
                return

            stream = await gui_system.manager.models.run_model(
                model_obj=model,
                messages=messages,
                tools=all_tools,
            )
            collected_tools = []
            accumulated_text = ''
            is_aiter = isinstance(stream, AsyncIterable)
            if is_aiter:
                async for resp in stream:
                    delta = resp.choices[0].get('delta', {})
                    if not delta:
                        continue
                    content = delta.get('content', None) or ''
                    tool_calls = delta.get('tool_calls', None)
                    if tool_calls:
                        for t_chunk in delta.tool_calls:
                            if len(collected_tools) <= t_chunk.index:
                                collected_tools.append({
                                    "id": "",
                                    "type": "function",
                                    "function": {
                                        "name": "",
                                        "arguments": "",
                                    },
                                })
                            tc = collected_tools[t_chunk.index]
                            if t_chunk.id:
                                tc["id"] += t_chunk.id
                            if t_chunk.function.name:
                                tc["function"]["name"] += (
                                    t_chunk.function.name
                                )
                            if t_chunk.function.arguments:
                                tc["function"]["arguments"] += (
                                    t_chunk.function.arguments
                                )
                    if content != '':
                        accumulated_text += content
            else:
                message = stream.choices[0].message.content
                if message:
                    accumulated_text += message

            computer_tool_calls = [
                t for t in collected_tools
                if t.get('function', {}).get('name') == 'computer'
            ]
            regular_tools = [
                t for t in collected_tools
                if t.get('function', {}).get('name') != 'computer'
            ]
            if regular_tools:
                yield 'tools', regular_tools

        if accumulated_text:
            yield 'text', accumulated_text

    async def stream_structured_output(self, model, messages):
        tools = self.get_function_call_tools()
        provider = gui_system.manager.providers.get(model['provider'])
        if not provider:
            raise ValueError(f"Provider '{model['provider']}' not found.")
        resp = await provider.get_structured_output(
            model_obj=model,
            messages=messages,
            tools=tools,
        )
        yield 'STRUCT', str(resp)
        # return resp

    def get_function_call_tools(self):
        formatted_tools = [{
            'type': 'function',
            'function': {
                'name': t['name'],
                'description': t['description'],
                'parameters': t['schema'],
            }
        } for t in self.tools]
            # elif tool_type.startswith('computer_'):
            #     screen_width, screen_height = pyautogui.size()
            #     formatted_tools.append(
            #         {
            #             'type': tool_type,
            #             'function': {
            #                 'name': 'computer',
            #                 'parameters': {
            #                     'display_height_px': screen_height,
            #                     'display_width_px': screen_width,
            #                     'display_number': 1,
            #                 }
            #             }
            #         }
            #     )

            # formatted_tools.append(
            #     {
            #         'type': 'function',
            #         'function': {
            #             'name': convert_to_safe_case(tool_name),
            #             'description': tool_config.get('description', ''),
            #             'parameters': transformed_parameters
            #         }
            #     }
            # )

        if self.config.get('computer_use.enabled', False):
            screen_width = self._computer_use_browser.target_w
            screen_height = self._computer_use_browser.target_h
            formatted_tools.append({
                'type': 'function',
                'function': {
                    'name': 'computer',
                    'description': (
                        f'Control a desktop computer. The screen is '
                        f'{screen_width}x{screen_height} pixels. '
                        f'Coordinates in actions must be within this '
                        f'range. After each action a screenshot is '
                        f'returned. When the task is complete, respond '
                        f'with text instead of calling this tool.'
                    ),
                    'parameters': {
                        'type': 'object',
                        'properties': {
                            'action': {
                                'type': 'string',
                                'enum': [
                                    'left_click', 'right_click',
                                    'middle_click', 'double_click',
                                    'triple_click', 'type', 'key',
                                    'scroll', 'mouse_move', 'drag',
                                    'screenshot', 'cursor_position',
                                ],
                                'description': (
                                    'The action to perform.'
                                ),
                            },
                            'coordinate': {
                                'type': 'array',
                                'items': {'type': 'integer'},
                                'minItems': 2,
                                'maxItems': 2,
                                'description': (
                                    '[x, y] pixel coordinate for '
                                    'click/scroll/move actions.'
                                ),
                            },
                            'text': {
                                'type': 'string',
                                'description': (
                                    'Text to type (for "type" action)'
                                    ' or key combo (for "key" action).'
                                ),
                            },
                            'direction': {
                                'type': 'string',
                                'enum': [
                                    'up', 'down', 'left', 'right',
                                ],
                                'description': (
                                    'Scroll direction (for "scroll").'
                                ),
                            },
                            'amount': {
                                'type': 'integer',
                                'description': (
                                    'Scroll amount (for "scroll").'
                                ),
                            },
                            'start_coordinate': {
                                'type': 'array',
                                'items': {'type': 'integer'},
                                'minItems': 2,
                                'maxItems': 2,
                                'description': (
                                    'Start [x, y] for drag action.'
                                ),
                            },
                            'end_coordinate': {
                                'type': 'array',
                                'items': {'type': 'integer'},
                                'minItems': 2,
                                'maxItems': 2,
                                'description': (
                                    'End [x, y] for drag action.'
                                ),
                            },
                        },
                        'required': ['action'],
                    },
                },
            })

        return formatted_tools


class Block(Member):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.receivable_function = self.receive


class CharProcessor:  # todo clean / rethink
    def __init__(self, tag_roles=None, default_role='assistant'):
        self.default_role = default_role
        self.tag_roles = tag_roles or {}
        self.tag_opened = False
        self.closing_tag_opened = False
        self.tag_name_buffer = ''
        self.closing_tag_name_buffer = ''
        self.text_buffer = ''
        self.active_tags = []  # = None
        self.active_tag = None
        self.active_tag_role = None
        self.tag_text_buffer = ''
        self.current_char = None

    def match_tag(self, tag):
        return next((role for pattern, role in self.tag_roles.items() if fnmatch(tag.lower(), pattern.lower().replace('%', '*'))), None)

    async def process_chunk(self, chunk):
        if chunk is None:
            async for item in self.process_char(None):  # todo hack to get last char
                yield item
            return

        for char in chunk:
            self.text_buffer += char
            async for item in self.process_char(char):
                yield item

    async def process_char(self, next_char):
        char = self.current_char
        self.current_char = next_char
        if not char:
            return

        if not self.active_tag:
            if char == '<':
                self.tag_opened = True
            elif char == '>' and self.tag_opened:
                self.tag_opened = False
                matched_role = self.match_tag(self.tag_name_buffer)
                if matched_role:
                    self.active_tag = self.tag_name_buffer
                    self.active_tag_role = matched_role
                else:
                    yield self.default_role, f'<{self.tag_name_buffer}>'
                self.tag_name_buffer = ''
            elif self.tag_opened:
                self.tag_name_buffer += char
                is_alnum = char.isalnum() or char in ['-', '_', ' ']
                if not is_alnum:
                    yield self.default_role, f'<{self.tag_name_buffer}'  # intentionally missing end bracket
                    self.tag_name_buffer = ''
                    self.tag_opened = False
            else:
                yield self.default_role, char

        elif self.active_tag:
            if next_char == '/' and char == '<':
                self.closing_tag_opened = True
            elif char == '>' and self.closing_tag_opened:
                self.closing_tag_opened = False
                self.closing_tag_name_buffer = self.closing_tag_name_buffer.strip('/')
                if self.closing_tag_name_buffer == self.active_tag:
                    self.active_tag = None
                    self.active_tag_role = None
                    # yield self.default_role, f'</{self.closing_tag_name_buffer}>'
                else:
                    yield self.active_tag_role, f'</{self.closing_tag_name_buffer}>'
                self.closing_tag_name_buffer = ''
            elif self.closing_tag_opened:
                if char == '/' and self.closing_tag_name_buffer == '':
                    return
                self.closing_tag_name_buffer += char
                is_alnum = char.isalnum() or char in ['-', '_']
                if not is_alnum:
                    yield self.active_tag_role, f'</{self.closing_tag_name_buffer}'  # intentionally missing end bracket
                    self.closing_tag_opened = False
                    self.closing_tag_name_buffer = ''

            else:
                yield self.active_tag_role, char

        if next_char is None:
            if self.tag_name_buffer != '':
                yield self.default_role, f'<{self.tag_name_buffer}'
            if self.closing_tag_name_buffer != '':
                yield self.active_tag_role, f'</{self.closing_tag_name_buffer}'
            return


async def download_url_to_file(url, base_dir=None, filename_without_ext=None):
    """Download *url* to a new local file and return its path, or None on failure."""
    import aiofiles
    import aiohttp

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url) as response:
                response.raise_for_status()
                content = await response.read()
    except Exception as e:
        print(f"Download error: {type(e).__name__}")
        return None

    remote_filename = os.path.basename(url.split('?')[0])
    remote_filename_without_ext, remote_fileext = os.path.splitext(remote_filename)

    if not filename_without_ext:
        filename_without_ext = remote_filename_without_ext or 'download'
    else:
        # Guard against callers accidentally passing a filename with extension.
        filename_without_ext = os.path.splitext(filename_without_ext)[0]
    if not base_dir:
        ext = remote_fileext.lower()
        if ext in VIDEO_EXTS:
            subdir = 'videos'
        elif ext in AUDIO_EXTS:
            subdir = 'music'
        else:
            subdir = 'images'
        base_dir = os.path.join(get_application_path(), subdir)
    os.makedirs(base_dir, exist_ok=True)

    local_path = os.path.join(
        base_dir, f"{filename_without_ext}{remote_fileext}")
    suffix = 1
    while os.path.exists(local_path):
        local_path = os.path.join(
            base_dir, f"{filename_without_ext}_{suffix}{remote_fileext}")
        suffix += 1

    async with aiofiles.open(local_path, 'wb') as f:
        await f.write(content)
    return local_path


class MediaMember(Member):
    """Base class for media members (Image, Video, Audio).

    Subclasses must define:
        default_role: str - 'image', 'video', or 'audio'
    """
    workflow_insert_mode = 'single'

    @property
    def INPUTS(self):
        return {
            'CONFIG': {
                'text': str,
            },
        }

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.receivable_function = self.receive

    async def receive(self):
        """The entry response method for the member."""
        yield self.default_role, await self._process_media()

    async def _process_media(self):
        """Shared media processing logic. Returns msg_content."""
        config = await self.get_computed_config()
        model_obj = None
        filepath = config.get('browse.path', None)

        if filepath:
            msg_json = {
                'filepath': filepath,
            }
        else:
            mode = config.get('mode', 'Model')

            if mode == 'Model':
                model_json = config.get('model', None)
                if not model_json:
                    raise ValueError("Model is required")
                model_obj = convert_model_json_to_obj(model_json)
                model_params = model_obj.get('model_params', None)

                if config.get('use_cache', False):
                    candidates = sql.get_results("""
                        SELECT json_extract(msg, '$.filepath'),
                               json_extract(log, '$.model.model_params')
                        FROM contexts_messages
                        WHERE role = ? AND
                            COALESCE(json_extract(log, '$.model._model_name'), json_extract(log, '$.model.model_name')) = ? AND
                            json_extract(msg, '$.filepath') IS NOT NULL
                        ORDER BY id DESC
                        LIMIT 20""",
                        (self.default_role, model_obj.get('_model_name'))
                    )
                    last_generated_path = None
                    for cached_path, cached_params_str in candidates:
                        cached_params = json.loads(cached_params_str) if cached_params_str else {}
                        if all(cached_params.get(k) == v for k, v in model_params.items()):
                            last_generated_path = cached_path
                            break
                    if last_generated_path:
                        filepath = last_generated_path
                        msg_json = {'filepath': filepath}

                if not filepath:
                    msg_json = None
                    stream = await gui_system.manager.models.run_model(
                        model_obj=model_obj,
                    )
                    for item in stream:
                        msg_json = json.loads(item)
                        break

                    if config.get('wait_until_finished', False) \
                            and msg_json and 'request_id' in msg_json:
                        provider = gui_system.manager.providers.get(msg_json['provider'])
                        media_urls = await provider.wait_for_result(
                            msg_json['model_name'], msg_json['request_id'])
                        if media_urls:
                            filepath = await download_url_to_file(media_urls[0])
                            msg_json = {'filepath': filepath}

            elif mode == 'URL':
                from urllib.parse import urlsplit
                url = (config.get('url') or '').strip()
                parsed = urlsplit(url)
                if parsed.scheme not in ('https', 'http') or not parsed.hostname:
                    raise ValueError("A valid HTTP or HTTPS media URL is required")
                if self.default_role == 'image':
                    filepath = await download_url_to_file(url)
                else:
                    from plugins.workflows.utils.media_download import download_stream
                    audio = self.default_role == 'audio'
                    filepath = await asyncio.to_thread(
                        download_stream, url, os.path.join(get_application_path(), 'music' if audio else 'videos'),
                        'bestaudio/best' if audio else 'bestvideo+bestaudio/best', None if audio else 'mp4')
                if not filepath or not os.path.isfile(filepath) or not os.path.getsize(filepath):
                    raise ValueError("The media download produced no file")
                if self.default_role == 'image':
                    from PySide6.QtGui import QImageReader
                    if not QImageReader(os.fspath(filepath)).canRead():
                        raise ValueError('The download is not a readable image')
                msg_json = {'filepath': os.fspath(filepath)}
            else:
                raise ValueError("Invalid mode")

        msg_content = json.dumps(msg_json)
        self.save_output(self.default_role, msg_content, {'model': model_obj} if model_obj else None)
        return msg_content
