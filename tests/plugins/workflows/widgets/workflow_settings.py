import json
import time

import pyautogui
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox

from gui.gui_utils.tree_dialog import TreeDialog
from gui.tests import TEST_INPUT_SPEED, scratch_window
from utils import sql

WF = 'Plugins/workflows/WorkflowSettings'
AGENT = 'ZZ_wf_editor'
# Every row the workflow editor tests add is named with this prefix.
PREFIX = 'ZZ_wf'


def Scaffolded_Test(self, main, ui):
    on_main = ui.run_on_main

    with ui.feature(WF):
        assert on_main(self.header_widget.isVisible), "WorkflowSettings.header_widget should be visible when the widget is mounted in a visible page"
        members = on_main(lambda: dict(self.members_in_view))
        config = on_main(self.get_config)
        assert config['_TYPE'] == 'workflow', f"WorkflowSettings.get_config()['_TYPE'] == {config['_TYPE']!r}, expected 'workflow'"
        assert len(config['members']) == len(members), f"get_config()['members'] has {len(config['members'])} entries but members_in_view has {len(members)}"

        # A workflow that isn't editable (e.g. a task's chat) hides its editor.
        if not self.workflow_editable:
            assert not on_main(self.splitter.isVisible), "A workflow that isn't editable shows its editor"
            return
        if not on_main(self.splitter.isVisible):
            return  # a collapsed chat editor
        params_btn = self.workflow_buttons.inner_widget.btn_workflow_params
        started = on_main(self.workflow_params.isVisible)
        ui.click_widget(params_btn)
        ui.wait_until(lambda: self.workflow_params.isVisible() != started,
                      message="Toggling btn_workflow_params did not change workflow_params visibility")
        ui.click_widget(params_btn)
        ui.wait_until(lambda: self.workflow_params.isVisible() == started,
                      message="Second toggle of btn_workflow_params did not restore workflow_params visibility")


# --- Fixtures ---------------------------------------------------------------

def _member(member_id, member_type, x=40, y=60, linked_id=None, **config):
    """A member entry of a workflow config, placed at (x, y)."""
    return {'id': member_id, 'linked_id': linked_id, 'loc_x': x, 'loc_y': y,
            'config': {'_TYPE': member_type, **config}}


def _input(source_id, target_id, **config):
    return {'source_member_id': source_id, 'target_member_id': target_id,
            'config': config}


def _row_three(inputs=True):
    """A text, a wait and a notification member in a row, the first
    connected to the second."""
    members = [_member('1', 'text', 40, 60, data='old'),
               _member('2', 'wait', 160, 60),
               _member('3', 'notif', 280, 60)]
    return members, [_input('1', '2')] if inputs else []


def _open_workflow(main, ui, members, inputs=(), **extra):
    """Show the test agent, holding a workflow of ``members``, on the Agents
    page. Returns the page, its WorkflowSettings and the agent's row id."""
    page = main.main_pages.pages['agents']
    _remove_rows(main, ui, tables=('entities',))
    config = {'_TYPE': 'workflow', 'name': AGENT, 'members': members,
              'inputs': list(inputs), 'params': [], 'options': {}, **extra}
    sql.execute("INSERT INTO entities (name, kind, config) VALUES (?, 'AGENT', ?)",
                (AGENT, json.dumps(config)))
    row_id = sql.get_scalar("SELECT id FROM entities WHERE name = ?", (AGENT,))
    ui.click_widget(main.main_pages.settings_sidebar.page_buttons['agents'])
    ui.run_on_main(page.load)
    ui.click_tree_item_cell(page.tree, AGENT, 0)
    ws = page.config_widget
    ids = {m['id'] for m in members}
    ui.wait_until(
        lambda: str(page.get_selected_item_id()) == str(row_id)
        and set(ws.members_in_view) == ids,
        message=f"The Agents page didn't show the test workflow of {sorted(ids)}")
    return page, ws, row_id


def _remove_rows(main, ui, tables=('entities', 'blocks', 'tools', 'tasks')):
    """Delete every row of ``tables`` the workflow editor tests added."""
    ui.dismiss_modals()
    for table in tables:
        sql.execute(f"DELETE FROM `{table}` WHERE name LIKE ?", (f'{PREFIX}%',))
    page = main.main_pages.pages['agents']
    if ui.run_on_main(page.isVisible):
        ui.run_on_main(page.load)


def _open_member(main, ui, member_type, settings_class, **config):
    """Show a workflow of one ``member_type`` member and its settings.
    Returns the WorkflowSettings, the agent's row id and the settings."""
    _, ws, row_id = _open_workflow(main, ui, [_member('1', member_type, **config)])
    if ui.run_on_main(ws.view.isVisible):
        _click_member(ui, ws, '1')
    return ws, row_id, _member_settings(ui, ws, settings_class)


def _config(row_id, table='entities'):
    return json.loads(sql.get_scalar(
        f"SELECT config FROM `{table}` WHERE id = ?", (row_id,)))


def _saved_member(row_id, member_id):
    """The saved config of member ``member_id``, or None."""
    return next((m['config'] for m in _config(row_id)['members']
                 if m['id'] == member_id), None)


