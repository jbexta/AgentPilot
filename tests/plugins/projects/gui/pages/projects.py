import json
import os
import shutil
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import shiboken6
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox

from gui import system
from gui.gui_utils.helpers import get_project_type_class
from gui.tests import _load_mirror
from plugins.projects.gui.project_types.general import GeneralProject
from plugins.projects.utils import worktrees
from plugins.projects.utils.new_project_dialog import NewProjectDialog
from plugins.projects.utils.new_project_type_dialog import NewProjectTypeDialog
from utils import sql

TEST_PROJECT = 'ZZ_test_project'
TEST_FOLDER = 'ZZ_test_project_folder'
TEMP_PROJECT = 'ZZ_temp_project'

fx = _load_mirror('plugins.projects.utils.vcs')


def Scaffolded_Test(self, main, ui):
    """The test project is created in the default projects directory. A
    step that needs a fresh one starts with ``_clean_up``."""
    def chat_ids():
        return sql.get_results("SELECT id FROM contexts WHERE kind = ?",
                               (f'PROJECT:{project_id}',), return_type='list')

    with ui.feature('Plugins/projects/Application project'):
        _clean_up(self, ui)
        assert ui.tree_names(self.tree)[0] == 'Agent Pilot', "Agent Pilot isn't first"
        ui.click_tree_item_cell(self.tree, 'Agent Pilot', 0)
        ui.wait_until(lambda: _is_type(self, 'application'),
                      message="Agent Pilot didn't load an ApplicationProject")

    with ui.feature('Plugins/projects/New project/defaults'):
        _clean_up(self, ui)
        dialog = _open_dialog(self, ui)
        assert _dialog_state(ui, dialog) == ('', 'Create', False, False, 'general')

    with ui.feature('Plugins/projects/New project/clone mode'):
        ui.click_widget(dialog.clone_btn)
        assert _dialog_state(ui, dialog) == ('', 'Clone', True, False, 'general')
        ui.click_widget(dialog.url_edit)
        ui.type_text('https://github.com/owner/zz-repo.git')
        ui.wait_until(lambda: dialog.name_edit.text() == 'zz-repo',
                      message="Repository URL didn't fill in the name")
        assert _dialog_state(ui, dialog) == ('', 'Clone', True, True, 'general')
        ui.click_widget(dialog.empty_btn)
        assert _dialog_state(ui, dialog)[1:3] == ('Create', False)

    with ui.feature('Plugins/projects/New project/cancel'):
        ui.click_widget(dialog.cancel_btn)
        ui.wait_until(lambda: _dialog_closed(self), message="Cancel didn't close")
        assert _project_id('zz-repo') is None, "Cancel added a project"

    with ui.feature('Plugins/projects/New project/name validation'):
        _clean_up(self, ui)
        dialog = _open_dialog(self, ui)
        path = os.path.join(ui.run_on_main(lambda: dialog.projects_dir), TEST_PROJECT)
        ui.click_widget(dialog.name_edit)
        for name in ('a/b', '..'):
            ui.hotkey('ctrl', 'a')
            ui.type_text(name)
            assert _dialog_state(ui, dialog)[0] == "The name can't contain slashes."
        ui.hotkey('ctrl', 'a')
        ui.type_text(TEST_PROJECT)
        assert _dialog_state(ui, dialog)[:4] == ('', 'Create', False, True)

    with ui.feature('Plugins/projects/New project/create'):
        ui.click_widget(dialog.create_btn)
        project_id = ui.wait_until(_project_id, message="Create didn't add it")
        assert os.path.isdir(path), f"Create didn't make {path}"
        config = _project_config(project_id)
        assert (config['working_dir'], config['_PROJECT_TYPE']) == (path, 'general')
        ui.wait_until(lambda: self.get_selected_item_id() == project_id,
                      message="Create didn't select the new project")

    with ui.feature('Plugins/projects/New project/name already exists'):
        dialog = _open_dialog(self, ui)
        ui.click_widget(dialog.name_edit)
        ui.type_text(TEST_PROJECT)
        assert _dialog_state(ui, dialog)[0] == 'A folder with this name already exists.'

    with ui.feature('Plugins/projects/Project view/loads the project'):
        _clean_up(self, ui)
        path = _project_config(_create_project(self, ui))['working_dir']
        ui.wait_until(lambda: _is_type(self, 'general'),
                      message="The project didn't load a GeneralProject")
        assert ui.run_on_main(lambda: _tab(self)) == 'Chat'
        assert ui.run_on_main(lambda: (
            self.config_widget.get_config()['working_dir'],
            str(self.config_widget.widgets[1].pages['Files'].root_directory),
        )) == (path, path), "Path field or Files tree isn't the project's folder"

    with ui.feature('Plugins/projects/Project view/tab kept between projects'):
        _clean_up(self, ui)
        _create_project(self, ui)
        ui.click_tab(self.config_widget.widgets[2].content, 'Tasks')
        for name, project_type in (('Agent Pilot', 'application'), (TEST_PROJECT, 'general')):
            ui.click_tree_item_cell(self.tree, name, 0)
            ui.wait_until(lambda: _is_type(self, project_type),
                          message=f"{name!r} didn't load a {project_type} project")
            assert ui.run_on_main(lambda: _tab(self)) == 'Tasks', f"{name!r} changed tab"

    with ui.feature('Plugins/projects/Project type/switch to website'):
        _clean_up(self, ui)
        project_id = _create_project(self, ui)
        _choose_type(self, ui, project_id, 'website')

    with ui.feature('Plugins/projects/Project type/switch back to general'):
        _choose_type(self, ui, project_id, 'general')

    with ui.feature('Plugins/projects/Chats/new chat'):
        _clean_up(self, ui)
        project_id = _create_project(self, ui)
        chats = ui.run_on_main(lambda: self.config_widget.widgets[2].pages['Chat'])
        ui.click_tab(self.config_widget.widgets[2].content, 'Chat')
        _click_new_chat(ui, chats)
        draft_id = ui.wait_until(lambda: chat_ids() and chat_ids()[0],
                                 message="New chat wasn't added")
        ui.wait_until(lambda: chats.get_selected_item_id() == draft_id,
                      message="New chat wasn't selected")

    with ui.feature('Plugins/projects/Chats/empty draft is reused'):
        _click_new_chat(ui, chats)
        assert chat_ids() == [draft_id], f"Draft not reused: {chat_ids()}"

    with ui.feature('Plugins/projects/Chats/belong to their project'):
        missing_id = draft_id + 1000
        assert ui.run_on_main(lambda: self.context_rows([draft_id, missing_id])) == [
            (draft_id, project_id)]

    with ui.feature('Plugins/projects/Folders/add'):
        _clean_up(self, ui)
        ui.click_widget(self.tree_buttons.inner_widget.btn_new_folder)
        ui.wait_for_modal(QInputDialog)
        ui.type_text(TEST_FOLDER)
        ui.press('enter')
        ui.wait_until(lambda: TEST_FOLDER in ui.tree_names(self.tree),
                      message="New Folder didn't add the folder")

    with ui.feature('Plugins/projects/Folders/delete'):
        _delete_folder(self, ui)

    with ui.feature('Plugins/projects/Project tabs'):
        _clean_up(self, ui)
        _create_project(self, ui)
        ui.test_widgets(self.config_widget, main)

    with ui.feature('Plugins/projects/Delete project/cancel'):
        _clean_up(self, ui)
        path = _project_config(_create_project(self, ui))['working_dir']
        box = _open_delete_box(self, ui)
        assert ui.run_on_main(lambda: (
            TEST_PROJECT in box.text(), box.informativeText(), box.checkBox().isChecked(),
        )) == (True, os.path.realpath(path), False)
        ui.confirm(QMessageBox.Cancel)
        assert _project_id() and os.path.isdir(path), "Cancel deleted the project"

    with ui.feature('Plugins/projects/Delete project/with its folder'):
        _clean_up(self, ui)
        path = _project_config(_create_project(self, ui))['working_dir']
        _delete_project(self, ui)
        ui.wait_until(lambda: TEST_PROJECT not in ui.tree_names(self.tree),
                      message="Delete didn't remove the row")
        ui.wait_until(lambda: not os.path.exists(path), timeout=10,
                      message="Delete didn't remove the project's folder")

    with ui.feature('Plugins/projects/Delete project/folder can\'t be deleted'):
        _clean_up(self, ui)
        parent = tempfile.mkdtemp()
        try:
            with _temp_project(main, ui, path=os.path.join(parent, 'gone')) as (
                    _, project_id, _):
                box = _open_delete_box(self, ui, project_id)
                assert ui.run_on_main(
                    lambda: (box.checkBox(), box.informativeText())) == (None, ''), (
                    "A missing folder can be deleted")
                ui.confirm(QMessageBox.Cancel)
                assert _project_config(project_id), "Cancel deleted the project"
        finally:
            shutil.rmtree(parent, ignore_errors=True)
        ui.click_tree_item_cell(self.tree, 'Agent Pilot', 0)
        app_id = sql.get_scalar("SELECT id FROM projects WHERE name = 'Agent Pilot'")
        box = _open_delete_box(self, ui, app_id)
        assert ui.run_on_main(box.checkBox) is None, "The app's folder can be deleted"
        ui.confirm(QMessageBox.Cancel)
        assert sql.get_scalar("SELECT id FROM projects WHERE id = ?", (app_id,))

    with ui.feature('Plugins/projects/New project/location'):
        dialog = _open_dialog(self, ui)
        projects_dir = ui.run_on_main(lambda: dialog.projects_dir)

        def shown(path):
            home = os.path.expanduser('~')
            if path.startswith(home + os.sep):
                path = '~' + path[len(home):]
            return f'Location: {path}'
        assert ui.run_on_main(dialog.location_lbl.text) == shown(projects_dir + os.sep)
        ui.click_widget(dialog.name_edit)
        ui.type_text('zz-where')
        assert ui.run_on_main(dialog.location_lbl.text) == shown(
            os.path.join(projects_dir, 'zz-where'))

    with ui.feature('Plugins/projects/New project/name typed by hand is kept'):
        ui.click_widget(dialog.clone_btn)
        ui.click_widget(dialog.url_edit)
        ui.type_text('https://example.com/owner/other.git')
        assert ui.run_on_main(dialog.name_edit.text) == 'zz-where', (
            "The URL replaced a typed name")
        ui.click_widget(dialog.cancel_btn)
        ui.wait_until(lambda: _dialog_closed(self), message="Cancel didn't close")

    with ui.feature('Plugins/projects/New project/new project type'):
        dialog = _open_dialog(self, ui)
        type_dialog = _choose_new_type(ui, dialog)
        assert ui.run_on_main(dialog.type_combo.currentData) == 'general', (
            "Choosing < NEW > didn't keep the previous type")

    with ui.feature('Plugins/projects/New project type dialog/needs a name or description'):
        assert not ui.run_on_main(type_dialog.create_btn.isEnabled)
        ui.click_widget(type_dialog.description_edit)
        ui.type_text('Sites')
        ui.wait_until(type_dialog.create_btn.isEnabled,
                      message="A description didn't enable Create")
        ui.hotkey('ctrl', 'a')
        ui.press('backspace')
        ui.wait_until(lambda: not type_dialog.create_btn.isEnabled(),
                      message="Clearing the description didn't disable Create")
        ui.click_widget(type_dialog.name_edit)
        ui.type_text('ZZ Type')
        ui.wait_until(type_dialog.create_btn.isEnabled,
                      message="A name didn't enable Create")

    with ui.feature('Plugins/projects/New project/new project type added'):
        ui.click_widget(type_dialog.create_btn)
        ui.wait_until(lambda: dialog.type_combo.currentText() == 'ZZ Type',
                      message="The new type wasn't added and selected")
        assert ui.run_on_main(lambda: dialog.new_type_name) == 'ZZ Type'

    with ui.feature('Plugins/projects/New project type dialog/cancel'):
        type_dialog = _choose_new_type(ui, dialog)
        ui.click_widget(type_dialog.cancel_btn)
        ui.wait_until(lambda: not shiboken6.isValid(type_dialog)
                      or not type_dialog.isVisible(),
                      message="Cancel didn't close the dialog")
        assert ui.run_on_main(dialog.type_combo.currentText) == 'ZZ Type'

    with ui.feature('Plugins/projects/New project/new project type replaced'):
        type_dialog = _choose_new_type(ui, dialog)
        ui.click_widget(type_dialog.name_edit)
        ui.type_text('ZZ Other')
        ui.click_widget(type_dialog.create_btn)
        ui.wait_until(lambda: dialog.type_combo.currentText() == 'ZZ Other',
                      message="The second new type wasn't selected")
        names = ui.run_on_main(lambda: [
            dialog.type_combo.itemText(i) for i in range(dialog.type_combo.count())])
        assert 'ZZ Type' not in names, "The earlier new type wasn't replaced"
        ui.click_widget(dialog.cancel_btn)

    with fx._isolated_git():
        _clone_steps(self, ui)

    with ui.feature('Plugins/projects/Project view/unknown type'):
        with _temp_project(main, ui, 'zz_missing', expect=GeneralProject):
            assert any("'zz_missing' not found" in text for text in _notifications(main)), (
                "No warning about the missing type")

    with ui.feature('Plugins/projects/Project view/path edited'):
        moved_to = tempfile.mkdtemp(prefix='zz_moved_')
        try:
            with _temp_project(main, ui) as (page, project_id, _):
                field = ui.run_on_main(
                    lambda: page.config_widget.widgets[0].working_dir_wgt.path_input)
                ui.click_widget(field)
                ui.hotkey('ctrl', 'a')
                ui.type_text(moved_to)
                ui.wait_until(
                    lambda: _project_config(project_id)['working_dir'] == moved_to,
                    message="The new path wasn't saved")
                ui.wait_until(
                    lambda: str(page.config_widget.widgets[1].pages['Files'].root_directory)
                    == moved_to, message="The Files tree didn't move to the new path")
        finally:
            shutil.rmtree(moved_to, ignore_errors=True)


