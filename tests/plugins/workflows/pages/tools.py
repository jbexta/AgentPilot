from PySide6.QtCore import Qt

from gui.tests import _load_mirror
from utils import sql

h = _load_mirror('plugins.workflows.pages.__init__')
APP_TOOL = 'config_db_tree_select_item'


def test_tools(main, ui):
    page = h.open_page(main, ui, 'tools')

    with ui.feature('Plugins/workflows/Pages/Tools'):
        h.select(page, ui, 'Bash')
        tool = page.config_widget
        ui.wait_until(lambda: tool.workflow_settings.isVisible()
                      and tool.input_widget.isVisible(),
                      message="The tool's editor and chat aren't shown")

    with ui.feature('Plugins/workflows/Pages/Tools/tool folders'):
        rows = sql.get_results("""
            SELECT t.id, f.name FROM tools t JOIN folders f ON f.id = t.folder_id
            WHERE f.type = 'tools'""")
        assert rows, "No tool is in a folder"
        shown = ui.run_on_main(lambda: [
            page.tree.items_mapping[tool_id].parent().text(0)
            for tool_id, _ in rows])
        assert shown == [name for _, name in rows], (
            "The tools aren't shown in their folders")

    with ui.feature('Plugins/workflows/Pages/Tools/app tools'):
        assert ui.run_on_main(lambda: _groups(page, APP_TOOL)) == [
            'config_db_tree', 'Application'], (
            f"{APP_TOOL} isn't under Application/config_db_tree")

    with ui.feature('Plugins/workflows/Pages/Tools/app tools/details'):
        h.select(page, ui, APP_TOOL)
        method = page.method_widget
        ui.wait_until(lambda: method.isVisible()
                      and not page.config_widget.isVisible(),
                      message="The app tool's details aren't shown")
        description, code = ui.run_on_main(lambda: (
            method.description_wgt.get_value(), method.code_wgt.get_value()))
        assert description == 'Select an item in the tree and open its config'
        assert code.startswith('@llm_tool(') and 'def select_item(' in code, (
            "The app tool's code isn't shown")
        assert ui.run_on_main(lambda: (
            method.description_wgt.widget.isReadOnly(),
            method.code_wgt.widget.isReadOnly())) == (True, True), (
            "The app tool's details are editable")

    with ui.feature('Plugins/workflows/Pages/Tools/app tools/not deletable'):
        ui.click_widget(page.tree_buttons.inner_widget.btn_delete)
        assert ui.run_on_main(lambda: h.open_dialog()) is None, (
            "Deleting an app tool asked to confirm")
        assert APP_TOOL in ui.tree_names(page.tree), "The app tool was removed"

    h.select(page, ui, 'Bash')
    ui.wait_until(lambda: page.config_widget.isVisible()
                  and not page.method_widget.isVisible(),
                  message="Selecting a tool didn't show its editor again")


def _groups(page, name):
    """The names of the groups holding the row ``name``, innermost first."""
    item = next(i for i in page.tree.findItems(
        name, Qt.MatchExactly | Qt.MatchRecursive))
    names = []
    while (item := item.parent()) is not None:
        names.append(item.text(0))
    return names
