import copy

from PySide6.QtCore import QPoint

from gui.tests import _load_mirror
from utils import sql

_wf = _load_mirror('plugins.workflows.members.workflow')
F = 'Plugins/workflows/Engine/Workflow configs/'
_member, _link, _config, _text, _wait = (
    _wf._member, _wf._link, _wf._config, _wf._text, _wf._wait)
AGENT = {'_TYPE': 'agent', 'name': 'Bob', 'avatar_path': '/bob.png'}


def _warned(main, ui, call):
    """Call ``call`` on the GUI thread, return its result and whether it
    showed a notification."""
    def count():
        return len(main.notification_manager.notifications)
    before = ui.run_on_main(count)
    result = ui.run_on_main(call)
    return result, ui.run_on_main(count) > before


def test_workflow_configs(main, ui):
    from plugins.workflows.utils import workflows as w

    with ui.feature(F + 'merge_config_into_workflow_config()'):
        merged = w.merge_config_into_workflow_config(
            dict(AGENT, description='A bot'), entity_id='u1',
            entity_table='agents')
        assert merged['name'] == 'Bob' and merged['description'] == 'A bot'
        assert merged['avatar_path'] == '/bob.png'
        user, agent = merged['members']
        assert user['config'] == {'_TYPE': 'user', 'name': 'You'}, (
            f"The first member is {user}")
        assert agent['linked_id'] == 'agents.u1', (
            f"The agent is linked to {agent['linked_id']!r}")
        assert agent['config']['name'] == 'Agent'
        assert merged['inputs'] == []
        merged = w.merge_config_into_workflow_config({'_TYPE': 'set_variable'})
        assert merged['name'] == 'Workflow', f"It's named {merged['name']!r}"
        [only] = merged['members']
        assert only['config']['name'] == 'Set Variable', (
            f"The member is named {only['config']['name']!r}")
        assert only['linked_id'] is None
        workflow = _config(_member(1, _text('A', 'a')))
        assert w.merge_config_into_workflow_config(
            copy.deepcopy(workflow)) == workflow, "A workflow was changed"
        linked = w.merge_config_into_workflow_config(
            copy.deepcopy(workflow), entity_id='u2', entity_table='blocks')
        assert linked['linked_id'] == 'blocks.u2'

    with ui.feature(F + 'merge_multiple_into_workflow_config()'):
        merged = w.merge_multiple_into_workflow_config(
            [(QPoint(0, 0), _text('A', 'a')), (QPoint(10, 20), AGENT)],
            [(0, 1, {'looper': False})])
        assert [(m['id'], m['loc_x'], m['loc_y']) for m in
                merged['members']] == [('1', 100, 80), ('2', 110, 100)], (
            f"The members are {merged['members']}")
        assert merged['members'][1]['config'] == AGENT
        assert merged['inputs'] == [{'source_member_id': '1',
                                     'target_member_id': '2',
                                     'config': {'looper': False}}]
        assert w.merge_multiple_into_workflow_config([], []) == {}

    with ui.feature(F + 'get_member_name_from_config()'):
        assert w.get_member_name_from_config(AGENT) == 'Bob'
        assert w.get_member_name_from_config({'_TYPE': 'text'}) == 'Text'
        assert w.get_member_name_from_config({}) == 'Assistant'
        names = w.get_member_name_from_config(_config(
            _member(1, {'_TYPE': 'user', 'name': 'Me'}),
            _member(2, AGENT), _member(3, {'_TYPE': 'code'})))
        assert names == 'Bob, Code', f"The workflow is named {names!r}"
        name, warned = _warned(main, ui, lambda: w.get_member_name_from_config(
            {'_TYPE': 'ap_no_such_member'}))
        assert name == 'Invalid member' and warned, (
            "An unknown member type didn't warn")

    with ui.feature(F + 'get_avatar_paths_from_config()'):
        assert w.get_avatar_paths_from_config(AGENT) == '/bob.png'
        assert w.get_avatar_paths_from_config({'_TYPE': 'agent'}) == (
            ':/resources/icon-agent-solid.png')
        assert w.get_avatar_paths_from_config(
            {'_TYPE': 'text', 'avatar_path': '/x.png'}) == (
            ':/resources/icon-blocks.png'), "A text member took an avatar"
        workflow = _config(_member(1, {'_TYPE': 'user'}), _member(2, AGENT),
                           _member(3, {'_TYPE': 'code'}))
        assert w.get_avatar_paths_from_config(workflow) == [
            '/bob.png', ':/resources/icon-code.png']
        assert w.get_avatar_paths_from_config(
            {**workflow, 'avatar_path': '/wf.png'}) == '/wf.png'
        assert w.get_avatar_paths_from_config(_config(
            _member(1, {'_TYPE': 'user'}))) == ':/resources/icon-user.png'
        path, warned = _warned(main, ui, lambda: w.get_avatar_paths_from_config(
            {'_TYPE': 'ap_no_such_member'}))
        assert path == ':/resources/icon-agent-solid.png' and warned

    with ui.feature(F + 'has_live_agent()'):
        live = {'_TYPE': 'live_agent'}
        assert w.has_live_agent(live)
        assert w.has_live_agent(_config(_member(1, _config(
            _member(1, live)))))
        assert not w.has_live_agent(_config(_member(1, AGENT)))
        assert not w.has_live_agent({})

    with ui.feature(F + 'is_instant_runnable()'):
        assert w.is_instant_runnable(_text('A', 'plain'))
        assert w.is_instant_runnable({'_TYPE': 'code'})
        assert w.is_instant_runnable(_config(
            _member(1, _text('A', 'a')), _member(2, {'_TYPE': 'code'})))
        for member_type in ('agent', 'user', 'prompt', 'image', 'wait',
                            'notif', 'live_agent', 'contact'):
            assert not w.is_instant_runnable({'_TYPE': member_type}), (
                f"A {member_type} member is instant runnable")
        assert not w.is_instant_runnable(_config(
            _member(1, _text('A', 'a')), _member(2, _wait(1))))
        assert not w.is_instant_runnable(_text('A', '{% if %}'))
        from plugins.workflows.members.base import acp_members
        for member_type in acp_members():
            assert not w.is_instant_runnable({'_TYPE': member_type}), (
                f"The {member_type} coding agent is instant runnable")
        with _wf._blocks(ap_test_fast=_text('F', 'f'),
                         ap_test_slow={'_TYPE': 'prompt', 'data': 'x'},
                         ap_test_via=_text('V', '{{ ap_test_slow }}')):
            assert w.is_instant_runnable(_text('A', '{{ ap_test_fast }}'))
            assert not w.is_instant_runnable(
                _text('A', '{{ ap_test_via }}')), (
                "A block using an LLM through another block is instant")

    with ui.feature(F + 'get_bubble_display_state()'):
        config = _config(_member(1, _text('A', 'a')),
                         _member(2, _config(_member(1, AGENT))),
                         options={'show_hidden_bubbles': True})
        state = w.get_bubble_display_state(config)
        changed = copy.deepcopy(config)
        changed['members'][0]['config']['data'] = 'other'
        changed['members'][0]['loc_x'] = 999
        assert w.get_bubble_display_state(changed) == state, (
            "A change bubbles aren't drawn from changed the state")
        for edit in (
            lambda c: c['members'][0]['config'].update(name='B'),
            lambda c: c['members'][1]['config']['members'][0][
                'config'].update(avatar_path='/new.png'),
            lambda c: c['options'].update(show_hidden_bubbles=False),
            lambda c: c['members'][0]['config'].update(
                {'group.hide_bubbles': True}),
        ):
            changed = copy.deepcopy(config)
            edit(changed)
            assert w.get_bubble_display_state(changed) != state, (
                "A change to what bubbles show didn't change the state")

    with _wf._scratch(), ui.feature(F + 'clear_context_messages()'):
        root = sql.execute("INSERT INTO contexts (kind) VALUES ('CHAT')")
        branch = sql.execute(
            "INSERT INTO contexts (kind, parent_id) VALUES ('CHAT', ?)",
            (root,))
        other = sql.execute("INSERT INTO contexts (kind) VALUES ('CHAT')")
        for context_id in (root, branch, other):
            sql.execute(
                "INSERT INTO contexts_messages (context_id, member_id, role, "
                "msg) VALUES (?, '1', 'user', 'x')", (context_id,))
        w.clear_context_messages(root)
        left = sql.get_results(
            "SELECT id FROM contexts WHERE id IN (?, ?, ?)",
            (root, branch, other))
        assert [r[0] for r in left] == [root, other], (
            f"The contexts left are {left}")
        counts = [sql.get_scalar(
            "SELECT COUNT(*) FROM contexts_messages WHERE context_id = ?",
            (c,)) for c in (root, branch, other)]
        assert counts == [0, 0, 1], f"The message counts are {counts}"

    with _wf._blocks(ap_test_entity=_text('E', 'entity')) as uuids, \
            ui.feature(F + 'get_entity_workflow_config()'):
        value = f"ap_test_entity:blocks:{uuids['ap_test_entity']}"
        config = w.get_entity_workflow_config(value)
        assert config['members'][0]['linked_id'] == (
            f"blocks.{uuids['ap_test_entity']}"), f"The config is {config}"
        assert config['members'][0]['config']['data'] == 'entity'
        unlinked = w.get_entity_workflow_config(value, link=False)
        assert unlinked['members'][0]['linked_id'] is None
        for invalid in ('', 'nocolons', 'x:blocks:ap-no-such-uuid'):
            assert w.get_entity_workflow_config(invalid) == {}, (
                f"{invalid!r} gave a config")

    with _wf._scratch(), ui.feature(F + 'compute_workflow()'):
        assert w.compute_workflow(_text('T', 'hi {{ who }}'),
                                  params={'who': 'Al'}) == 'hi Al'
        wf = _wf._make(main, _config(_member(1, _text('A', 'given'))))
        assert w.compute_workflow({}, workflow=wf) == 'given', (
            "A given workflow wasn't run")
        assert _wf._messages(wf) == [('1', 'block', 'given')], (
            f"The chat has {_wf._messages(wf)}")
