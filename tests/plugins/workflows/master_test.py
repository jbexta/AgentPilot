"""The Master Test: one workflow using every workflow feature that fits in
a single run, built in the chat page's workflow editor like a user would,
run by sending a message, then checked member by member."""
import json
from collections import defaultdict

from PySide6.QtWidgets import QSlider

from gui import system
from gui.gui_utils.library_dialog import LibraryDialog
from gui.tests import _load_mirror
from utils import sql
from utils.filesystem import get_application_path

_wf = _load_mirror('plugins.workflows.members.workflow')
_ws = _load_mirror('plugins.workflows.widgets.workflow_settings')
_gc = _load_mirror('plugins.workflows.members.git.git_checkpoint')
_chat = _load_mirror('plugins.workflows.pages.chat')
E = 'Plugins/workflows/Engine/'
M = 'Plugins/workflows/Members/'
REPLY = 'Dummy test response.'
NOTIF = 'AP master notification'
UNREACHABLE = [('hidden', 'UNREACHABLE')]
# The row picked from the list of an Add menu type that has one.
LIST_ITEMS = {'Text': 'Empty text block', 'Code': 'Empty code block',
              'Prompt': 'Empty prompt block', 'Agent': 'Empty agent'}
# The code of the example code_* blocks
STATS = """import statistics

raw = workflow.params.get('numbers') or '4, 8, 15, 16, 23, 42'
numbers = [float(n) for n in raw.split(',') if n.strip()]
return (f'count {len(numbers)}, mean {statistics.mean(numbers):.2f}, '
        f'median {statistics.median(numbers):g}, '
        f'stdev {statistics.stdev(numbers):.2f}')"""
COUNTED = ('blocks', 'entities', 'tasks', 'contexts')
APP_COUNTS = f"""counts = {{
    table: sql.get_scalar(f'SELECT COUNT(*) FROM {{table}}')
    for table in {COUNTED}
}}
return json.dumps(counts, indent=2)"""


def T(data, **settings):
    return 'Text', {'data': data, **settings}


def _when(condition):
    return {'conditional': True, 'condition': condition}


def _media(member_id, label, ext, feature):
    path = f'/tmp/ap_test.{ext}'
    return (member_id, 4, label, {'browse.path': path}, {1: {}}, feature,
            [(label.lower(), json.dumps({'filepath': path}))])


def _xy(col, row):
    """The scene point of a member in column ``col``, row ``row``."""
    return 40 + 90 * col, 40 + 65 * row


