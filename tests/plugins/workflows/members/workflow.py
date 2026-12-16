"""Workflow member tests, and the helpers the other workflow engine tests
share: they build workflows from config dicts and run them on the app's
event loop, inside ``_scratch()`` which deletes the chats they made."""
import asyncio
import copy
import json
from contextlib import contextmanager

from gui import system
from gui.demo import _run_on_main
from utils import sql

F = 'Plugins/workflows/Engine/'


def _on_loop(coro, timeout=60):
    """Run ``coro`` on the app's event loop and return its result."""
    from gui import main as gui_main
    return asyncio.run_coroutine_threadsafe(coro, gui_main.loop).result(timeout)


def _member(member_id, config, x=None, linked_id=None):
    return {
        'id': str(member_id), 'linked_id': linked_id, 'loc_y': 0,
        'loc_x': 100 * int(member_id) if x is None else x,
        'config': config,
    }


def _link(source, target, **config):
    return {'source_member_id': str(source),
            'target_member_id': str(target), 'config': config}


def _config(*members, inputs=(), **extra):
    return {'_TYPE': 'workflow', 'name': 'Test', 'members': list(members),
            'inputs': list(inputs), **extra}


def _text(name, data, **extra):
    return {'_TYPE': 'text', 'name': name, 'data': data, **extra}


def _wait(seconds, **extra):
    return {'_TYPE': 'wait', 'duration': seconds, **extra}


def _make(main, config, **kwargs):
    """A Workflow of ``config``, built on the event loop."""
    from plugins.workflows.members.workflow import Workflow
    kwargs.setdefault('kind', 'BLOCK')

    async def build():
        return Workflow(main=main, config=copy.deepcopy(config), **kwargs)
    return _on_loop(build())


def _run(workflow, timeout=60, **kwargs):
    """Run ``workflow`` through the runs manager, return its messages."""
    _on_loop(system.manager.runs.start(workflow, notify=False, **kwargs),
             timeout)
    return _messages(workflow)


def _run_error(workflow, timeout=60):
    try:
        _run(workflow, timeout)
    except Exception as e:
        return e
    raise AssertionError("The run didn't fail")


def _start(workflow, **kwargs):
    """Start ``workflow`` without waiting, return the run's future."""
    from gui import main as gui_main
    future = asyncio.run_coroutine_threadsafe(
        system.manager.runs.start(workflow, **kwargs), gui_main.loop)
    _wait_until(lambda: system.manager.runs.is_running(workflow.context_id)
                or future.done(), message="The run didn't start")
    return future


def _wait_until(condition, timeout=10, message=None):
    from gui.demo import wait_until
    return wait_until(condition, timeout=timeout, message=message)


def _messages(workflow, roles=None, context_id=None):
    """The ``(member_id, role, msg)`` of a chat's messages."""
    rows = sql.get_results(
        "SELECT member_id, role, msg FROM contexts_messages "
        "WHERE context_id = ? ORDER BY id",
        (context_id or workflow.leaf_id,))
    return [tuple(r) for r in rows if roles is None or r[1] in roles]


@contextmanager
def _scratch():
    """Delete the chats made inside it, with their messages and run
    state."""
    since = sql.get_scalar("SELECT COALESCE(MAX(id), 0) FROM contexts")
    try:
        yield
    finally:
        sql.execute(
            "DELETE FROM contexts_messages WHERE context_id > ?", (since,))
        sql.execute("DELETE FROM contexts WHERE id > ?", (since,))
        runs = system.manager.runs

        def forget():
            for state in (runs.unread, runs.errors, runs.displays):
                for context_id in [k for k in state
                                   if isinstance(k, int) and k > since]:
                    del state[context_id]
            runs.signals.changed.emit()
        _run_on_main(forget)


@contextmanager
def _blocks(**configs):
    """Add blocks named after the keywords, yield their uuids by name."""
    uuids = {}
    try:
        for name, config in configs.items():
            block_id = sql.execute(
                "INSERT INTO blocks (name, config) VALUES (?, ?)",
                (name, json.dumps(config)))
            uuids[name] = sql.get_scalar(
                "SELECT uuid FROM blocks WHERE id = ?", (block_id,))
        _run_on_main(system.manager.blocks.load)
        yield uuids
    finally:
        for name in configs:
            sql.execute("DELETE FROM blocks WHERE name = ?", (name,))
        _run_on_main(system.manager.blocks.load)