def test_feature_groups(main, ui):
    """A light check of each projects feature that groups others."""
    def keys(view):
        return ui.run_on_main(
            lambda: [field['key'] for field in view.widgets[0].schema])

    with ui.feature('Plugins/projects/Project types'):
        names = system.manager.modules.get_modules_in_folder(
            module_type='Project_types')
        assert {'general', 'website', 'android', 'application',
                'plugin'} <= set(names), names
        assert all(issubclass(get_project_type_class(name), GeneralProject)
                   for name in names), names

    with ui.feature('Plugins/projects/New project'):
        page = _goto_projects(main, ui)
        _clean_up(page, ui)
        config = _project_config(_create_project(page, ui))
        assert config['_PROJECT_TYPE'] == 'general', config
        assert os.path.isdir(config['working_dir'])
        _clean_up(page, ui)

    with _temp_project(main, ui) as (page, project_id, path):
        view = page.config_widget
        with ui.feature('Plugins/projects/Project view'):
            assert ui.run_on_main(lambda: (
                str(_files(page).root_directory),
                view.widgets[1].content.tabText(0),
                view.widgets[2].content.tabText(0),
            )) == (str(path), 'Files', 'Chat')

        with ui.feature('Plugins/projects/Chats'):
            ui.click_tab(view.widgets[2].content, 'Chat')
            _click_new_chat(ui, view.widgets[2].pages['Chat'])
            chat = ui.wait_until(
                lambda: sql.get_scalar(
                    "SELECT id FROM contexts WHERE kind = ?",
                    (f'PROJECT:{project_id}',)),
                message="New chat didn't add a chat to the project")
            assert system.manager.projects.get_context_cwd(chat) == str(path)

        with ui.feature('Plugins/projects/New project type dialog'):
            ui.click_widget(ui.run_on_main(
                lambda: view.widgets[0]._PROJECT_TYPE_wgt))
            ui.choose_menu_action('< NEW >')
            dialog = ui.wait_for_modal(NewProjectTypeDialog)
            ui.click_widget(dialog.cancel_btn)
            ui.wait_until(lambda: not dialog.isVisible(),
                          message="Cancel didn't close the dialog")
            assert _project_config(project_id)['_PROJECT_TYPE'] == 'general'

        with ui.feature('Plugins/projects/Project type'):
            _choose_type(page, ui, project_id, 'website')

        with ui.feature('Plugins/projects/Project types/Website'):
            assert {'web_stack', 'web_port', 'web_https', 'web_run'} <= set(
                keys(page.config_widget))

        with ui.feature('Plugins/projects/Folders'):
            folder_id = sql.execute(
                "INSERT INTO folders (name, type) VALUES (?, 'projects')",
                (TEST_FOLDER,))
            try:
                sql.execute("UPDATE projects SET folder_id = ? WHERE id = ?",
                            (folder_id, project_id))
                ui.run_on_main(page.load)
                ui.click_tree_item_cell(page.tree, TEMP_PROJECT, 0)
                ui.wait_until(lambda: page.get_selected_item_id()
                              == project_id,
                              message="The project in the folder didn't open")
                assert ui.run_on_main(
                    lambda: page.tree.currentItem().parent().text(0)
                ) == TEST_FOLDER, "The project isn't in its folder"
            finally:
                sql.execute("DELETE FROM folders WHERE id = ?", (folder_id,))
                sql.execute("UPDATE projects SET folder_id = NULL "
                            "WHERE id = ?", (project_id,))
                ui.run_on_main(page.load)

        with ui.feature('Plugins/projects/Delete project'):
            ui.click_tree_item_cell(page.tree, TEMP_PROJECT, 0)
            _open_delete_box(page, ui, project_id)
            ui.confirm(QMessageBox.Ok)
            ui.wait_until(lambda: _project_config(project_id) is None,
                          message="Delete didn't delete the project")
            assert path.is_dir(), "The folder was deleted unticked"

    with ui.feature('Plugins/projects/Project types/Android'):
        with _temp_project(main, ui, 'android') as (page, _, _):
            assert keys(page.config_widget)[-2:] == [
                'android_run', 'android_stop']

    with ui.feature('Plugins/projects/Worktrees'), fx._isolated_git():
        root = fx._repo()
        chat = sql.execute("INSERT INTO contexts (name, kind, cwd) "
                           "VALUES ('zz_groups', 'CHAT', ?)", (str(root),))
        try:
            fx._run(worktrees.create(chat, root, 'zz_groups', 'Last commit'))
            path = root / '.agentpilot' / 'zz_groups'
            assert worktrees.get(chat) and path.is_dir()
            fx._run(worktrees.remove_from_chat(chat))
            assert not path.exists() and worktrees.get(chat) is None
            assert sql.get_scalar("SELECT cwd FROM contexts WHERE id = ?",
                                  (chat,)) == str(root)
        finally:
            sql.execute("DELETE FROM contexts WHERE id = ?", (chat,))
            fx._remove(root)


