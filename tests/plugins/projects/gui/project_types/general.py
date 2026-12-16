"""A General project's tabs, on a temp project in a temp folder."""
import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QInputDialog, QMessageBox

from gui.tests import _load_mirror
from utils import sql

pg = _load_mirror('plugins.projects.gui.pages.projects')


def _tab_names(tabs):
    return [tabs.content.tabText(i) for i in range(tabs.content.count())]


def _add_named(ui, tree, name, title, label):
    """Click ``tree``'s Add button and enter ``name``, checking the
    dialog's title and label. A None name cancels."""
    pg._show_tree(ui, tree)
    ui.click_widget(tree.tree_buttons.inner_widget.btn_add)
    dialog = ui.wait_for_modal(QInputDialog)
    assert ui.run_on_main(lambda: (dialog.windowTitle(), dialog.labelText())) == (
        title, label)
    if name is None:
        ui.press('esc')
    else:
        ui.type_text(name)
        ui.press('enter')
    ui.wait_until(lambda: not dialog.isVisible(), message="The dialog didn't close")


def test_general_project(main, ui):
    with pg._temp_project(main, ui) as (page, project_id, path):
        view = page.config_widget
        side, bottom = view.widgets[1], view.widgets[2]

        with ui.feature('Plugins/projects/Project types/General'):
            assert ui.run_on_main(lambda: (_tab_names(side), _tab_names(bottom))) == (
                ['Files', 'Context'],
                ['Chat', 'Tasks', 'Skills', 'Blocks'])
                # ['Chat', 'Tasks', 'Skills', 'Blocks', 'Plans'])
            fields = ui.run_on_main(lambda: [f['key'] for f in view.widgets[0].schema])
            assert fields == ['working_dir', '_PROJECT_TYPE'], fields

        _task_steps(ui, bottom, project_id)
        _block_steps(main, ui, page, bottom, project_id)
        _chat_steps(ui, page, bottom, project_id, path)


def _task_steps(ui, bottom, project_id):
    other = sql.execute("INSERT INTO tasks (name, kind) VALUES (?, ?)",
                        ('ZZ other task', 'PROJECT:999999'))
    kind = f'PROJECT:{project_id}'
    tree = ui.run_on_main(lambda: bottom.pages['Tasks'])
    try:
        with ui.feature('Plugins/projects/Project tasks/add task'):
            ui.click_tab(bottom.content, 'Tasks')
            _add_named(ui, tree, 'ZZ task', 'Add Task',
                       'Enter a name for the task:')
            ui.wait_until(lambda: sql.get_scalar(
                "SELECT id FROM tasks WHERE kind = ? AND name = ?",
                (kind, 'ZZ task')), message="The task wasn't added")
            ui.wait_until(lambda: 'ZZ task' in ui.tree_names(tree.tree),
                          message="The task isn't listed")

        with ui.feature('Plugins/projects/Project tasks'):
            ui.run_on_main(lambda: tree.load())
            names = ui.tree_names(tree.tree)
            assert 'ZZ task' in names and 'ZZ other task' not in names, names

        with ui.feature('Plugins/projects/Project tasks/cancel add'):
            count = sql.get_scalar("SELECT COUNT(*) FROM tasks WHERE kind = ?",
                                   (kind,))
            _add_named(ui, tree, None, 'Add Task',
                       'Enter a name for the task:')
            assert sql.get_scalar("SELECT COUNT(*) FROM tasks WHERE kind = ?",
                                  (kind,)) == count
    finally:
        sql.execute("DELETE FROM tasks WHERE id = ?", (other,))


def _block_steps(main, ui, page, bottom, project_id):
    blocks = bottom.pages['Blocks']
    other = sql.execute("INSERT INTO blocks (name, kind) VALUES (?, ?)",
                        ('ZZ other block', 'PROJECT:999999'))
    try:
        with ui.feature('Plugins/projects/Project blocks/add block'):
            ui.click_tab(bottom.content, 'Blocks')
            _add_named(ui, blocks, 'ZZ block', 'Add Block', 'Enter a name for the block:')
            ui.wait_until(lambda: sql.get_scalar(
                "SELECT id FROM blocks WHERE kind = ? AND name = 'ZZ block'",
                (f'PROJECT:{project_id}',)), message="The block wasn't added")
            names = ui.tree_names(blocks.tree)
            assert 'ZZ block' in names and 'ZZ other block' not in names, names

        with ui.feature('Plugins/projects/Project blocks'):
            assert ui.run_on_main(bottom.block_maps.isVisible), (
                "The block maps aren't shown under the blocks")

        write = bottom.block_maps.widgets[0].tree_buttons.inner_widget.btn_write
        with ui.feature('Plugins/projects/Project blocks/block maps without maps'):
            ui.click_widget(write)
            ui.wait_until(lambda: 'No block maps to write.' in pg._notifications(main),
                          message="Write didn't say there are no block maps")

        with ui.feature('Plugins/projects/Project blocks/block maps confirm'):
            config = pg._project_config(project_id)
            config['block_maps.data'] = [
                {'block': 'zz:blocks:00000000-0000-0000-0000-000000000000',
                 'path': 'zz_out.md'}]
            sql.execute("UPDATE projects SET config = ? WHERE id = ?",
                        (json.dumps(config), project_id))
            ui.run_on_main(page.on_item_selected)
            ui.click_widget(write)
            box = ui.wait_for_modal(QMessageBox)
            assert ui.run_on_main(box.text) == 'Write 1 block map(s)?'
            ui.confirm(QMessageBox.No)
            path = pg._project_config(project_id)['working_dir']
            assert not (Path(path) / 'zz_out.md').exists(), "No wrote the block map"
    finally:
        sql.execute("DELETE FROM blocks WHERE id = ?", (other,))