def _rows(repo):
    """The members as ``(id, column, add, settings, inputs, features,
    expected)``, in the order they're added. ``add`` is the Add menu label,
    ``settings`` the config set in its settings, ``inputs`` maps each
    source to its connection's settings, and ``expected`` is what the
    member saves (a str is one block message), checked as ``features``."""
    user, a = {1: {}}, {2: {}}
    git = {'directory': repo}
    env = dict(sql.get_results("SELECT name, id FROM environments"))
    return [
        (2, 1, *T('{{ you_1 }}!', name='A'), user, M + 'Text', 'go!'),
        (3, 5, *T('{{ a_2 }}b'), a, E + 'Running', 'go!b'),
        (4, 1, *T('{{ early_5 }}+late'), {5: {}},
         E + 'Running/dependency order', 'early+late'),
        (5, 2, *T('early', name='Early'), user, (), 'early'),
        (6, 1, 'Iterate', {}, user, E + 'Running/empty outputs',
         [('hidden', '')]),
        (7, 5, *T('after'), {6: {}}, M + 'Iterator', 'after'),
        (8, 1, *T("{% if topic == 'cats' %}meow{% endif %}"
                  "{% for i in range(3) %}{{ i }}{% endfor %}"),
         user, E + 'Templates', 'meow012'),
        (9, 1, *T('two', **{'group.output_placeholder': 'Greeting'}),
         user, (), 'two'),
        (10, 5, *T('{{ a_2 }} {{ greeting }}'), {2: {}, 9: {}},
         E + 'Templates/member outputs', 'go! two'),
        (11, 1, *T('{{ topic }}! {{ folder }}'), user,
         E + 'Templates/params', f'cats! {get_application_path()}/f'),
        (12, 1, *T('[{{ ap_test_block }}]'), user, E + 'Templates/blocks',
         '[B!]'),
        (13, 1, *T("{{ ap_test_greet(who='Bob') }}, "
                   "{{ ap_test_greet(who) }}"), user,
         E + 'Templates/block params', 'Hi Bob, Hi Ann'),
        (14, 2, *T('## {{ ap_test_doc }}'), user,
         E + 'Templates/block headers', '## Title\n### Sub\ntext'),
        (15, 2, *T('{{ ap_test_var }}'), user, E + 'Templates/variables',
         'V'),
        (16, 2, *T('a {{ ap_no_such_name }} b'), user,
         E + 'Templates/unknown names', 'a {{ ap_no_such_name }} b'),
        (17, 2, 'Code', {'data': 'return topic.upper() + "{{ topic }}"'},
         user, (M + 'Code', M + 'Code/params', M + 'Code/not templated',
                E + 'Params'), 'CATS{{ topic }}'),
        (18, 2, 'Code', {}, user, M + 'Code/empty code', 'No code provided'),
        (19, 2, 'Code', {'environment': env['Workflow only'], 'data': STATS},
         user, M + 'Code/examples',
         'count 6, mean 18.00, median 15.5, stdev 13.49'),
        (20, 2, 'Prompt', {'data': 'Name a {{ topic }}'}, user, M + 'Prompt',
         REPLY),
        (21, 3, 'Agent', {'name': 'Bob',
                          'chat.sys_msg': 'You are {{ char_name }}'},
         user, M + 'Agent/reply', [('assistant', REPLY)]),
        (22, 3, 'Query', {'method': 'Scalar', 'query': "SELECT '{{ topic }}'"},
         user, M + 'Query', [('sys', 'cats')]),
        (23, 3, 'Query', {'query': 'SELEC nonsense'}, user, (), None),
        (24, 5, *T('after query'), {23: {}}, M + 'Query/errors',
         'after query'),
        (25, 3, 'State',
         {'variable': ' ap_test_set ', 'value': '{{ topic }}!'},
         user, M + 'Set Variable', [('sys', 'Set `ap_test_set` to: cats!')]),
        (26, 5, 'Condition', {'expression': (
            'input_member.output == "go!" && a_2 == "go!" '
            '&& params.topic == "cats" && members["2"].type == "text"')},
         a, M + 'Condition', [('hidden', 'true')]),
        (27, 7, *T('true branch'), {26: {}},
         E + 'Conditions/condition branches', 'true branch'),
        (28, 7, *T('false branch'), {26: {'branch': 'False'}},
         (E + 'Conditions/condition branches',
          E + 'Conditions/unreachable members'), UNREACHABLE),
        (29, 8, *T('after false'), {28: {}},
         E + 'Conditions/unreachable members', UNREACHABLE),
        (30, 5, *T('yes'), {2: _when('input_member.output == "go!"')},
         E + 'Conditions/conditional inputs', 'yes'),
        (31, 5, *T('two'), {2: _when('count(a_2, "o") == 1')},
         E + 'Conditions/count()', 'two'),
        (32, 5, *T('three'), {2: _when('count(a_2, "o") == 2')},
         (E + 'Conditions/conditional inputs', E + 'Conditions/count()'),
         UNREACHABLE),
        (33, 6, *T('never'), {2: _when('((')},
         E + 'Conditions/invalid expressions', UNREACHABLE),
        # Grouped from a user (34) and a text (35) in test_master
        (36, 6, 'Group', {'name': 'Nested'}, a,
         E + 'Nested workflows/nested output', 'cats inside'),
        (37, 7, *T('got {{ nested_36 }}'), {36: {}},
         E + 'Nested workflows/nested output', 'got cats inside'),
        (38, 3, 'Text', {'linked': 'ap_test_linked',
                         'group.output_placeholder': 'lnk'}, user,
         E + 'Linked members/resolved at load', 'from item'),
        (39, 3, 'Text', {'linked': 'ap_test_gone'}, user,
         E + 'Linked members/missing item', 'own'),
        (40, 3, 'Wait', {}, user, M + 'Wait',
         [('sys', 'Waited for 1 seconds')]),
        (41, 3, 'Notif', {'text': NOTIF, 'duration': 1500}, user,
         M + 'Notification', [('sys', f'Shown notification: {NOTIF}')]),
        (42, 4, 'Probability', {'probability': 100}, user, (), None),
        (43, 4, 'Probability', {'probability': 0}, user, (), None),
        (44, 4, 'Git Checkpoint', {**git, 'checkpoint_name': 'my point'},
         user, (), None),
        (45, 6, 'Git Checkpoint', {**git, 'checkpoint_name': 'tracked',
                                   'include_untracked': False},
         {44: {}}, (), None),
        (46, 7, 'Git Diff', {**git, 'from': 'my_point'}, {45: {}},
         M + 'Git Diff/no changes', 'No changes.'),
        (47, 7, 'Git Diff', {**git, 'from': 'ap-no-such-point'}, {45: {}},
         M + 'Git Diff/missing checkpoint',
         'No checkpoint `ap-no-such-point` to compare with.'),
        _media(48, 'Image', 'png', M + 'Image/file'),
        _media(49, 'Audio', 'wav', M + 'Audio'),
        _media(50, 'Video', 'mp4', M + 'Video'),
        (51, 4, 'Code', {'environment': env['SQL only'], 'data': APP_COUNTS},
         user, (), None),
        (52, 9, *T('l1'), {1: {}, 53: {'looper': True, 'max_loops': 2}},
         E + 'Loops/max loops', [('block', 'l1')] * 3),
        (53, 10, *T('l2'), {52: {}}, E + 'Loops/max loops',
         [('block', 'l2')] * 3),
    ]