def _clone_steps(self, ui):
    source = fx._repo({'readme.md': 'cloned\n'})
    try:
        with ui.feature('Plugins/projects/New project/clone'):
            _clean_up(self, ui)
            dialog = _open_dialog(self, ui)
            ui.click_widget(dialog.clone_btn)
            ui.click_widget(dialog.url_edit)
            ui.type_text(str(source))
            name = source.name
            assert ui.run_on_main(dialog.name_edit.text) == name
            path = os.path.join(ui.run_on_main(lambda: dialog.projects_dir), name)
            ui.click_widget(dialog.create_btn)
            project_id = ui.wait_until(lambda: _project_id(name), timeout=30,
                                       message="Clone didn't add the project")
            try:
                assert _project_config(project_id)['working_dir'] == path
                assert Path(path, 'readme.md').read_text() == 'cloned\n'
                assert Path(path, '.git').is_dir()
                ui.wait_until(lambda: self.get_selected_item_id() == project_id,
                              message="Clone didn't select the new project")
                # A projects dir owned by another user (e.g. a VM share)
                # asks to trust the clone
                if subprocess.run(['git', '-C', path, 'rev-parse'],
                                  capture_output=True).returncode:
                    ui.wait_for_modal()
                    ui.dismiss_modals()
            finally:
                ui.click_tree_item_cell(self.tree, 'Agent Pilot', 0)
                sql.execute("DELETE FROM projects WHERE id = ?", (project_id,))
                ui.run_on_main(self.load)
                shutil.rmtree(path, ignore_errors=True)

        with ui.feature('Plugins/projects/New project/clone failure'):
            dialog = _open_dialog(self, ui)
            ui.click_widget(dialog.clone_btn)
            ui.click_widget(dialog.url_edit)
            ui.type_text(f'{source}_zz_missing')
            ui.click_widget(dialog.create_btn)
            ui.wait_until(lambda: not dialog.error_lbl.isHidden(), timeout=30,
                          message="A failed clone showed no error")
            error = ui.run_on_main(dialog.error_lbl.text)
            assert 'does not exist' in error and error[0].isupper(), error
            assert ui.run_on_main(lambda: (
                dialog.isVisible(), dialog.url_edit.isEnabled(),
                dialog.create_btn.isEnabled())) == (True, True, True)
            assert _project_id(f'{source.name}_zz_missing') is None
            ui.click_widget(dialog.cancel_btn)
            ui.wait_until(lambda: _dialog_closed(self), message="Cancel didn't close")
    finally:
        fx._remove(source)