def _saved_inputs(row_id):
    return {(i['source_member_id'], i['target_member_id']): i['config']
            for i in _config(row_id)['inputs']}


def _wait_saved(ui, row_id, member_id, key, value):
    """Wait until member ``member_id`` is saved with ``key`` = ``value``."""
    ui.wait_until(
        lambda: (_saved_member(row_id, member_id) or {}).get(key) == value,
        timeout=5,
        message=f"Member {member_id} wasn't saved with {key}={value!r}, it has "
                f"{(_saved_member(row_id, member_id) or {}).get(key)!r}")


# --- Input ------------------------------------------------------------------

def _click_member(ui, ws, member_id):
    ellipse = ui.run_on_main(lambda: ws.members_in_view[member_id].member_ellipse)
    ui.click_widget(ellipse)
    ui.wait_until(lambda: ws.members_in_view[member_id].isSelected(),
                  message=f"Clicking member {member_id} didn't select it")


def _member_settings(ui, ws, settings_class):
    """The member settings under the graph, once they're a ``settings_class``."""
    mcw = ws.member_config_widget
    return ui.wait_until(
        lambda: type(mcw.config_widget).__name__ == settings_class
        and mcw.isVisible() and mcw.config_widget,
        message=f"The member settings shown aren't a visible {settings_class}")


def _type(ui, widget, text):
    """Replace the text of an input widget by typing."""
    ui.click_widget(widget)
    ui.hotkey('ctrl', 'a')
    ui.type_text(text)


def _choose(ui, combo, text):
    """Pick ``text`` from a combo field's popup."""
    ui.click_widget(combo)
    ui.wait_until(lambda: combo._filter_popup is not None
                  and combo._filter_popup.isVisible(),
                  message="Clicking the combo didn't open its popup")

    def row_coords():
        view = combo._filter_popup.list_view
        model = view.model()
        index = next((model.index(r, 0) for r in range(model.rowCount())
                      if model.index(r, 0).data() == text), None)
        assert index is not None, f"The combo has no item {text!r}"
        point = view.viewport().mapToGlobal(view.visualRect(index).center())
        return point.x(), point.y()
    ui.click_coords(*ui.run_on_main(row_coords))


def _notified(main, text):
    """Whether a notification containing ``text`` is shown."""
    return any(text in n.label.text()
               for n in main.notification_manager.notifications)


def _tool(ws, name):
    """The toolbar action ``btn_<name>`` of the editor."""
    return getattr(ws.workflow_buttons.inner_widget, f'btn_{name}')


def _scene_coords(ui, ws, x, y):
    """Screen coordinates of the scene point (x, y)."""
    def impl():
        view = ws.view
        view.ensureVisible(QRectF(x - 5, y - 5, 10, 10), 20, 20)
        point = view.viewport().mapToGlobal(view.mapFromScene(QPointF(x, y)))
        return point.x(), point.y()
    return ui.run_on_main(impl)


def _drag(ui, start, end, modifier=None):
    """Press at ``start``, move to ``end`` and release, holding
    ``modifier`` (e.g. 'ctrl') throughout."""
    ui.move_mouse(*start)
    if modifier:
        pyautogui.keyDown(modifier)
    try:
        pyautogui.mouseDown()
        pyautogui.moveTo(*end, duration=0.4)
        pyautogui.mouseUp()
    finally:
        if modifier:
            pyautogui.keyUp(modifier)
    time.sleep(0.3 / TEST_INPUT_SPEED)


def _right_click(ui, x, y):
    ui.move_mouse(x, y)
    pyautogui.rightClick(x, y)
    time.sleep(0.3 / TEST_INPUT_SPEED)


def _select_rect(ui, ws, x1, y1, x2, y2):
    """Rubber band select the scene rectangle (x1, y1)-(x2, y2)."""
    ui.run_on_main(lambda: ws.view.ensureVisible(
        QRectF(x1, y1, x2 - x1, y2 - y1), 10, 10))
    _drag(ui, _scene_coords(ui, ws, x1, y1), _scene_coords(ui, ws, x2, y2))


def _selected_ids(ws):
    return {item.id for item in ws.scene.selectedItems()
            if hasattr(item, 'member_ellipse')}


def _free_spot(ws, half=35, step=10):
    """Screen coordinates of the free spot closest to the middle of the
    graph, with no member within ``half`` of it."""
    viewport = ws.view.viewport()
    center = viewport.rect().center()
    taken = [m.member_ellipse.sceneBoundingRect()
             for m in ws.members_in_view.values()]
    offsets = sorted(
        ((dx, dy) for dx in range(-center.x(), center.x(), step)
         for dy in range(-center.y(), center.y(), step)),
        key=lambda o: o[0] ** 2 + o[1] ** 2,
    )
    for dx, dy in offsets:
        pt = center + QPoint(dx, dy)
        scene_pt = ws.view.mapToScene(pt)
        area = QRectF(scene_pt.x() - half, scene_pt.y() - half, 2 * half, 2 * half)
        if not any(area.intersects(r) for r in taken):
            global_pt = viewport.mapToGlobal(pt)
            return global_pt.x(), global_pt.y()
    return None