# --- Input ------------------------------------------------------------------

def _find_field(root, leaf):
    """The fields widget under ``root`` holding the field ``leaf``, and
    the field."""
    queue = [root]
    while queue:
        widget = queue.pop(0)
        if hasattr(widget, f'{leaf}_wgt'):
            return widget, getattr(widget, f'{leaf}_wgt')
        queue += getattr(widget, 'widgets', [])
        queue += getattr(widget, 'pages', {}).values()
    raise AssertionError(f"No field {leaf!r} in {type(root).__name__}")


def _set_field(ui, root, key, value, saved):
    """Fill in the field of config ``key`` under ``root``, and wait until
    ``saved()`` is ``value``."""
    leaf = key.split('.')[-1]
    fields, field = ui.run_on_main(lambda: _find_field(root, leaf))
    toggle = getattr(fields, f'{leaf}_tgl', None)
    if toggle is not None and not ui.run_on_main(toggle.isChecked):
        ui.click_widget(toggle)
    inner = getattr(field, 'inner_widget', None)
    if isinstance(value, bool):
        if ui.run_on_main(field.isChecked) != value:
            ui.click_widget(field)
    elif hasattr(field, '_filter_popup'):
        _ws._choose(ui, field, ui.run_on_main(
            lambda: field.itemText(field.findData(value))))
    elif isinstance(inner, QSlider):
        assert value in (0, 100), "A slider can only be set to 0 or 100"
        ui.click_widget(inner)
        ui.press('end' if value else 'home')
    else:
        text = getattr(field, 'path_input', None) or inner or field.widget
        _ws._type(ui, text, str(value))
    ui.wait_until(lambda: saved() == value,
                  message=f"{key} wasn't saved as {value!r}, it's {saved()!r}")


def _configure(ui, ws, member_id, settings, uuids):
    """Click member ``member_id`` and fill in its ``settings``."""
    mcw = ws.member_config_widget

    def open_member():
        _ws._click_member(ui, ws, member_id)
        ui.wait_until(
            lambda: getattr(mcw.config_widget, 'member_id', None) == member_id,
            message=f"Clicking member {member_id} didn't show its settings")
    if settings:
        open_member()
    for key, value in settings.items():
        def saved(key=key):
            return ws.members_in_view[member_id].member_config.get(key)
        root = mcw.config_widget
        if key == 'linked':
            ui.click_widget(mcw.member_header_widget.widgets[0]._TYPE_wgt)
            ui.choose_menu_action('Choose from library')
            library = ui.wait_for_modal(LibraryDialog)
            ui.click_tab(library.tabs, 'Block')
            # Its box, not the middle of its full-width row
            x, y = ui.get_widget_coords(library.link_checkbox, top_left=True)
            ui.click_coords(x + 8, y + 9)
            ui.wait_until(library.link_checkbox.isChecked,
                          message="Clicking Link as reference didn't tick it")
            ui.click_tree_item_cell(library.tabs.currentWidget(), value, 0,
                                    double=True)
            ui.wait_until(lambda: ws.members_in_view[member_id].linked_id
                          == f'blocks.{uuids[value]}',
                          message=f"Member {member_id} wasn't linked")
            open_member()
            continue
        if key == 'name' or key.startswith('group.'):
            # A nested workflow's settings have their own header
            root = getattr(root, 'header_widget', mcw.member_header_widget)
        if key.startswith('group.'):
            button = root.widgets[0].member_options_wgt
            ui.click_widget(button)
            root = ui.wait_until(
                lambda: button.config_widget if button.config_widget
                and button.config_widget.isVisible() else None,
                message="Member options didn't open its popup")
        _set_field(ui, root, key, value, saved)
        if key.startswith('group.'):
            _ws._click_member(ui, ws, member_id)
            ui.wait_until(lambda: not root.isVisible(),
                          message="Clicking away didn't close the popup")