def _choose_new_type(ui, dialog):
    """Pick `< NEW >` from the dialog's type list, and return the New
    Project Type dialog it opens."""
    _choose_combo_row(ui, dialog.type_combo, '< NEW >')
    return ui.wait_for_modal(NewProjectTypeDialog)


def _choose_combo_row(ui, combo, text):
    """Open a QComboBox and click its row labelled ``text``."""
    ui.click_widget(combo)
    view = ui.run_on_main(combo.view)
    ui.wait_until(view.isVisible, message="The combo's list didn't open")

    def coords():
        row = combo.findText(text)
        assert row >= 0, f"{text!r} isn't in the combo"
        index = view.model().index(row, 0)
        view.scrollTo(index)
        point = view.viewport().mapToGlobal(view.visualRect(index).center())
        return point.x(), point.y()
    ui.click_coords(*ui.run_on_main(coords))


def _goto_projects(main, ui):
    page = main.main_pages.pages['projects']
    if not ui.run_on_main(page.isVisible):
        ui.click_widget(main.main_pages.settings_sidebar.page_buttons['projects'])
        ui.wait_until(page.isVisible, message="The Projects page didn't open")
    return page


@contextmanager
def _temp_project(main, ui, project_type='general', path=None, expect=None,
                  name=TEMP_PROJECT):
    """Open a new project of ``project_type`` at ``path``, a new temp folder
    by default, and yield the page, its id and path. Afterwards the project,
    its chats, tasks and blocks, and the folder are deleted."""
    page = _goto_projects(main, ui)
    path = Path(path or tempfile.mkdtemp(prefix='zz_project_'))
    project_id = sql.execute(
        "INSERT INTO projects (name, config) VALUES (?, ?)",
        (name, json.dumps({'working_dir': str(path), '_PROJECT_TYPE': project_type})))
    expect = expect or get_project_type_class(project_type)
    try:
        ui.run_on_main(page.load)
        ui.click_tree_item_cell(page.tree, name, 0)
        ui.wait_until(
            lambda: page.get_selected_item_id() == project_id
            and type(page.config_widget) is expect,
            message=f"{name} didn't open as a {expect.__name__}")
        yield page, project_id, path
    finally:
        ui.dismiss_modals()
        ui.click_tree_item_cell(page.tree, 'Agent Pilot', 0)
        kind = f'PROJECT:{project_id}'
        for query in (
            "DELETE FROM contexts_messages WHERE context_id IN "
            "(SELECT id FROM contexts WHERE kind = ?)",
            "DELETE FROM contexts WHERE kind = ?",
            "DELETE FROM blocks WHERE kind = ?",
        ):
            sql.execute(query, (kind,))
        sql.execute("DELETE FROM tasks WHERE kind LIKE ?", (f'{kind}:%',))
        sql.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        ui.run_on_main(page.load)
        shutil.rmtree(path, ignore_errors=True)