def _spot(ui, ws, half=35):
    spot = ui.run_on_main(lambda: _free_spot(ws, half))
    assert spot is not None, "No free spot in the workflow graph"
    return spot


def _place(ui, ws, half=35, at=None):
    """Place the ghost members following the cursor at the scene point
    ``at``, else at a free spot."""
    ui.wait_until(lambda: ws.new_members, message="No ghost member follows the cursor")
    ui.click_coords(*(_scene_coords(ui, ws, *at) if at else _spot(ui, ws, half)))
    ui.wait_until(lambda: not ws.new_members,
                  message="Clicking the graph didn't place the ghost member")


def _add(ui, ws, label, item=None, at=None):
    """Pick ``label`` from the Add menu, and ``item`` from its list if it
    has one, and place it at ``at`` or a free spot."""
    ui.click_widget(_tool(ws, 'add'))
    ui.choose_menu_action(label)
    if item:
        picker = ui.wait_for_modal(TreeDialog)
        ui.click_tree_item_cell(picker.tree_widget, item, 0, double=True)
    _place(ui, ws, at=at)


def _connect(ui, ws, source_id, target_id):
    """Click the output point of ``source_id`` then the input point of
    ``target_id``."""
    out = ui.run_on_main(lambda: ws.members_in_view[source_id].output_point)
    ui.click_coords(*ui.get_widget_coords(out))
    ui.wait_until(lambda: ws.adding_line is not None,
                  message=f"Clicking member {source_id}'s output didn't start a connection")
    inp = ui.run_on_main(lambda: ws.members_in_view[target_id].input_point)
    ui.click_coords(*ui.get_widget_coords(inp))


def _line_coords(ui, ws, key):
    """Screen coordinates of the point nearest the middle of the
    connection ``key`` that isn't covered by another item."""
    def impl():
        line = ws.inputs_in_view[key]
        points = [line.mapToScene(line.path().pointAtPercent(p / 20))
                  for p in sorted(range(1, 20), key=lambda p: abs(p - 10))]
        point = next((p for p in points
                      if ws.scene.itemAt(p, ws.view.transform()) is line),
                     points[0])
        ws.view.ensureVisible(QRectF(point.x() - 5, point.y() - 5, 10, 10), 20, 20)
        global_pt = ws.view.viewport().mapToGlobal(ws.view.mapFromScene(point))
        return global_pt.x(), global_pt.y()
    return ui.run_on_main(impl)


def _click_line(ui, ws, key):
    ui.click_coords(*_line_coords(ui, ws, key))
    ui.wait_until(lambda: ws.inputs_in_view[key].isSelected(),
                  message=f"Clicking the connection {key} didn't select it")


# --- Editor tests -----------------------------------------------------------

def test_toolbar_panels(main, ui):
    members, inputs = _row_three()
    _, ws, row_id = _open_workflow(main, ui, members, inputs)
    toolbar = ws.workflow_buttons.inner_widget
    try:
        with ui.feature(f'{WF}/Toolbar panels/params'):
            ui.click_widget(toolbar.btn_workflow_params)
            ui.wait_until(ws.workflow_params.isVisible,
                          message="Workflow Params didn't show the params panel")
            buttons = ws.workflow_params.tree_buttons.inner_widget
            ui.click_widget(buttons.btn_add)
            ui.wait_until(lambda: len(_config(row_id)['params']) == 1,
                          message="Adding a param didn't save it")
            ui.click_tree_item_cell(ws.workflow_params.tree, 0, 0)
            ui.click_widget(buttons.btn_delete)
            ui.wait_until(lambda: _config(row_id)['params'] == [],
                          message="Deleting the param didn't save it")

        with ui.feature(f'{WF}/Toolbar panels/description'):
            if not ui.run_on_main(toolbar.btn_description.isChecked):
                ui.click_widget(toolbar.btn_description)
            ui.wait_until(ws.workflow_description.isVisible,
                          message="Description didn't show the description panel")
            _type(ui, ws.workflow_description.description_wgt.widget, 'ZZ about')
            ui.wait_until(lambda: _config(row_id)['description'] == 'ZZ about',
                          message="The typed description wasn't saved")

        with ui.feature(f'{WF}/Toolbar panels/options'):
            ui.click_widget(toolbar.btn_workflow_options)
            ui.wait_until(
                lambda: ws.workflow_options.isVisible()
                and not ws.workflow_description.isVisible(),
                message="Opening the options panel didn't close the description panel")
            ui.click_widget(ws.workflow_options.confirm_wgt)
            ui.wait_until(lambda: _config(row_id)['options'].get('confirm') is True,
                          message="Checking Confirm didn't save it in the options")
    finally:
        _remove_rows(main, ui)