@contextmanager
def _variables():
    """Yield the global variables, restoring them and their settings row
    afterwards."""
    variables = system.manager.variables
    before = sql.get_scalar(
        "SELECT value FROM settings WHERE field = 'variables'")
    try:
        yield variables
    finally:
        if before is None:
            sql.execute("DELETE FROM settings WHERE field = 'variables'")
        else:
            sql.execute(
                "UPDATE settings SET value = ? WHERE field = 'variables'",
                (before,))
        _run_on_main(variables.load)


class _FakeLiveClient:
    """Stands in for a LiveClient, recording what is sent to it."""

    def __init__(self, is_open=True):
        self.is_open = is_open
        self.calls = []
        self.started = None
        self.pending_session_id = None
        self.session = self
        self.events = None

    async def start(self, **params):
        self.started = params
        self.is_open = True

    async def stop(self):
        self.calls.append(('stop',))
        self.is_open = False

    def play(self, pcm):
        self.calls.append(('play', len(pcm)))

    async def append_commentary(self, content, delegation_id=None):
        self.calls.append(('commentary', content, delegation_id))

    async def append_thinking(self, content, delegation_id=None):
        self.calls.append(('thinking', content, delegation_id))

    async def append_instructions(self, content):
        self.calls.append(('instructions', content))

    async def close(self):
        self.calls.append(('close',))