def _notifications(main):
    """The texts of the notifications showing."""
    from gui.demo import _run_on_main
    return _run_on_main(lambda: [
        n.label.text() for n in main.notification_manager.notifications])


def _right_click(ui, x, y):
    import pyautogui
    ui.move_mouse(x, y)
    pyautogui.rightClick(x, y)
    time.sleep(0.3)


def _files(page):
    """The project view's Files tree."""
    return page.config_widget.widgets[1].pages['Files']


def _file_point(ui, files, path):
    """The screen point of ``path`` in a Files tree's folder tree, once it
    has loaded."""
    nav = files.nav_panel

    def point():
        index = nav.dir_model.index(str(path))
        if not index.isValid():
            return None
        nav.dir_tree.scrollTo(index)
        rect = nav.dir_tree.visualRect(index)
        if rect.isEmpty():
            return None
        center = nav.dir_tree.viewport().mapToGlobal(rect.center())
        return center.x(), center.y()
    return ui.wait_until(point, timeout=10,
                         message=f"{path} isn't shown in the Files tree")


def _file_menu(ui, files, path, action):
    """Right-click ``path`` in the Files tree and choose ``action``."""
    _right_click(ui, *_file_point(ui, files, path))
    ui.choose_menu_action(action)


def _file_menu_actions(ui, files, path):
    """The actions of ``path``'s menu in the Files tree, which is closed
    again."""
    _right_click(ui, *_file_point(ui, files, path))
    menu = _popup_menu(ui)
    texts = ui.run_on_main(lambda: [a.text() for a in menu.actions() if a.text()])
    ui.press('esc')
    ui.wait_until(lambda: QApplication.activePopupWidget() is None,
                  message="The menu didn't close")
    return texts


