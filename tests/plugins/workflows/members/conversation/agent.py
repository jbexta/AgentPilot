import json

from gui import system
from gui.tests import _load_mirror
from utils import sql

_wf = _load_mirror('plugins.workflows.members.workflow')
F = 'Plugins/workflows/Members/Agent'


def _chat(main, **agent):
    return _wf._make(main, _wf._config(
        _wf._member(1, {'_TYPE': 'user'}),
        _wf._member(2, {'_TYPE': 'agent', 'name': 'Bob', **agent}),
        inputs=[_wf._link(1, 2)]))


def _results(wf):
    """The ``(name, output, status)`` of each tool call saved in a chat."""
    calls = {json.loads(m)['tool_call_id']: json.loads(m)['name']
             for _, role, m in _wf._messages(wf) if role == 'tool'}
    return [(calls.get(r['tool_call_id']), r['output'], r['status'])
            for r in (json.loads(m) for _, role, m in _wf._messages(wf)
                      if role == 'result')]


def _call(name, arguments='{}', call_id=None):
    return {'id': call_id or f'call_{name}', 'type': 'function',
            'function': {'name': name, 'arguments': arguments}}


def test_agent(main, ui):
    from plugins.workflows.members import CharProcessor

    with _wf._scratch():
        with ui.feature(F + '/system message'):
            agent = _chat(main, **{
                'chat.sys_msg': 'You are {{ char_name }}'}).members['2']
            msg = _wf._on_loop(agent.system_message(
                msgs_in_system=[{'role': 'user', 'content': 'old'},
                                {'role': 'user', 'content': ' "hey" '}],
                response_instruction='Be brief', msgs_in_system_len=1))
            assert msg == ('You are Bob\n\nBe brief\n\n\n\nCONVERSATION:'
                           '\n\nuser: "hey"\nassistant: '), (
                f"The system message is {msg!r}")
            assert _wf._on_loop(agent.system_message()) == 'You are Bob'

        with ui.feature(F + '/structured output'):
            model = {'_model_name': 'ap-test', 'kind': 'CHAT',
                     'provider': 'litellm', 'model_params': {
                         'structure.data': [
                             {'attribute': 'city', 'type': 'str', 'req': True},
                             {'attribute': 'pop', 'type': 'int', 'req': False},
                         ]}}
            structured = _chat(main, **{'chat.model': model}).members['2']
            assert structured.OUTPUTS == {
                'OUTPUT': structured.OUTPUTS['OUTPUT'],
                'STRUCTURE': {'city': str, 'pop': int}}, (
                f"The outputs are {structured.OUTPUTS}")
            assert 'STRUCTURE' not in agent.OUTPUTS

        with ui.feature(F + '/xml roles'):
            async def process(text, roles):
                processor = CharProcessor(tag_roles=roles,
                                          default_role='assistant')
                out = []
                for chunk in (text[:5], text[5:], None):
                    async for role, char in processor.process_chunk(chunk):
                        if out and out[-1][0] == role:
                            out[-1] = (role, out[-1][1] + char)
                        else:
                            out.append((role, char))
                return out
            text = '<think>hmm</think>Hi <b>x</b>'
            assert _wf._on_loop(process(text, {'think': 'thinking'})) == [
                ('thinking', 'hmm'), ('assistant', 'Hi <b>x</b>')], (
                "A mapped tag wasn't streamed as its role")
            assert _wf._on_loop(process(text, {'TH%': 'thinking'}))[0] == (
                'thinking', 'hmm'), "A wildcard tag didn't match"
            assert _wf._on_loop(process(text, {})) == [
                ('assistant', text)], "Unmapped tags weren't kept as text"

        wf = _chat(main)
        agent = wf.members['2']
        fake = {'name': 'ap_fake_tool', 'id': 'method:ap.fake',
                'confirm': False}

        def run_calls(calls, method_tools=()):
            agent.method_tools = list(method_tools)
            _wf._on_loop(agent.run_tool_calls(calls, {}))
            return _results(wf)[-len(calls):]

        with ui.feature(F + '/tool calls'):
            results = run_calls([_call('ap_no_such_a'), _call('ap_no_such_b')])
            assert [r[0] for r in results] == ['ap_no_such_a', 'ap_no_such_b'], (
                f"The calls weren't saved in order: {results}")
            tool_msg = json.loads(next(m for _, role, m in _wf._messages(wf)
                                       if role == 'tool'))
            assert tool_msg['text'] == 'Ap no such a' and tool_msg['args'] == (
                '{}'), f"The tool call was saved as {tool_msg}"

        with ui.feature(F + '/tool calls/unknown tool'):
            assert run_calls([_call('ap_no_such_tool')]) == [
                ('ap_no_such_tool', "Unknown tool 'ap_no_such_tool'", 'error')]

        with ui.feature(F + '/tool calls/invalid arguments'):
            [(_, output, status)] = run_calls(
                [_call('ap_fake_tool', '{bad')], [fake])
            assert status == 'error' and output.startswith(
                'Invalid tool arguments'), f"Bad arguments gave {output!r}"

        with ui.feature(F + '/tool calls/approval unavailable'):
            [(_, output, status)] = run_calls(
                [_call('ap_fake_tool')], [{**fake, 'confirm': True}])
            assert (output, status) == (
                'This tool requires user approval, which is unavailable in '
                'this run', 'error'), f"It gave {output!r}"

        with ui.feature(F + '/tool calls/cancelled'):
            wf.stop_requested = True
            try:
                results = run_calls([_call('ap_x', call_id='x1'),
                                     _call('ap_y', call_id='y1')])
            finally:
                wf.stop_requested = False
            assert [r[1:] for r in results] == [
                ('Cancelled by the user', 'error')] * 2, (
                f"The calls after stopping gave {results}")

        with ui.feature(F + '/tool schemas'):
            tools = system.manager.tools
            method_tool = ui.run_on_main(tools.get_method_tools)[0]
            agent.method_tools = [method_tool]
            agent.tools_table = [('ap-uuid', 'My Tool', json.dumps({
                'description': 'Does things',
                'params': [
                    {'name': 'city name', 'description': 'A city',
                     'type': 'String', 'req': True},
                    {'name': 'n', 'description': '', 'type': 'Int',
                     'req': False},
                ]}))]
            schemas = agent.get_function_call_tools()
            assert schemas[0] == {'type': 'function', 'function': {
                'name': 'My_Tool', 'description': 'Does things',
                'parameters': {
                    'type': 'object', 'required': ['city_name'],
                    'properties': {
                        'city_name': {'type': 'string',
                                      'description': 'A city'},
                        'n': {'type': 'integer', 'description': ''}}}}}, (
                f"The workflow tool's schema is {schemas[0]}")
            assert schemas[1]['function']['name'] == method_tool['name']
            assert schemas[1]['function']['parameters'] == (
                tools.method_tool_schema(method_tool))
            loaded = _chat(main, **{'tools.data': [method_tool['id']]})
            assert [t['id'] for t in loaded.members['2'].method_tools] == [
                method_tool['id']], "The selected app tool wasn't loaded"


def test_agent_conversation(main, ui):
    with _wf._scratch(), ui.feature(F):
        wf = _chat(main)
        for text in ('hi', 'again'):
            _wf._on_loop(wf.send_message(text, run_workflow=False))
            _wf._run(wf, from_member_id='1')
        reply = 'Dummy test response.'
        assert [m[1:] for m in _wf._messages(wf)] == [
            ('user', 'hi'), ('assistant', reply),
            ('user', 'again'), ('assistant', reply)], (
            f"The chat has {_wf._messages(wf)}")
        log = json.loads(sql.get_scalar(
            "SELECT log FROM contexts_messages WHERE context_id = ? "
            "AND role = 'assistant' ORDER BY id DESC LIMIT 1",
            (wf.context_id,)))
        sent = [(m['role'], m['content']) for m in log['messages']
                if m['role'] != 'system']
        assert sent == [('user', 'hi'), ('assistant', reply),
                        ('user', 'again')], (
            f"The second reply wasn't sent the conversation: {sent}")