def test_workflow(main, ui):
    from plugins.workflows.members.workflow import Workflow

    with _scratch():
        with ui.feature(F + 'Workflow/lazy context'):
            wf = _make(main, _config(_member(1, _text('A', 'a'))),
                       chat_title='Lazy')
            assert wf.context_id is None, "A new workflow made a chat row"
            _run(wf)
            row = sql.get_results(
                "SELECT kind, name FROM contexts WHERE id = ?",
                (wf.context_id,))
            assert row == [('BLOCK', 'Lazy')], f"The chat row is {row}"
            assert ui.run_on_main(wf.ensure_context) == wf.context_id, (
                "ensure_context() made a second chat row")

        with ui.feature(F + 'Workflow/latest context'):
            kind = 'APTEST_LATEST'
            for name in ('Old', 'New'):
                latest = sql.execute(
                    "INSERT INTO contexts (kind, config) VALUES (?, ?)",
                    (kind, json.dumps(_config(_member(1, _text(name, 'x'))))))
            wf = _make(main, {}, kind=kind, get_latest=True)
            assert wf.context_id == latest, (
                f"get_latest opened chat {wf.context_id}, not {latest}")
            assert wf.chat_name == 'New', f"It's named {wf.chat_name!r}"

        with ui.feature(F + 'Workflow/chat name'):
            wf = _make(main, _config(
                _member(1, {'_TYPE': 'user'}),
                _member(2, {'_TYPE': 'agent', 'name': 'Bob'})))
            assert wf.chat_name == 'Bob', (
                f"A user and agent chat is named {wf.chat_name!r}")
            wf = _make(main, _config(_member(1, _text('A', 'a')),
                                     _member(2, _text('B', 'b'))))
            assert wf.chat_name == '2 members', (
                f"A two member chat is named {wf.chat_name!r}")
            wf = _make(main, _config(_member(1, {'_TYPE': 'text'})))
            assert wf.chat_name == 'Text', (
                f"An unnamed text member's chat is named {wf.chat_name!r}")

        with ui.feature(F + 'Workflow/unknown member types'):
            wf = _make(main, _config(
                _member(1, {'_TYPE': 'ap_no_such_member'}),
                _member(2, _text('B', 'b'))))
            assert list(wf.members) == ['2'], (
                f"The members are {list(wf.members)}")
            assert _run(wf) == [('2', 'block', 'b')], "It didn't run"

        with ui.feature(F + 'Workflow/save_message()'):
            wf = _make(main, _config(_member(1, _text('A', 'a'))))
            assert ui.run_on_main(
                lambda: wf.save_message('block', '', '1')) is None, (
                "An empty message was saved")
            assert wf.context_id is None, "Skipping a message made a chat"
            msg = ui.run_on_main(lambda: wf.save_message('output', ' ', '1'))
            assert msg.content == 'The code executed without any output', (
                f"Empty output was saved as {msg.content!r}")
            msg = ui.run_on_main(lambda: wf.save_message('block', 'hi', '1'))
            assert _messages(wf)[-1] == ('1', 'block', 'hi'), (
                f"The chat has {_messages(wf)}")
            assert msg.log == {'id': msg.id}, f"Its log is {msg.log}"

        with ui.feature(F + 'Workflow/send_message()'):
            wf = _make(main, _config(_member(1, {'_TYPE': 'user'}),
                                     _member(2, _text('B', 'b'))))
            _on_loop(wf.send_message('hello', run_workflow=False))
            _on_loop(wf.send_message('reply', role='block',
                                     as_member_id='2', run_workflow=False))
            assert _messages(wf) == [('1', 'user', 'hello'),
                                     ('2', 'block', 'reply')], (
                f"The chat has {_messages(wf)}")
            _on_loop(wf.send_message('', run_workflow=False))
            wf.responding = True
            _on_loop(wf.send_message('ignored', run_workflow=False))
            wf.responding = False
            # A failed tool result doesn't run the workflow, so needs no chat
            _on_loop(wf.send_message('not json', role='result'))
            assert [m[2] for m in _messages(wf)] == [
                'hello', 'reply', 'not json'], (
                f"The chat has {_messages(wf)}")

        with ui.feature(F + 'Workflow/member ids'):
            wf = _make(main, _config(
                _member(1, _text('A', 'a')),
                _member(2, _config(_member(1, _text('C', 'c'))))))
            inner = wf.members['2'].members['1']
            assert inner.full_member_id() == '2.1', (
                f"The nested member's id is {inner.full_member_id()!r}")
            assert wf.get_member_by_full_member_id('2.1') is inner
            assert wf.get_member_by_full_member_id('2') is wf.members['2']
            assert wf.get_member_by_full_member_id('9.1') is None

        with ui.feature(F + 'Workflow/get_final_message()'):
            wf = _make(main, _config(_member(1, _config(
                _member(1, _text('V', 'v')),
                _member(2, _text('H', 'h', **{'group.hide_bubbles': True})),
                _member(3, {'_TYPE': 'agent'})))))
            nested = wf.members['1']

            def save(role, content, member_id):
                return ui.run_on_main(
                    lambda: wf.save_message(role, content, member_id))
            save('block', 'visible', '1.1')
            last = save('block', 'hidden bubble', '1.2')
            save('hidden', 'secret', '1.3')
            final = ui.run_on_main(nested.get_final_message)
            assert final.content == 'visible', (
                f"The final message is {final.content!r}, not the last "
                "visible one")
            save('block', 'only', '1.2')
            final = ui.run_on_main(lambda: nested.get_final_message(last.id))
            assert final.content == 'only', (
                f"The final message is {final.content!r}, not the last one")
            save('assistant', 'answer', '1.3')
            save('block', 'later', '1.1')
            final = ui.run_on_main(nested.get_final_message)
            assert final.content == 'answer', (
                f"The final message is {final.content!r}, not the last "
                "assistant one")
            assert ui.run_on_main(
                lambda: nested.get_final_message(10 ** 9)) is None

        with ui.feature(F + 'Workflow/close()'):
            wf = _make(main, _config(
                _member(1, {'_TYPE': 'live_agent'}),
                _member(2, _config(_member(1, {'_TYPE': 'live_agent'}))),
                _member(3, _config(_member(1, {'_TYPE': 'live_agent'})))))
            nested, kept = wf.members['2'], wf.members['3']
            assert set(wf.live_clients) == {'1'}, (
                f"The live clients are {set(wf.live_clients)}")
            outer_client, nested_client, kept_client = (
                _FakeLiveClient(), _FakeLiveClient(), _FakeLiveClient())
            wf.live_clients['1'] = outer_client
            nested.live_clients['1'] = nested_client
            kept.live_clients['1'] = kept_client

            async def close():
                wf.close(keep=[kept])
                await asyncio.sleep(0.2)
            _on_loop(close())
            assert ('stop',) in outer_client.calls, "Its client wasn't stopped"
            assert ('stop',) in nested_client.calls, (
                "A nested workflow's client wasn't stopped")
            assert not kept_client.calls, "A kept workflow was closed"
            assert wf.live_clients == {} and nested.live_clients == {}

        with ui.feature(F + 'Params/passed params'):
            wf = _make(main, _config(_member(1, _text('A', 'I like {{ topic }}'))),
                       params={'topic': 'cats'})
            assert _run(wf) == [('1', 'block', 'I like cats')], (
                f"The chat has {_messages(wf)}")

        with ui.feature(F + 'Nested workflows'):
            from plugins.workflows.utils.workflows import compute_workflow
            nested = _config(_member(1, _text('In', 'inner')))
            wf = _make(main, _config(_member(1, nested)))
            assert isinstance(wf.members['1'], Workflow), (
                f"The nested member is a {type(wf.members['1']).__name__}")
            assert wf.members['1'].members['1'].config['data'] == 'inner'
            assert compute_workflow(_config(_member(1, nested))) == 'inner', (
                "The nested workflow's output isn't the workflow's")