def _popup_menu(ui):
    """The popup menu that's open."""
    return ui.wait_until(
        lambda: QApplication.activePopupWidget(),
        message="No popup menu opened")


def _clean_up(self, ui):
    """Delete the test folder and project left by an earlier section."""
    ui.dismiss_modals()
    if TEST_FOLDER in ui.tree_names(self.tree):
        _delete_folder(self, ui)
    if _project_id() is not None:
        _delete_project(self, ui)
    ui.click_tree_item_cell(self.tree, 'Agent Pilot', 0)


def _create_project(self, ui):
    dialog = _open_dialog(self, ui)
    ui.click_widget(dialog.name_edit)
    ui.type_text(TEST_PROJECT)
    ui.click_widget(dialog.create_btn)
    project_id = ui.wait_until(_project_id, message="Create didn't add it")
    ui.wait_until(lambda: self.get_selected_item_id() == project_id,
                  message="Create didn't select the new project")
    return project_id


def _delete_project(self, ui):
    """Delete the test project, and its folder, with the Delete button."""
    ui.click_tree_item_cell(self.tree, TEST_PROJECT, 0)
    box = _open_delete_box(self, ui)
    check = ui.run_on_main(box.checkBox)
    ui.click_widget(check)
    ui.wait_until(check.isChecked, message="Delete folder option didn't check")
    ui.confirm(QMessageBox.Ok)
    ui.wait_until(lambda: _project_id() is None, message="Delete didn't delete it")


