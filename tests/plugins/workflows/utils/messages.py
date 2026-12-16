import base64
import json
import os
import tempfile

from gui.tests import _load_mirror
from utils import sql

_wf = _load_mirror('plugins.workflows.members.workflow')
F = 'Plugins/workflows/Engine/Message history'
_member, _link, _config, _text = (
    _wf._member, _wf._link, _wf._config, _wf._text)
USER = _member(1, {'_TYPE': 'user'})
OUTPUT = {'source': 'Output', 'target': 'Message'}


def _agent(member_id, name, **config):
    return _member(member_id, {'_TYPE': 'agent', 'name': name, **config})


def _context(config, parent_id=None, branch_msg_id=None):
    return sql.execute(
        "INSERT INTO contexts (kind, config, parent_id, branch_msg_id) "
        "VALUES ('CHAT', ?, ?, ?)",
        (json.dumps(config), parent_id, branch_msg_id))


def _add(context_id, member_id, role, content, alt_turn=0, log=None):
    return sql.execute(
        "INSERT INTO contexts_messages "
        "(context_id, member_id, role, msg, alt_turn, log) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (context_id, str(member_id), role, content, alt_turn,
         json.dumps(log) if log else ''))


def _chat(main, config, *messages):
    """A workflow of a saved chat of ``(member_id, role, content[,
    alt_turn])`` messages."""
    context_id = _context(config)
    for message in messages:
        _add(context_id, *message)
    return _wf._make(main, {}, context_id=context_id)


def _contents(messages):
    return [(m['role'], m['content']) for m in messages]


def test_message_history(main, ui):
    with _wf._scratch():
        with ui.feature(F):
            wf = _chat(main, _config(USER, _agent(2, 'Ann')),
                       (1, 'user', 'hi', 0, {'note': 1}),
                       (2, 'assistant', 'hello', 0))
            got = [(m.member_id, m.role, m.content, m.alt_turn)
                   for m in wf.message_history.messages]
            assert got == [('1', 'user', 'hi', 0),
                           ('2', 'assistant', 'hello', 0)], (
                f"The history loaded {got}")
            assert wf.message_history.messages[0].log == {'note': 1}, (
                "A message's log wasn't parsed")
            assert wf.message_history.messages[1].log is None

        with ui.feature(F + '/add()'):
            wf = _wf._make(main, _config(_member(1, _text('A', 'a')),
                                         _member(2, _text('B', 'b'))))
            ui.run_on_main(wf.ensure_context)
            history = wf.message_history
            msg = ui.run_on_main(
                lambda: history.add('block', 'x', '1', {'k': 1}))
            row = sql.get_results(
                "SELECT member_id, role, msg, alt_turn, log "
                "FROM contexts_messages WHERE id = ?", (msg.id,))[0]
            assert tuple(row[:4]) == ('1', 'block', 'x', 0), (
                f"The row is {row}")
            assert json.loads(row[4]) == {'k': 1, 'id': msg.id}, (
                f"The log is {row[4]}")
            assert history.messages[-1].id == msg.id, (
                "The message wasn't added to the history")
            msg = ui.run_on_main(lambda: history.add('block', 'y'))
            assert (msg.member_id, msg.log) == ('1', {'id': msg.id}), (
                f"The defaults gave {msg.member_id!r} and {msg.log}")

        with ui.feature(F + '/update_message()'):
            before = history.messages[-1].token_count
            ui.run_on_main(
                lambda: wf.update_message(msg.id, 'y grows much longer'))
            assert sql.get_scalar(
                "SELECT msg FROM contexts_messages WHERE id = ?",
                (msg.id,)) == 'y grows much longer', "The row wasn't updated"
            updated = history.messages[-1]
            assert updated.content == 'y grows much longer', (
                f"The history has {updated.content!r}")
            assert updated.token_count > before, "Its tokens weren't recounted"
            assert len(_wf._messages(wf)) == 2, "A row was added"

        with ui.feature(F + '/turn tracking'):
            wf = _wf._make(main, _config(_member(1, _text('A', 'a')),
                                         _member(2, _text('B', 'b'))))
            first, second = wf.members['1'], wf.members['2']
            ui.run_on_main(lambda: wf.save_message('block', 'a', '1'))
            assert (first.turn_output, first.last_output) == ('a', 'a')
            assert second.turn_output is None, "Member 2 has an output"
            assert wf.message_history.alt_turn_state == 0
            ui.run_on_main(lambda: wf.save_message('block', 'b', '2'))
            assert wf.message_history.alt_turn_state == 1, (
                "The turn didn't end once every member had output")
            assert first.turn_output is None and second.turn_output is None
            assert second.last_output == 'b', "The last output was lost"

            wf = _wf._make(main, _config(_member(1, _text('A', 'a')),
                                         _member(2, _text('B', 'b'))))
            wf.responding = True
            try:
                for member_id in ('1', '2'):
                    ui.run_on_main(
                        lambda: wf.save_message('block', 'x', member_id))
            finally:
                wf.responding = False
            assert wf.message_history.alt_turn_state == 0, (
                "The turn ended while the chat was running")


