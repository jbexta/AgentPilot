from PySide6.QtCore import Qt

from gui.gui_utils.tree_dialog import TreeDialog
from gui.tests import _load_mirror

_wf = _load_mirror('plugins.workflows.widgets.workflow_settings')
FEATURE = 'Plugins/workflows/Member settings/Agent'


def test_agent_settings(main, ui):
    _, ws, row_id = _wf._open_workflow(main, ui, [
        _wf._member('1', 'user', 20, 64, name='You'),
        _wf._member('2', 'agent', 100, 80)])
    settings = _wf._member_settings(ui, ws, 'AgentSettings')

    def saved(key):
        return (_wf._saved_member(row_id, '2') or {}).get(key)
    try:
        with ui.feature(FEATURE):
            tabs = ui.run_on_main(lambda: [settings.content.tabText(i)
                                           for i in range(settings.content.count())])
            assert tabs == ['Messages', 'Preload', 'Tools', 'Computer Use', 'Voice'], tabs

        with ui.feature(f'{FEATURE}/messages'):
            ui.click_tab(settings.content, 'Messages')
            page = settings.pages['Messages']
            assert ui.run_on_main(lambda: page.model_wgt.isVisible()
                                  and not page.max_messages_wgt.isVisible())
            _wf._type(ui, page.sys_msg_wgt.widget, 'You are a test agent.')
            _wf._wait_saved(ui, row_id, '2', 'chat.sys_msg', 'You are a test agent.')
            ui.click_widget(page.max_messages_tgl)
            _wf._wait_saved(ui, row_id, '2', 'chat.max_messages', 10)
            assert ui.run_on_main(page.max_messages_wgt.isVisible), (
                "Checking Max messages didn't show its value")
            ui.click_widget(page.display_markdown_wgt)
            _wf._wait_saved(ui, row_id, '2', 'chat.display_markdown', False)

        with ui.feature(f'{FEATURE}/preload'):
            ui.click_tab(settings.content, 'Preload')
            preload = settings.pages['Preload']
            ui.click_widget(preload.tree_buttons.inner_widget.btn_add)
            ui.wait_until(lambda: len(saved('chat.preload.data') or []) == 1,
                          message="Adding a preload message didn't save it")
            row = saved('chat.preload.data')[0]
            assert (row['content'], row['type']) == ('', 'Normal'), f"New preload row is {row}"

        with ui.feature(f'{FEATURE}/tools'):
            ui.click_tab(settings.content, 'Tools')
            tools = settings.pages['Tools']
            _add_tool(ui, tools)
            ui.wait_until(lambda: len(saved('tools.data') or []) == 1,
                          message="Adding a tool didn't save it")
            ui.run_on_main(lambda: tools.tree.setCurrentItem(tools.tree.topLevelItem(0)))
            ui.click_widget(tools.tree_buttons.inner_widget.btn_delete)
            ui.wait_until(lambda: saved('tools.data') == [],
                          message="Deleting the tool didn't save it")
    finally:
        _wf._remove_rows(main, ui)


def _add_tool(ui, tree):
    """Pick the first saved tool from the Add button's picker."""
    ui.click_widget(tree.tree_buttons.inner_widget.btn_add)
    picker = ui.wait_for_modal(TreeDialog)

    def first_tool():
        items = picker.tree_widget.findItems('', Qt.MatchContains | Qt.MatchRecursive)
        return next((i.text(0) for i in items if i.data(0, Qt.UserRole) != 'folder'), None)
    name = ui.run_on_main(first_tool)
    assert name, "The tool picker lists no tools"
    ui.click_tree_item_cell(picker.tree_widget, name, 0, double=True)
    ui.wait_until(lambda: not picker.isVisible(),
                  message="The tool picker stayed open after choosing a tool")
    return name