def _delete_folder(self, ui):
    ui.click_tree_item_cell(self.tree, TEST_FOLDER, 0)
    ui.click_widget(self.tree_buttons.inner_widget.btn_delete)
    ui.confirm()
    ui.wait_until(lambda: TEST_FOLDER not in ui.tree_names(self.tree),
                  message="Delete didn't remove the folder")


def _open_dialog(self, ui):
    ui.click_widget(self.tree_buttons.inner_widget.btn_add)
    return ui.wait_for_modal(NewProjectDialog)


def _open_delete_box(self, ui, project_id=None):
    ui.wait_until(
        lambda: self.get_selected_item_id() == (project_id or _project_id()),
        message="The project to delete isn't selected")
    ui.click_widget(self.tree_buttons.inner_widget.btn_delete)
    return ui.wait_for_modal(QMessageBox)


def _dialog_closed(self):
    return not any(d.isVisible() for d in self.findChildren(NewProjectDialog))


def _dialog_state(ui, dialog):
    """Its error, Create button text, whether the URL field shows and
    Create is enabled, and its project type."""
    return ui.run_on_main(lambda: (
        dialog.error_lbl.text() if not dialog.error_lbl.isHidden() else '',
        dialog.create_btn.text(),
        not dialog.url_field.isHidden(),
        dialog.create_btn.isEnabled(),
        dialog.type_combo.currentData(),
    ))