def test_add_member(main, ui):
    members, _ = _row_three(inputs=False)
    _, ws, row_id = _open_workflow(main, ui, members[:2])

    def count():
        return len(_config(row_id)['members'])
    try:
        with ui.feature(f'{WF}/Add member/single'):
            _add(ui, ws, 'Wait')
            ui.wait_until(lambda: count() == 3, message="Adding a Wait didn't save it")
            assert _saved_member(row_id, '3')['_TYPE'] == 'wait'

        with ui.feature(f'{WF}/Add member/from a list'):
            ui.click_widget(_tool(ws, 'add'))
            ui.choose_menu_action('Agent')
            picker = ui.wait_for_modal(TreeDialog)

            def blank_row():
                for item in picker.tree_widget.findItems('', Qt.MatchContains | Qt.MatchRecursive):
                    data = item.data(0, Qt.UserRole)
                    if isinstance(data, dict) and json.loads(data.get('config') or '{}').get('_TYPE') == 'agent':
                        return item.text(0)
                return None
            entity = ui.run_on_main(blank_row)
            assert entity is not None, "The agent picker has no blank agent row"
            ui.click_tree_item_cell(picker.tree_widget, entity, 0, double=True)
            ui.wait_until(lambda: not picker.isVisible(),
                          message="The agent picker stayed open after choosing a row")
            _place(ui, ws)
            ui.wait_until(lambda: count() == 4, message="Adding an agent didn't save it")
            assert _saved_member(row_id, '4')['_TYPE'] == 'agent'

        with ui.feature(f'{WF}/Add member/graph menu'):
            before = count()
            _right_click(ui, *_spot(ui, ws))
            ui.choose_menu_action('Add')
            ui.choose_menu_action('Wait')
            _place(ui, ws)
            ui.wait_until(lambda: count() == before + 1,
                          message="Adding from the graph menu didn't save the member")
    finally:
        _remove_rows(main, ui)


def test_select_edit_and_move(main, ui):
    members, inputs = _row_three()
    _, ws, row_id = _open_workflow(main, ui, members, inputs)
    mcw = ws.member_config_widget
    try:
        with ui.feature(f'{WF}/Select member'):
            _click_member(ui, ws, '2')
            _member_settings(ui, ws, 'WaitSettings')
            ui.click_coords(*_spot(ui, ws))
            ui.wait_until(lambda: not _selected_ids(ws) and not mcw.isVisible(),
                          message="Clicking the background didn't clear the selection")

        with ui.feature(f'{WF}/Edit member'):
            _click_member(ui, ws, '1')
            settings = _member_settings(ui, ws, 'TextSettings')
            _type(ui, settings.data_wgt.widget, 'edited text')
            _wait_saved(ui, row_id, '1', 'data', 'edited text')

        with ui.feature(f'{WF}/Move member'):
            _click_member(ui, ws, '3')
            _member_settings(ui, ws, 'NotifSettings')
            ellipse = ui.run_on_main(lambda: ws.members_in_view['3'].member_ellipse)
            centre = ui.run_on_main(lambda: ellipse.sceneBoundingRect().center())
            end = _scene_coords(ui, ws, centre.x(), centre.y() + 80)
            start = ui.get_widget_coords(ellipse)  # the view may have scrolled
            _drag(ui, start, end)

            def saved_loc():
                saved = next(m for m in _config(row_id)['members'] if m['id'] == '3')
                return saved['loc_x'], saved['loc_y']
            ui.wait_until(lambda: abs(saved_loc()[0] - 280) <= 10
                          and abs(saved_loc()[1] - 140) <= 15,
                          message="Dragging the member 80px down didn't save "
                                  "its new position")
    finally:
        _remove_rows(main, ui)


def test_delete(main, ui):
    members, inputs = _row_three()
    _, ws, row_id = _open_workflow(main, ui, members, inputs)
    try:
        with ui.feature(f'{WF}/Delete/confirm'):
            _click_member(ui, ws, '1')
            ui.click_widget(_tool(ws, 'delete'))
            ui.confirm(QMessageBox.Ok)
            ui.wait_until(lambda: _saved_member(row_id, '1') is None,
                          message="Ok didn't delete the member")
            assert _saved_inputs(row_id) == {}, "Deleting a member kept its connection"
    finally:
        _remove_rows(main, ui)


def test_connections(main, ui):
    members = [_member('1', 'text', 40, 60), _member('2', 'agent', 200, 60),
               _member('3', 'wait', 360, 60)]
    _, ws, row_id = _open_workflow(main, ui, members)
    try:
        with ui.feature(f'{WF}/Connections/connect'):
            _connect(ui, ws, '1', '2')
            ui.wait_until(lambda: ('1', '2') in _saved_inputs(row_id),
                          message="Connecting two members didn't save the connection")
            assert not _saved_inputs(row_id)[('1', '2')].get('looper'), (
                "A forward connection is a looper")

        with ui.feature(f'{WF}/Connections/loop back'):
            _connect(ui, ws, '2', '1')
            ui.wait_until(lambda: ('2', '1') in _saved_inputs(row_id),
                          message="Connecting back to an earlier member wasn't saved")
            assert _saved_inputs(row_id)[('2', '1')].get('looper') is True, (
                "A connection back to an earlier member isn't a looper")

        with ui.feature(f'{WF}/Connections/self and duplicate'):
            before = _saved_inputs(row_id)
            for source, target in (('3', '3'), ('1', '2')):
                _connect(ui, ws, source, target)
                time.sleep(0.3)
                ui.press('esc')
            assert _saved_inputs(row_id) == before, "The connections changed"

        with ui.feature(f'{WF}/Connections/select'):
            _click_line(ui, ws, ('1', '2'))
            _member_settings(ui, ws, 'InputSettings')
    finally:
        _remove_rows(main, ui)