def test_linked_members(main, ui):
    from plugins.workflows.utils.workflows import (
        has_circular_link, save_linked_config)

    loop_config = _config(_member(1, _text('In', 'inner')),
                          _member(2, _text('Loop', 'loop')))
    with _scratch(), _blocks(ap_test_linked=_text('L', 'from item'),
                             ap_test_nested=_text('N', 'nested'),
                             ap_test_loop=loop_config) as uuids:
        linked = f"blocks.{uuids['ap_test_linked']}"
        loop = f"blocks.{uuids['ap_test_loop']}"

        with ui.feature(F + 'Linked members/linked root'):
            context_id = sql.execute(
                "INSERT INTO contexts (kind, config) VALUES ('BLOCK', ?)",
                (json.dumps({'_TYPE': 'workflow', 'linked_id': linked,
                             'members': [], 'inputs': []}),))
            wf = _make(main, {}, context_id=context_id)
            assert _run(wf) == [('1', 'block', 'from item')], (
                f"The linked chat ran {_messages(wf)}")

        with ui.feature(F + 'Linked members/circular links'):
            looped = copy.deepcopy(loop_config)
            looped['members'][1]['linked_id'] = loop
            sql.execute("UPDATE blocks SET config = ? WHERE name = ?",
                        (json.dumps(looped), 'ap_test_loop'))
            assert has_circular_link(loop), "The circular link wasn't found"
            assert not has_circular_link(linked), "A plain link is circular"
            assert not has_circular_link('')
            wf = _make(main, _config(_member(1, _text('X', 'x'),
                                             linked_id=loop)))
            assert list(wf.members['1'].members) == ['1'], (
                "The member linking back to its own item wasn't left out: "
                f"{list(wf.members['1'].members)}")

        with ui.feature(F + 'Linked members'):
            config = _config(_member(1, _text('Stale', 'stale'),
                                     linked_id=linked))
            for data in ('first', 'second'):
                sql.execute("UPDATE blocks SET config = ? WHERE name = ?",
                            (json.dumps(_text('L', data)), 'ap_test_linked'))
                wf = _make(main, config)
                assert wf.members['1'].config['data'] == data, (
                    "The linked member didn't take the item's config "
                    f"when loaded: {wf.members['1'].config}")

        with ui.feature(F + 'Linked members/save back'):
            nested = f"blocks.{uuids['ap_test_nested']}"
            save_linked_config(linked, _config(
                _member(1, _text('N2', 'saved nested'), linked_id=nested),
                linked_id=linked, **{'group.hide_bubbles': True}))
            saved = sql.get_scalar(
                "SELECT config FROM blocks WHERE name = 'ap_test_linked'",
                load_json=True)
            assert 'linked_id' not in saved and not any(
                k.startswith('group.') for k in saved), (
                f"The saved config kept its link or group settings: {saved}")
            assert saved['members'][0]['config']['data'] == 'saved nested'
            nested_saved = sql.get_scalar(
                "SELECT config FROM blocks WHERE name = 'ap_test_nested'",
                load_json=True)
            assert nested_saved['data'] == 'saved nested', (
                f"The nested linked item wasn't saved: {nested_saved}")
            save_linked_config('', {'data': 'x'})
            save_linked_config('nodot', {'data': 'x'})