def _connect(ui, ws, source, target, settings):
    """Connect ``source`` to ``target`` and fill in the connection's
    ``settings``."""
    key = (str(source), str(target))
    _ws._connect(ui, ws, *key)
    ui.wait_until(lambda: key in ws.inputs_in_view,
                  message=f"Connecting {key} didn't add the connection")
    if not settings:
        return
    _ws._click_line(ui, ws, key)
    line_settings = _ws._member_settings(ui, ws, 'InputSettings')
    ui.wait_until(lambda: line_settings.input_key == key,
                  message=f"The settings shown aren't those of {key}")
    for name, value in settings.items():
        _set_field(ui, line_settings, name, value,
                   lambda name=name: ws.inputs_in_view[key].config.get(name))


def _add_params(ui, ws, params):
    """Add ``params`` of ``{name: default}`` in the Workflow Params
    panel."""
    panel = ws.workflow_params
    ui.click_widget(_ws._tool(ws, 'workflow_params'))
    ui.wait_until(panel.isVisible, message="The params panel didn't open")
    for row, (name, default) in enumerate(params.items()):
        ui.click_widget(panel.tree_buttons.inner_widget.btn_add)
        for column, text in (('Name', name), ('Default', default)):
            if text:
                ui.click_tree_item_cell(panel.tree, row, column, double=True)
                ui.type_text(text)
                ui.press('enter')
    ui.wait_until(
        lambda: {p['name']: p.get('default', '')
                 for p in ws.get_config().get('params', [])} == params,
        message="The params weren't saved")
    ui.click_widget(_ws._tool(ws, 'workflow_params'))


def _add_nested(ui, ws, member_id, at):
    """Group a new user and text member into a nested workflow, placed at
    ``at``. They take the two ids before ``member_id``."""
    x, y = _xy(7, 6)
    inner_user, inner_text = str(member_id - 2), str(member_id - 1)
    _ws._add(ui, ws, 'User', at=(x, y))
    _ws._add(ui, ws, 'Text', item=LIST_ITEMS['Text'], at=_xy(8, 6))
    _configure(ui, ws, inner_text, {'data': '{{ topic }} inside'}, {})
    _connect(ui, ws, inner_user, inner_text, {})
    _ws._select_rect(ui, ws, x - 60, y - 60, x + 150, y + 60)
    ui.wait_until(lambda: _ws._selected_ids(ws) == {inner_user, inner_text},
                  message="Dragging over the two members didn't select them")
    ui.click_widget(_ws._tool(ws, 'group'))
    _ws._place(ui, ws, at=at)


# --- Test -------------------------------------------------------------------