def _chat_steps(ui, page, bottom, project_id, path):
    chats = bottom.pages['Chat']
    kind = f'PROJECT:{project_id}'
    (path / 'src').mkdir()
    (path / 'src' / 'app.py').write_text('print()\n')
    (path / 'README.md').write_text('readme\n')
    edits = {
        'ZZ chat A': [f'{path}/src/app.py', f'{path}/README.md'],
        'ZZ chat B': [f'{path}/src/app.py'],
    }
    for name, paths in edits.items():
        context_id = sql.execute(
            "INSERT INTO contexts (name, kind) VALUES (?, ?)", (name, kind))
        sql.execute(
            "INSERT INTO contexts_messages (context_id, member_id, role, msg) "
            "VALUES (?, '1', 'agent_tool', ?)",
            (context_id, json.dumps({'kind': 'edit', 'paths': paths})))

    def groups(item=None):
        """The file folders, as {name: (sub-folders, chat names)}."""
        parent = item or chats.tree.invisibleRootItem()
        found = {}
        for i in range(parent.childCount()):
            child = parent.child(i)
            if child.data(0, Qt.UserRole) == 'file_group_folder':
                found[child.text(0)] = groups(child)
            elif item is not None:
                found['chats'] = sorted([*found.get('chats', []), child.text(0)])
        return found

    buttons = chats.tree_buttons.inner_widget
    ui.click_tab(bottom.content, 'Chat')
    pg._show_tree(ui, chats)
    ui.run_on_main(chats.load)
    with ui.feature('Plugins/projects/Chats/group by file'):
        assert not ui.run_on_main(buttons.btn_group_directories.isVisible)
        ui.click_widget(buttons.btn_group_by_file)
        ui.wait_until(lambda: groups(), message="Group by file added no folders")
        assert ui.run_on_main(groups) == {
            'src': {'app.py': {'chats': ['ZZ chat A', 'ZZ chat B']}},
            'README.md': {'chats': ['ZZ chat A']},
        }, ui.run_on_main(groups)
        names = ui.tree_names(chats.tree)
        assert names[-2:] == ['ZZ chat B', 'ZZ chat A'], "The chats aren't listed after"
        assert ui.run_on_main(buttons.btn_group_directories.isVisible)

    with ui.feature('Plugins/projects/Chats/group directories'):
        ui.click_widget(buttons.btn_group_directories)
        ui.wait_until(lambda: 'app.py' in groups(),
                      message="Group directories didn't flatten the folders")
        assert set(ui.run_on_main(groups)) == {'app.py', 'README.md'}
        ui.click_widget(buttons.btn_group_directories)
        ui.wait_until(lambda: 'src' in groups(), message="Ungrouping didn't restore src")

    with ui.feature('Plugins/projects/Chats/chats that edited a file'):
        ui.click_tab(page.config_widget.widgets[1].content, 'Files')
        files = pg._files(page)
        pg._file_menu(ui, files, path / 'README.md', 'Show chats that edited')
        ui.wait_until(chats.all_chats_btn.isVisible,
                      message="'All chats' didn't show")
        assert 'README.md' in ui.run_on_main(chats.all_chats_btn.text)
        assert ui.run_on_main(groups) == {'README.md': {'chats': ['ZZ chat A']}}
        ui.click_widget(chats.all_chats_btn)
        ui.wait_until(lambda: not chats.all_chats_btn.isVisible(),
                      message="'All chats' didn't hide")
        assert {'ZZ chat A', 'ZZ chat B'} <= set(ui.tree_names(chats.tree))

    ui.click_widget(buttons.btn_group_by_file)
    ui.wait_until(lambda: not groups(), message="Group by file didn't turn off")