def test_copy_and_paste(main, ui):
    members, inputs = _row_three()
    _, ws, row_id = _open_workflow(main, ui, members, inputs)
    clipboard = QApplication.clipboard()
    old_text = ui.run_on_main(clipboard.text)

    def saved_types():
        return sorted(m['config']['_TYPE'] for m in _config(row_id)['members'])
    try:
        with ui.feature(f'{WF}/Copy and paste/toolbar'):
            _select_rect(ui, ws, 20, 40, 230, 130)
            ui.wait_until(lambda: _selected_ids(ws) == {'1', '2'},
                          message="Dragging over two members didn't select both")
            ui.click_widget(_tool(ws, 'copy'))
            ui.wait_until(lambda: clipboard.text().startswith('WORKFLOW_MEMBERS:'),
                          message="Copy didn't put the members on the clipboard")
            ui.click_widget(_tool(ws, 'paste'))
            _place(ui, ws, half=110)
            ui.wait_until(lambda: len(_config(row_id)['members']) == 5,
                          message="Pasting two members didn't save them")
            assert saved_types() == ['notif', 'text', 'text', 'wait', 'wait'], saved_types()
            pasted = {m['config']['_TYPE']: m['id'] for m in _config(row_id)['members']
                      if m['id'] in ('4', '5')}
            assert (pasted.get('text'), pasted.get('wait')) in _saved_inputs(row_id), (
                f"The pasted members aren't connected: {list(_saved_inputs(row_id))}")
    finally:
        ui.run_on_main(lambda: clipboard.setText(old_text))
        _remove_rows(main, ui)


def test_group_and_explode(main, ui):
    members, inputs = _row_three()
    _, ws, row_id = _open_workflow(main, ui, members, inputs)

    def saved_types():
        return sorted(m['config']['_TYPE'] for m in _config(row_id)['members'])
    try:
        with ui.feature(f'{WF}/Group'):
            _select_rect(ui, ws, 20, 40, 230, 130)
            ui.wait_until(lambda: _selected_ids(ws) == {'1', '2'},
                          message="Dragging over two members didn't select both")
            ui.click_widget(_tool(ws, 'group'))
            _place(ui, ws)
            ui.wait_until(lambda: saved_types() == ['notif', 'workflow'],
                          message="Group didn't replace the members with a workflow")
            group = next(m['config'] for m in _config(row_id)['members']
                         if m['config']['_TYPE'] == 'workflow')
            assert len(group['inputs']) == 1, (
                f"The group's connections are {group['inputs']}")

        with ui.feature(f'{WF}/Explode'):
            group_id = next(m['id'] for m in _config(row_id)['members']
                            if m['config']['_TYPE'] == 'workflow')
            _click_member(ui, ws, group_id)
            ui.wait_until(_tool(ws, 'explode').isEnabled,
                          message="Explode isn't enabled for a nested workflow")
            ui.click_widget(_tool(ws, 'explode'))
            _place(ui, ws, half=160)
            ui.wait_until(lambda: saved_types() == ['notif', 'text', 'wait'],
                          message="Explode didn't replace the workflow with its members")
            ids = {m['config']['_TYPE']: m['id'] for m in _config(row_id)['members']}
            assert (ids['text'], ids['wait']) in _saved_inputs(row_id), (
                "Explode didn't keep the connection between the members")
    finally:
        _remove_rows(main, ui)


def test_nested_workflow(main, ui):
    nested = {'members': [_member('1', 'text', 40, 60, data='inner'),
                          _member('2', 'wait', 160, 60)], 'inputs': []}
    members = [_member('1', 'wait', 40, 60),
               _member('2', 'workflow', 160, 60, name='Inner', **nested)]
    _, ws, row_id = _open_workflow(main, ui, members)
    try:
        with ui.feature(f'{WF}/Nested workflow'):
            _click_member(ui, ws, '2')
            inner = _member_settings(ui, ws, 'WorkflowSettings')
            ui.wait_until(lambda: set(inner.members_in_view) == {'1', '2'},
                          message="The nested workflow's editor doesn't show its members")
            _click_member(ui, inner, '1')
            ui.wait_until(lambda: inner.compact_mode_back_button.isVisible()
                          and ws.view.isHidden(),
                          message="Selecting a nested member didn't show 'Close edit mode'")
            settings = _member_settings(ui, inner, 'TextSettings')
            _type(ui, settings.data_wgt.widget, 'nested edit')

            def saved():
                group = _saved_member(row_id, '2') or {}
                return next((m['config'].get('data') for m in group.get('members', [])
                             if m['id'] == '1'), None)
            ui.wait_until(lambda: saved() == 'nested edit', timeout=5,
                          message="Editing a nested member didn't save it in the workflow")
            ui.click_widget(inner.compact_mode_back_button.btn_back)
            ui.wait_until(lambda: not ws.view.isHidden(),
                          message="'Close edit mode' didn't show the parent graph again")
    finally:
        _remove_rows(main, ui)