def test_branches(main, ui):
    with _wf._scratch():
        config = _config(USER, _agent(2, 'Ann'))
        root = _context(config)
        _add(root, 1, 'user', 'q1')
        _add(root, 2, 'assistant', 'a1')
        edited = _add(root, 1, 'user', 'q2 original', 1)
        _add(root, 2, 'assistant', 'a2', 1)

        def shown(wf):
            ui.run_on_main(wf.message_history.load)
            return [m.content for m in wf.message_history.messages]

        with ui.feature(F + '/branches'):
            first = _context(config, root, edited)
            first_msg = _add(first, 1, 'user', 'q2 edited', 1)
            _add(first, 2, 'assistant', 'a2b', 1)
            wf = _wf._make(main, {}, context_id=root)
            assert wf.leaf_id == first, "The branch isn't the leaf"
            assert shown(wf) == ['q1', 'a1', 'q2 edited', 'a2b'], (
                f"The branch shows {shown(wf)}")
            second = _context(config, root, edited)
            second_msg = _add(second, 1, 'user', 'q2 third', 1)
            assert shown(wf) == ['q1', 'a1', 'q2 third'], (
                f"The latest branch isn't shown: {shown(wf)}")
            branches = {k: sorted(v)
                        for k, v in wf.message_history.branches.items()}
            assert branches == {edited: [first_msg, second_msg]}, (
                f"The branches are {branches}")

        with ui.feature('Plugins/workflows/Engine/Workflow/branch switching'):
            ui.run_on_main(
                lambda: wf.deactivate_all_branches_with_msg(second_msg))
            assert shown(wf) == ['q1', 'a1', 'q2 original', 'a2'], (
                f"Deactivating the branches shows {shown(wf)}")
            assert wf.leaf_id == root
            ui.run_on_main(lambda: wf.activate_branch_with_msg(first_msg))
            assert shown(wf) == ['q1', 'a1', 'q2 edited', 'a2b'], (
                f"Activating a branch shows {shown(wf)}")