def test_master(main, ui):
    with _wf._blocks(**{
        'ap test-block': _wf._text('B', 'B!'),
        'ap_test_greet': _wf._text('G', 'Hi {{ who }}'),
        'ap_test_doc': _wf._text('D', '# Title\n## Sub\ntext'),
        'ap_test_linked': _wf._text('L', 'from item'),
        'ap_test_gone': _wf._text('Own', 'own'),
    }) as uuids, _wf._variables() as variables, _gc._repo() as repo:
        ui.run_on_main(lambda: variables.__setitem__('ap_test_var', 'V'))
        head = _gc._git(repo, 'rev-parse', 'HEAD')
        _gc._write(repo, 'a.txt', 'two\n')
        _gc._write(repo, 'new.txt', 'untracked\n')
        _gc._write(repo, 'skip.db', 'excluded\n')
        rows = _rows(repo)
        chat, ws = _ws._open_chat(main, ui, {
            '_TYPE': 'workflow', 'name': 'Master Test', 'inputs': [],
            'params': [], 'members': [
                _ws._member('1', 'user', *_xy(0, 0), name='You')]})
        runs = system.manager.runs
        try:
            _add_params(ui, ws, {'topic': 'cats', 'who': 'Ann',
                                 'folder': '{app_dir}/f', 'blank': ''})
            heights = defaultdict(int)
            for member_id, col, add, settings, *_ in rows:
                at = _xy(col, heights[col])
                heights[col] += 1
                if add == 'Group':
                    _add_nested(ui, ws, member_id, at)
                else:
                    _ws._add(ui, ws, add, item=LIST_ITEMS.get(add), at=at)
                assert str(member_id) in ws.members_in_view, (
                    f"The new {add} isn't member {member_id}")
                _configure(ui, ws, str(member_id), settings, uuids)
            for member_id, _, _, _, inputs, *_ in rows:
                for source, settings in inputs.items():
                    _connect(ui, ws, source, member_id, settings)
            sql.execute("DELETE FROM blocks WHERE name = 'ap_test_gone'")
            ui.run_on_main(system.manager.blocks.load)

            _chat._send(ui, chat, 'go')
            context_id = ui.wait_until(lambda: chat.workflow.context_id,
                                       message="Sending didn't save the chat")
            ui.wait_until(
                lambda: sql.get_scalar(
                    "SELECT COUNT(*) FROM contexts_messages "
                    "WHERE context_id = ? AND member_id = ?",
                    (context_id, str(rows[-1][0]))) == 3
                or runs.errors.get(context_id),
                timeout=90, message="The master workflow didn't finish")
            _chat._wait_idle(ui, chat, context_id)
            assert not runs.errors.get(context_id), (
                f"The run failed: {runs.errors.get(context_id)}")
            wf = chat.workflow
            messages = sql.get_results(
                "SELECT member_id, role, msg, log FROM contexts_messages "
                "WHERE context_id = ? ORDER BY id", (context_id,))
            counts = {table: sql.get_scalar(f'SELECT COUNT(*) FROM {table}')
                      for table in COUNTED}
        finally:
            _chat._drop_chats(
                main, ui, ui.run_on_main(lambda: chat.workflow.context_id))
        got = defaultdict(list)
        for member_id, role, msg, _ in messages:
            got[member_id].append((role, msg))
        logs = {m[0]: json.loads(m[3] or '{}') for m in messages}

        checks = defaultdict(dict)
        for member_id, _, _, _, _, features, expected in rows:
            if isinstance(expected, str):
                expected = [('block', expected)]
            for feature in (features,) if isinstance(features, str) \
                    else features:
                checks[feature][str(member_id)] = expected
        for feature, expected in checks.items():
            with ui.feature(feature):
                for member_id, messages in expected.items():
                    assert got[member_id] == messages, (
                        f"Member {member_id} saved {got[member_id]}, "
                        f"not {messages}")

        with ui.feature(E + 'Params/defaults'):
            params = wf.params
            assert params['who'] == 'Ann' and not params.get('blank')
            assert params['folder'] == f'{get_application_path()}/f'

        with ui.feature(E + 'Params/inherited'):
            assert params['cwd'] == get_application_path()
            assert params['project_name'] == ''
            assert wf.members['36'].params['topic'] == 'cats'

        with ui.feature(E + 'Nested workflows/nested user'):
            inner = {m.config.get('_TYPE'): got[f'36.{i}']
                     for i, m in wf.members['36'].members.items()}
            assert inner['user'] == [], f"The nested user ran: {inner}"
            assert inner['text'] == [('block', 'cats inside')], inner

        with ui.feature(E + 'Workflow/message input'):
            assert 'MESSAGE' in wf.INPUTS, "It has no message input"

        with ui.feature(E + 'Linked members/resolved at load'):
            assert wf.members['38'].config.get(
                'group.output_placeholder') == 'lnk', (
                "The linked member lost its group settings")

        with ui.feature(M + 'Prompt'):
            assert logs['20']['messages'] == [
                {'role': 'user', 'content': 'Name a cats'}]

        with ui.feature(M + 'Agent/reply'):
            assert logs['21']['messages'] == [
                {'role': 'system', 'content': 'You are Bob'},
                {'role': 'user', 'content': 'go'}]

        with ui.feature(M + 'Query/errors'):
            assert got['23'][0][0] == 'error', got['23']

        with ui.feature(E + 'Variables'):
            ui.run_on_main(variables.load)
            assert variables.get('ap_test_set') == 'cats!'

        with ui.feature(M + 'Code/examples/app counts'):
            assert json.loads(got['51'][0][1]) == counts, got['51']

        with ui.feature(M + 'Probability/uniform'):
            assert got['42'][0][1].startswith('Probability: True')
            assert got['43'][0][1].startswith('Probability: False')

        with ui.feature(M + 'Git Checkpoint'):
            def files(commit):
                return _gc._git(repo, 'ls-tree', '--name-only', commit).split()
            commit = got['44'][0][1]
            ref = 'refs/agentpilot/checkpoints/my_point'
            assert _gc._git(repo, 'rev-parse', ref) == commit
            assert files(commit) == ['a.txt', 'new.txt']
            assert files(got['45'][0][1]) == ['a.txt']
            assert _gc._git(repo, 'rev-parse', 'HEAD') == head, (
                "The branch moved")