def test_compact_view(main, ui):
    _, ws, row_id = _open_workflow(main, ui, [_member('1', 'user', 20, 64, name='You'),
                                              _member('2', 'agent', 100, 80)])
    header = ws.header_widget.widgets[0]
    try:
        with ui.feature(f'{WF}/Compact view'):
            assert ui.run_on_main(ws.view.isHidden), "A user and an agent show the graph"
            _member_settings(ui, ws, 'AgentSettings')
            assert ui.run_on_main(header.member_options_wgt.isVisible), (
                "The compact header doesn't show the member options")
            _add(ui, ws, 'Wait')
            ui.wait_until(lambda: len(_config(row_id)['members']) == 3
                          and ws.view.isVisible(),
                          message="A third member didn't show the graph")
    finally:
        _remove_rows(main, ui)


def test_save_as(main, ui):
    members, inputs = _row_three()
    _, ws, row_id = _open_workflow(main, ui, members, inputs)

    def save_as(label, name):
        ui.click_widget(_tool(ws, 'save_as'))
        ui.choose_menu_action(label)
        ui.wait_for_modal(QInputDialog)
        ui.type_text(name)
        ui.press('enter')
    try:
        with ui.feature(f'{WF}/Save as/task'):
            name = f'{PREFIX}_saved_task'
            save_as('Save as Task', name)

            def saved():
                config = sql.get_scalar(
                    "SELECT config FROM tasks WHERE name = ?", (name,))
                return config and len(json.loads(config)['members']) == 3
            ui.wait_until(saved, message="Save as task didn't add the task")

        with ui.feature(f'{WF}/Save as/name already exists'):
            save_as('Save as Agent', AGENT)
            ui.wait_until(lambda: _notified(main, 'Name already exists'),
                          message="Saving as a taken agent name didn't say so")
            assert sql.get_scalar("SELECT COUNT(*) FROM entities WHERE name = ?", (AGENT,)) == 1
    finally:
        _remove_rows(main, ui)


def test_header(main, ui):
    members, inputs = _row_three()
    _, ws, row_id = _open_workflow(main, ui, members, inputs,
                                   linked_id='blocks.zz-missing')
    header = ws.header_widget.widgets[0]
    try:
        with ui.feature(f'{WF}/Header/name'):
            _type(ui, header.name_wgt.widget, f'{PREFIX}_renamed')
            ui.wait_until(lambda: sql.get_scalar("SELECT name FROM entities WHERE id = ?",
                                                 (row_id,)) == f'{PREFIX}_renamed',
                          timeout=5, message="Editing the name didn't rename the agent")

        with ui.feature(f'{WF}/Header/unlink workflow'):
            link = ui.wait_until(lambda: ws.header_widget.widgets[0].link_wgt.isVisible()
                                 and ws.header_widget.widgets[0].link_wgt,
                                 message="A linked workflow shows no unlink button")
            ui.click_widget(link)
            ui.confirm(QMessageBox.Yes)
            ui.wait_until(lambda: ws.linked_id is None and 'linked_id' not in _config(row_id),
                          message="Yes didn't unlink the workflow")
    finally:
        _remove_rows(main, ui)


def test_linked_member(main, ui):
    sql.execute("INSERT INTO blocks (name, config) VALUES (?, ?)",
                (f'{PREFIX}_link_src', json.dumps({'_TYPE': 'text', 'data': 'from source'})))
    block_uuid = sql.get_scalar("SELECT uuid FROM blocks WHERE name = ?", (f'{PREFIX}_link_src',))
    members = [_member('1', 'text', 40, 60, linked_id=f'blocks.{block_uuid}', data='stale'),
               _member('2', 'wait', 160, 60)]
    try:
        _, ws, row_id = _open_workflow(main, ui, members)
        with ui.feature(f'{WF}/Linked member'):
            _click_member(ui, ws, '1')
            settings = _member_settings(ui, ws, 'TextSettings')
            assert ui.run_on_main(settings.data_wgt.get_value) == 'from source', (
                "A linked member doesn't show its source's config")
            _type(ui, settings.data_wgt.widget, 'to source')

            def source_data():
                return json.loads(sql.get_scalar("SELECT config FROM blocks WHERE uuid = ?",
                                                 (block_uuid,))).get('data')
            ui.wait_until(lambda: source_data() == 'to source', timeout=5,
                          message="Editing a linked member didn't save its source")
            header = ws.member_config_widget.member_header_widget.widgets[0]
            link = ui.wait_until(lambda: header.link_wgt.isVisible() and header.link_wgt,
                                 message="A linked member shows no unlink button")
            ui.click_widget(link)
            ui.confirm(QMessageBox.Yes)
            ui.wait_until(
                lambda: next(m for m in _config(row_id)['members'] if m['id'] == '1')['linked_id'] is None,
                message="Unlinking the member didn't save it")
    finally:
        _remove_rows(main, ui)