def test_member_inputs(main, ui):
    def inputs(*mappings):
        return [_link(1, 3, **{'mappings.data': list(mappings)})]

    def members():
        return (_member(1, _text('A', 'a')), _member(2, _text('B', 'b')),
                _agent(3, 'Cy'))

    with _wf._scratch():
        with ui.feature(F + '/member inputs'):
            wf = _chat(main, _config(*members(), inputs=inputs(OUTPUT)),
                       (1, 'block', 'a'), (2, 'block', 'b'),
                       (3, 'assistant', 'c'))
            got = [m['content'] for m in wf.message_history.get(
                calling_member_id='3')]
            assert got == ['a', 'c'], f"Member 3 sees {got}"
            got = [m['content'] for m in wf.message_history.get(
                calling_member_id='2')]
            assert got == ['a', 'b', 'c'], (
                f"A member without mapped inputs sees {got}")

        with ui.feature(F + '/role filter'):
            wf = _chat(main, _config(*members(), inputs=inputs(
                {**OUTPUT, 'source_options': 'block'})),
                (1, 'thinking', 'th'), (1, 'block', 'a'))
            got = _contents(wf.message_history.get(calling_member_id='3'))
            assert got == [('block', 'a')], f"The filter let through {got}"

        with ui.feature(F + '/structured outputs'):
            def structure(key, content):
                wf = _chat(main, _config(*members(), inputs=inputs(
                    {'source': 'Structure', 'target': 'Message',
                     'source_options': key})), (1, 'block', content))
                return [m['content'] for m in wf.message_history.get(
                    calling_member_id='3')]
            data = json.dumps({'City_Name': 'Paris', 'pop': 2})
            assert structure('City Name', data) == ['Paris'], (
                f"The key gave {structure('City Name', data)}")
            assert structure('Missing', data) == ['None']
            try:
                structure('City Name', 'not json')
                raise AssertionError("Output that isn't JSON didn't fail")
            except ValueError as e:
                assert 'not valid JSON' in str(e), str(e)