def _click_new_chat(ui, chats):
    """Click New chat, first showing the chats when they're collapsed."""
    if ui.run_on_main(lambda: _tree_collapsed(chats)):
        # '+' and '<' share a button name, so this is '<' (Show chats)
        ui.click_widget(chats.collapsed_buttons.inner_widget.btn__)
    ui.click_widget(chats.tree_buttons.inner_widget.btn_add)


def _tree_collapsed(tree):
    splitter = getattr(tree, 'splitter', None)
    return splitter is not None and splitter.sizes()[0] == 0


def _show_tree(ui, tree):
    """Show a collapsible tree that's collapsed, so its buttons can be
    clicked."""
    if ui.run_on_main(lambda: _tree_collapsed(tree)):
        if tree.collapsed_buttons is not None:
            ui.click_widget(tree.collapsed_buttons.inner_widget.btn__)
        else:
            ui.run_on_main(tree.expand_tree)
        ui.wait_until(lambda: not _tree_collapsed(tree),
                      message="The tree didn't expand")


def _choose_type(self, ui, project_id, project_type):
    ui.click_widget(ui.run_on_main(
        lambda: self.config_widget.widgets[0]._PROJECT_TYPE_wgt))
    ui.choose_menu_action(project_type.capitalize())
    ui.wait_until(
        lambda: _project_config(project_id)['_PROJECT_TYPE'] == project_type,
        message=f"Choosing {project_type!r} didn't save it",
    )
    ui.wait_until(lambda: _is_type(self, project_type),
                  message=f"Choosing {project_type!r} didn't swap the view")
    assert ui.run_on_main(self.get_selected_item_id) == project_id


def _tab(self):
    content = self.config_widget.widgets[2].content
    return content.tabText(content.currentIndex())


def _is_type(self, project_type):
    return type(self.config_widget) is get_project_type_class(project_type)


def _project_id(name=TEST_PROJECT):
    return sql.get_scalar("SELECT id FROM projects WHERE name = ?", (name,))


def _project_config(project_id):
    return sql.get_scalar("SELECT config FROM projects WHERE id = ?",
                          (project_id,), load_json=True)