def test_member_header(main, ui):
    members = [_member('1', 'user', 40, 60), _member('2', 'text', 160, 60),
               _member('3', 'wait', 280, 60)]
    _, ws, row_id = _open_workflow(main, ui, members)
    mcw = ws.member_config_widget

    def fields():
        return mcw.member_header_widget.widgets[0]
    try:
        with ui.feature(f'{WF}/Member header/name'):
            _click_member(ui, ws, '2')
            _member_settings(ui, ws, 'TextSettings')
            _type(ui, ui.run_on_main(lambda: fields().name_wgt.widget), 'ZZ member')
            _wait_saved(ui, row_id, '2', 'name', 'ZZ member')

        with ui.feature(f'{WF}/Member header/member options'):
            button = ui.run_on_main(lambda: fields().member_options_wgt)
            ui.click_widget(button)
            popup = ui.wait_until(lambda: button.config_widget is not None
                                  and button.config_widget.isVisible()
                                  and button.config_widget,
                                  message="Member options didn't open its popup")
            ui.click_widget(popup.hide_bubbles_wgt)
            _wait_saved(ui, row_id, '2', 'group.hide_bubbles', True)
            ui.dismiss_modals()
    finally:
        _remove_rows(main, ui)


def test_not_editable(main, ui):
    from plugins.workflows.widgets.workflow_settings import WorkflowSettings
    config = {'_TYPE': 'workflow', 'name': 'Read only', 'inputs': [],
              'members': [_member('1', 'user'), _member('2', 'agent', 100)]}

    def build(window):
        ws = WorkflowSettings(window, workflow_editable=False)
        ws.load_config(config)
        ws.load()
        return ws
    with scratch_window(main, build) as ws:
        with ui.feature(f'{WF}/Not editable'):
            assert ui.run_on_main(ws.splitter.isHidden), "A read-only workflow shows its editor"
            assert ui.run_on_main(ws.header_widget.widgets[0].name_wgt.widget.isReadOnly), (
                "A read-only workflow's name can be edited")


def test_graph_navigation(main, ui):
    members, inputs = _row_three()
    _, ws, row_id = _open_workflow(main, ui, members, inputs)
    try:
        with ui.feature(f'{WF}/Graph navigation/pan'):
            bars = (ws.view.horizontalScrollBar(), ws.view.verticalScrollBar())

            def scroll():
                return tuple(bar.value() for bar in bars)
            before = ui.run_on_main(scroll)
            x, y = _spot(ui, ws)
            _drag(ui, (x, y), (x - 100, y - 80), modifier='ctrl')
            ui.wait_until(lambda: scroll() != before,
                          message="Ctrl+dragging the graph didn't scroll it")
    finally:
        _remove_rows(main, ui)


def test_agent_visualisation(main, ui):
    members = [_member('1', 'text', 40, 60, name='Intro'),
               _member('2', 'workflow', 160, 60, name='Inner',
                       members=[_member('1', 'wait', 40, 60, name='Pause')], inputs=[])]
    inputs = [_input('1', '2'), _input('2', '1', looper=True)]
    _, ws, _ = _open_workflow(main, ui, members, inputs)
    try:
        with ui.feature(f'{WF}/agent_visualisation()'):
            _click_member(ui, ws, '1')
            text = ui.run_on_main(ws.agent_visualisation)
            for line in ('        - 1 | text | Intro (selected)',
                         '        - 2 | workflow | Inner',
                         '            - 1 | wait | Pause',
                         '        - 1 -> 2', '        - 2 -> 1 (looper)'):
                assert line in text.splitlines(), f"{line!r} isn't in:\n{text}"
    finally:
        _remove_rows(main, ui)


# Member type, settings class, feature, field, typed text, key, saved value
MEMBER_SETTINGS = (
    ('code', 'CodeSettings', 'Code',
     lambda s: s.data_wgt.widget, 'echo zz', 'data', 'echo zz'),
    ('condition', 'ConditionSettings', 'Condition',
     lambda s: s.widgets[0].expression_wgt.widget, 'x > 1',
     'expression', 'x > 1'),
    ('prompt', 'PromptSettings', 'Prompt',
     lambda s: s.data_wgt.widget, 'Summarise zz', 'data', 'Summarise zz'),
    ('text', 'TextSettings', 'Text',
     lambda s: s.data_wgt.widget, 'zz after', 'data', 'zz after'),
    ('user', 'UserSettings', 'User',
     lambda s: s.message_template_wgt.widget, 'zz {{ topic }}',
     'info.message_template', 'zz {{ topic }}'),
    ('state', 'SetVariableSettings', 'Set variable',
     lambda s: s.variable_wgt.widget, 'zz_var', 'variable', 'zz_var'),
    ('git_diff', 'GitDiffSettings', 'Git diff',
     lambda s: s.from_wgt.widget, 'zz_point', 'from', 'zz_point'),
    ('git_checkpoint', 'GitCheckpointSettings', 'Git checkpoint',
     lambda s: s.checkpoint_name_wgt.widget, 'zz_point',
     'checkpoint_name', 'zz_point'),
    ('live_agent', 'LiveAgentSettings', 'Live agent',
     lambda s: s.sys_msg_wgt.widget, 'Be brief zz',
     'live.sys_msg', 'Be brief zz'),
    ('wait', 'WaitSettings', 'Wait',
     lambda s: s.widgets[0].duration_wgt.inner_widget, '42', 'duration', 42),
)


