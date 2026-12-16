from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from gui.tests import _load_mirror
from utils import sql

h = _load_mirror('plugins.workflows.pages.__init__')
BLOCK = 'ZZ_block'
CHILD = 'ZZ_block_child'


def test_blocks_grouped_by_project(main, ui):
    page = h.open_page(main, ui, 'blocks')
    try:
        _clean_up(ui, page)
        with ui.feature('Plugins/workflows/Pages/Blocks'):
            h.add_item(page, ui, BLOCK)
            ui.wait_until(lambda: _row(BLOCK) and page.get_selected_item_id()
                          == _row(BLOCK)[0],
                          message="Add didn't add and select the block")
            ui.wait_until(lambda: page.config_widget.workflow_settings
                          .isVisible(), message="The block's editor isn't shown")
            _clean_up(ui, page)

        with ui.feature('Plugins/workflows/Pages/Blocks/grouped by project'):
            project_id, project_name = sql.get_results(
                "SELECT id, name FROM projects LIMIT 1", return_type='tuple')
            kind = f'PROJECT:{project_id}'
            sql.execute("INSERT INTO blocks (name, kind) VALUES (?, ?)",
                        (BLOCK, kind))
            sql.execute("INSERT INTO blocks (name, kind) VALUES (?, '')",
                        (CHILD,))
            ui.run_on_main(page.load)
            assert ui.run_on_main(lambda: _group_of(page, _row(BLOCK)[0])) == (
                kind, project_name), "A project block isn't under its project"
            assert ui.run_on_main(lambda: page.tree.items_mapping[
                _row(CHILD)[0]].parent()) is None, (
                "A block without a kind isn't at the top level")
    finally:
        _clean_up(ui, page)


def test_blocks_sub_blocks(main, ui):
    page = h.open_page(main, ui, 'blocks')
    try:
        _clean_up(ui, page)
        h.add_item(page, ui, BLOCK)
        ui.wait_until(lambda: BLOCK in ui.tree_names(page.tree),
                      message="Add didn't add the block")

        with ui.feature('Plugins/workflows/Pages/Blocks/sub-blocks/add'):
            h.context_action(page, ui, BLOCK, 'Add sub-item')
            h.answer_prompt(ui, CHILD)
            ui.wait_until(lambda: _row(CHILD), message="No sub-block added")
            parent_id, parent_kind = _row(BLOCK)[:2]
            assert _row(CHILD)[1:] == (parent_kind, parent_id), (
                f"The sub-block isn't under {BLOCK!r} with its kind")
            ui.wait_until(lambda: _is_nested(page, _row(CHILD)[0], parent_id),
                          message="The sub-block isn't nested in the tree")

        with ui.feature('Plugins/workflows/Pages/Blocks/sub-blocks/delete parent'):
            h.select(page, ui, BLOCK)
            ui.click_widget(page.tree_buttons.inner_widget.btn_delete)
            box = ui.wait_for_modal(QMessageBox)
            assert 'This item has children' in ui.run_on_main(box.text), (
                "Deleting a parent doesn't mention its children")
            ui.confirm(QMessageBox.No)
            assert _row(BLOCK) and _row(CHILD), "Cancelling deleted a block"
    finally:
        _clean_up(ui, page)


def _group_of(page, block_id):
    """``(kind, label)`` of the kind group holding the block."""
    item = page.tree.items_mapping[block_id].parent()
    while item is not None and item.data(0, Qt.UserRole) != 'kind_folder':
        item = item.parent()
    return (item.data(1, Qt.UserRole), item.text(0)) if item else None


def _is_nested(page, child_id, parent_id):
    items = page.tree.items_mapping
    return (child_id in items and parent_id in items
            and items[child_id].parent() is items[parent_id])


def _row(name):
    """``(id, kind, parent_id)`` of the block ``name``."""
    return sql.get_results(
        "SELECT id, kind, parent_id FROM blocks WHERE name = ?", (name,),
        return_type='tuple')


def _clean_up(ui, page):
    ui.dismiss_modals()
    sql.execute("DELETE FROM blocks WHERE name LIKE 'ZZ_block%'")
    ui.run_on_main(page.load)