def test_llm_messages(main, ui):
    accepted = {'role', 'content', 'name', 'function_call', 'tool_call_id',
                'tool_calls'}
    G = F + '/LLM messages'

    with _wf._scratch():
        wf = _chat(
            main, _config(USER, _agent(2, 'Ann'), _agent(3, 'Bo', **{
                'chat.preload.data': [
                    {'role': 'user', 'content': 'pre', 'type': 'Context'},
                    {'role': 'odd', 'content': 'pre2', 'type': 'Context'},
                    {'role': 'assistant', 'content': 'hi!',
                     'type': 'Welcome'}]})),
            (1, 'user', 'hi'), (2, 'assistant', 'from ann'),
            (3, 'assistant', 'from bo'), (1, 'block', 'blk'),
            (2, 'hidden', 'h'), (3, 'thinking', 't'))
        got = _contents(wf.message_history.get_llm_messages('3'))

        with ui.feature(G):
            for member_id in ('2', '3'):
                messages = wf.message_history.get_llm_messages(member_id)
                assert messages and all(set(m) <= accepted
                                        for m in messages), (
                    f"Member {member_id} would send {messages}")

        with ui.feature(G + '/preload'):
            assert got[:2] == [('user', 'pre'), ('user', 'pre2')], (
                f"The preload sent is {got[:2]}")

        with ui.feature(G + '/roles'):
            assert got[2:] == [('user', 'hi'), ('user', 'from ann'),
                               ('assistant', 'from bo'), ('user', 'blk')], (
                f"Member 3 sends {got[2:]}")

        with ui.feature(G + '/hidden roles'):
            assert not {'h', 't'} & {c for _, c in got}, (
                f"Hidden or thinking messages were sent: {got}")

        turns = _chat(main, _config(USER, _agent(2, 'Ann')),
                      (1, 'user', 'q1', 0), (2, 'assistant', 'a1', 0),
                      (1, 'user', 'q2', 1), (2, 'assistant', 'a2', 1),
                      (1, 'user', 'q3', 0))
        history = turns.message_history

        def contents(**kwargs):
            return [c for _, c in _contents(
                history.get_llm_messages('2', **kwargs))]

        with ui.feature(G + '/max messages'):
            assert contents(msg_limit=3) == ['q2', 'a2', 'q3'], (
                f"Three messages sent {contents(msg_limit=3)}")
            turns.members['2'].config['chat.max_messages'] = 3
            assert contents() == ['q2', 'a2', 'q3'], (
                f"The member's max messages sent {contents()}")
            del turns.members['2'].config['chat.max_messages']

        with ui.feature(G + '/max turns'):
            assert contents(max_turns=1) == ['q3'], (
                f"One turn sent {contents(max_turns=1)}")
            assert contents(max_turns=2) == ['q2', 'a2', 'q3'], (
                f"Two turns sent {contents(max_turns=2)}")
            turns.members['2'].config['chat.max_turns'] = 1
            assert contents() == ['q3'], (
                f"The member's max turns sent {contents()}")

        with ui.feature(G + '/leading replies'):
            wf = _chat(main, _config(USER, _agent(2, 'Ann')),
                       (2, 'assistant', 'first'), (1, 'user', 'hi'))
            assert _contents(wf.message_history.get_llm_messages('2')) == [
                ('user', 'hi')], "A leading reply was sent"
            wf = _chat(main, _config(USER, _agent(2, 'Ann')))
            assert wf.message_history.get_llm_messages('2') == []

        with ui.feature(G + '/tool calls'):
            def call(name, call_id, **extra):
                return json.dumps({'name': name, 'tool_call_id': call_id,
                                   **extra})

            def result(call_id, output):
                return json.dumps({'tool_call_id': call_id, 'output': output,
                                   'tool_uuid': 'ap-no-tool',
                                   'status': 'success'})

            def function(name, call_id, args):
                return [{'function': {'arguments': args, 'name': name},
                         'id': call_id, 'index': 1, 'type': 'function'}]
            wf = _chat(main, _config(USER, _agent(2, 'Ann')),
                       (1, 'user', 'q'), (2, 'assistant', 'let me'),
                       (2, 'tool', call('t1', 'c1', args='{"a": 1}')),
                       (2, 'result', result('c1', '42')),
                       (2, 'tool', call('t2', 'c2')),
                       (2, 'result', result('c2', 'x')))
            got = wf.message_history.get_llm_messages('2')
            expected = [
                {'role': 'user', 'content': 'q'},
                {'role': 'assistant', 'content': 'let me',
                 'tool_calls': function('t1', 'c1', '{"a": 1}')},
                {'role': 'tool', 'content': '42', 'tool_call_id': 'c1',
                 'name': ''},
                {'role': 'assistant', 'content': '',
                 'tool_calls': function('t2', 'c2', '{}')},
                {'role': 'tool', 'content': 'x', 'tool_call_id': 'c2',
                 'name': ''},
            ]
            assert got == expected, f"The tool calls were sent as {got}"

        with ui.feature(G + '/images'):
            fd, path = tempfile.mkstemp(suffix='.png')
            try:
                with os.fdopen(fd, 'wb') as f:
                    f.write(b'ap image bytes')
                encoded = base64.b64encode(b'ap image bytes').decode()
                wf = _chat(main, _config(USER, _agent(2, 'Ann')),
                           (1, 'user', 'look'),
                           (1, 'image', json.dumps({'filepath': path})),
                           (2, 'assistant', 'ok'),
                           (1, 'image', json.dumps({'url': 'http://x/y.png'})))
                got = wf.message_history.get_llm_messages('2')
            finally:
                os.remove(path)
            assert got == [
                {'role': 'user', 'content': [
                    {'type': 'text', 'text': 'look'},
                    {'type': 'image_url', 'image_url': {
                        'url': f'data:image/png;base64,{encoded}'}}]},
                {'role': 'assistant', 'content': 'ok'},
                {'role': 'user', 'content': [
                    {'type': 'image_url',
                     'image_url': {'url': 'http://x/y.png'}}]},
            ], f"The images were sent as {got}"

        with ui.feature(F + '/count and last'):
            wf = _chat(main, _config(USER, _agent(2, 'Ann')),
                       (1, 'user', 'a'), (2, 'assistant', 'b'),
                       (2, 'block', 'c'))
            history = wf.message_history
            assert history.count() == 2, f"It counted {history.count()}"
            assert history.count(('block',)) == 1
            assert history.last()['content'] == 'c'
            assert history.last(('user',))['content'] == 'a'
            assert history.last_id() == history.messages[-1].id
            empty = _chat(main, _config(USER, _agent(2, 'Ann')))
            assert empty.message_history.last() is None
            assert empty.message_history.last_id() == 0