def test_member_settings(main, ui):
    try:
        for member_type, cls, feature, field, text, key, value in (
                MEMBER_SETTINGS):
            _, row_id, settings = _open_member(main, ui, member_type, cls)
            with ui.feature(f'Plugins/workflows/Member settings/{feature}'):
                _type(ui, field(settings), text)
                _wait_saved(ui, row_id, '1', key, value)
    finally:
        _remove_rows(main, ui)


# --- Chat tests -------------------------------------------------------------

def _open_chat(main, ui, config=None):
    """Show a new chat of ``config`` with its workflow editor open."""
    chat = main.main_pages.pages['chat']
    ui.click_widget(main.main_pages.settings_sidebar.page_buttons['chat'])
    ui.run_on_main(lambda: chat.new_context(config=config))
    ws = chat.workflow_settings
    if not ui.run_on_main(ws.splitter.isVisible):
        ui.click_widget(ws.header_widget.btn_collapse)
        ui.wait_until(ws.splitter.isVisible, message="The chat's editor didn't open")
    return chat, ws


def _close_chat(main, ui):
    chat = main.main_pages.pages['chat']
    ui.dismiss_modals()
    ui.run_on_main(lambda: chat.new_context())
    sql.execute("DELETE FROM contexts WHERE name LIKE ?", (f'{PREFIX}%',))


def test_chat_header(main, ui):
    chat, ws = _open_chat(main, ui)
    config = json.dumps({'_TYPE': 'workflow', 'inputs': [], 'members': [
        _member('1', 'user', 20, 64, name='You'), _member('2', 'agent', 100, 80)]})
    for name in ('a', 'b'):
        sql.execute("INSERT INTO contexts (name, kind, config) VALUES (?, 'CHAT', ?)",
                    (f'{PREFIX}_chat_{name}', config))
    first, last = (sql.get_scalar("SELECT id FROM contexts WHERE name = ?", (f'{PREFIX}_chat_{n}',))
                   for n in ('a', 'b'))
    bar = ws.header_widget.context_bar

    def click(button):
        ui.hover_widget(ws.header_widget)
        ui.click_widget(button)
    try:
        ui.run_on_main(lambda: chat.goto_context(first))
        ui.wait_until(lambda: chat.workflow.context_id == first,
                      message="The test chat didn't open")

        with ui.feature(f'{WF}/Chat header/title'):
            _type(ui, bar.title_label, f'{PREFIX}_chat_title')
            ui.wait_until(lambda: sql.get_scalar("SELECT name FROM contexts WHERE id = ?",
                                                 (first,)) == f'{PREFIX}_chat_title',
                          message="Editing the title didn't rename the chat")

        with ui.feature(f'{WF}/Chat header/previous and next'):
            click(bar.btn_next_context)
            ui.wait_until(lambda: chat.workflow.context_id == last,
                          message="Next didn't open the next chat")
            click(bar.btn_prev_context)
            ui.wait_until(lambda: chat.workflow.context_id == first,
                          message="Previous didn't open the previous chat")

        with ui.feature(f'{WF}/Chat header/collapse'):
            button = ws.header_widget.btn_collapse
            ui.click_widget(button)
            ui.wait_until(lambda: not ws.splitter.isVisible(),
                          message="The settings button didn't hide the editor")
            ui.click_widget(button)
            ui.wait_until(ws.splitter.isVisible,
                          message="The settings button didn't show the editor again")
    finally:
        _close_chat(main, ui)


def test_view_options(main, ui):
    chat, ws = _open_chat(main, ui)
    buttons = ws.workflow_buttons
    try:
        with ui.feature(f'{WF}/View options'):
            for _ in range(2):
                before = ui.run_on_main(lambda: buttons.show_hidden_bubbles)
                ui.click_widget(_tool(ws, 'view'))
                ui.choose_menu_action('Show hidden bubbles')
                ui.wait_until(
                    lambda: ws.get_config()['options']['show_hidden_bubbles']
                    is (not before),
                    message="'Show hidden bubbles' didn't toggle the option")
    finally:
        _close_chat(main, ui)


def test_next_member_highlight(main, ui):
    chat, ws = _open_chat(main, ui)
    try:
        with ui.feature(f'{WF}/Next member highlight'):
            ui.wait_until(
                lambda: [i for i, m in ws.members_in_view.items()
                         if not m.highlight_background.isHidden()] == ['1'],
                message="The user, who runs next in a new chat, isn't highlighted")
    finally:
        _close_chat(main, ui)
