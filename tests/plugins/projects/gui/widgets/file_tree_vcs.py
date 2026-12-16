"""The VCS menu, file colours and file menu of a project's Files tree, on
temp repos with a temp global git config. Also the helpers the other
version control tests load with ``_load_mirror``."""
import os
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import pyautogui
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QInputDialog, QLabel, QMenu, QMessageBox, QPushButton,
)

from gui.tests import _load_mirror
from plugins.projects.utils import vcs

fx = _load_mirror('plugins.projects.utils.vcs')
pg = _load_mirror('plugins.projects.gui.pages.projects')
gh = _load_mirror('plugins.projects.gui.gui_utils.github_sign_in')

MODIFIED, ADDED, DELETED, CONFLICT = '#e2c08d', '#73c991', '#c74e39', '#e4676b'


def _vcs(files):
    return next(e for e in files.extensions if type(e).__name__ == 'FileTreeVcs')


@contextmanager
def _vcs_project(main, ui, root, shown=True):
    """Open a temp project on ``root`` and yield its Files tree and VCS
    extension, once the VCS menu shows when ``shown``."""
    with pg._temp_project(main, ui, path=root) as (page, _, _):
        ui.click_tab(page.config_widget.widgets[1].content, 'Files')
        files = pg._files(page)
        ext = ui.run_on_main(lambda: _vcs(files))
        if shown:
            ui.wait_until(ext.isVisible, timeout=10,
                          message="The VCS menu didn't show")
        yield files, ext


def _until(condition, message, timeout=20):
    """Poll ``condition`` on this worker thread, for checks running git
    (``ui.wait_until`` runs them on the GUI thread)."""
    deadline = time.monotonic() + timeout
    while not (value := condition()):
        assert time.monotonic() < deadline, message
        time.sleep(0.1)
    return value


def _status(root):
    return fx._run(vcs.status(root))


def _rev(root, ref):
    """The sha ``ref`` names in ``root``, or '' if there's none."""
    return subprocess.run(
        ['git', 'rev-parse', '--verify', '-q', ref], cwd=root,
        capture_output=True, text=True).stdout.strip()


def _subject(root):
    return fx._git(root, 'log', '-1', '--format=%s').strip()


def _choose(ui, text):
    """Click the item ``text`` of the open (sub)menu. The pointer moves
    sideways first, so it doesn't cross other items of a parent menu."""
    def find():
        menu = QApplication.activePopupWidget()
        if not isinstance(menu, QMenu):
            return None
        action = next((a for a in menu.actions()
                       if a.text() == text and a.isVisible()), None)
        if action is None:
            return None
        center = menu.mapToGlobal(menu.actionGeometry(action).center())
        return center.x(), center.y()
    x, y = ui.wait_until(find, message=f"No menu item {text!r}")
    ui.move_mouse(x, pyautogui.position().y)
    ui.click_coords(x, y)


def _menu_items(ui, has=None):
    """The (text, checked) of each item of the open menu, once it has the
    item ``has``. The menus are closed again."""
    def items():
        menu = QApplication.activePopupWidget()
        if not isinstance(menu, QMenu):
            return None
        found = [(a.text(), a.isChecked()) for a in menu.actions()
                 if a.text() and a.isVisible()]
        return found if has is None or has in dict(found) else None
    found = ui.wait_until(items, message=f"No menu with {has!r} opened")
    ui.dismiss_modals()
    return found


def _menu_texts(ui, has=None):
    return [text for text, _ in _menu_items(ui, has)]


def _vcs_menu(ui, ext, *path):
    """Open the VCS menu and choose ``path`` in it, e.g.
    ``('Branch: main', 'side')``."""
    ui.click_widget(ext.vcs_menu.inner_widget.btn_vcs.widget_ref)
    for text in path:
        _choose(ui, text)


def _options_menu(ui, files, *path):
    """Open the Files tree's options menu and choose ``path`` in it."""
    ui.click_widget(files.nav_panel.options_menu.inner_widget.btn_options.widget_ref)
    for text in path:
        _choose(ui, text)


def _notified(ui, main, text):
    ui.wait_until(lambda: any(text in n for n in pg._notifications(main)),
                  timeout=15, message=f"No notification saying {text!r}")


def _colour(files, path):
    """The colour ``path`` has in the Files tree, as a hex name."""
    model = files.nav_panel.dir_model
    color = model.data(model.index(str(path)), Qt.ForegroundRole)
    return color.name() if color is not None else None


def _colours(ui, files, expected):
    for path in expected:
        pg._file_point(ui, files, path)

    def colours():
        return {p: _colour(files, p) for p in expected}
    try:
        ui.wait_until(lambda: colours() == expected, timeout=15)
    except AssertionError:
        raise AssertionError(
            f"The colours are {ui.run_on_main(colours)}, not {expected}") from None


def _button(ui, parent, text):
    return ui.run_on_main(lambda: next(
        b for b in parent.findChildren(QPushButton) if b.text() == text))


def _new_branch(ui, ext, branch, name, cancel=False):
    _vcs_menu(ui, ext, f'Branch: {branch}', 'New Branch...')
    dialog = ui.wait_for_modal(QInputDialog)
    assert ui.run_on_main(lambda: (dialog.windowTitle(), dialog.labelText())) == (
        'New Branch', 'Enter branch name:')
    ui.type_text(name)
    ui.press('esc' if cancel else 'enter')
    ui.wait_until(lambda: not dialog.isVisible(), message="The dialog didn't close")


def _on_branch(ui, ext, root, name):
    ui.wait_until(lambda: ext.repo_branch == name, timeout=15,
                  message=f"The menu isn't on {name!r}")
    current = fx._git(root, 'branch', '--show-current').strip()
    assert current == name, f"The repo is on {current!r}, not {name!r}"


def test_initialize_vcs(main, ui):
    with fx._isolated_git():
        folder = Path(tempfile.mkdtemp(prefix='zz_plain_')).resolve()
        try:
            with _vcs_project(main, ui, folder, shown=False) as (files, ext):
                with ui.feature('Plugins/projects/Version control/Initialize VCS'):
                    time.sleep(1)  # let the tree refresh its VCS state
                    assert not ui.run_on_main(ext.isVisible), (
                        "The VCS menu shows outside a repo")
                    _options_menu(ui, files)
                    texts = _menu_texts(ui, 'Initialize VCS')
                    assert 'Trust Folder...' not in texts, texts
                    _options_menu(ui, files, 'Initialize VCS')
                    ui.wait_until(ext.isVisible, timeout=15,
                                  message="Initialize VCS didn't show the VCS menu")
                    assert (folder / '.git').is_dir(), "No repo was made"
                    _options_menu(ui, files)
                    assert 'Initialize VCS' not in _menu_texts(ui, 'Show Hidden Files')
        finally:
            fx._remove(folder)


def test_trust_folder(main, ui):
    with fx._isolated_git() as config:
        root = fx._repo()
        try:
            with _vcs_project(main, ui, root) as (files, ext):
                with ui.feature('Plugins/projects/Version control/trust folder'):
                    # git then treats every repo as another user's
                    os.environ['GIT_TEST_ASSUME_DIFFERENT_OWNER'] = '1'
                    try:
                        _trust_steps(ui, files, ext, root, config)
                    finally:
                        os.environ.pop('GIT_TEST_ASSUME_DIFFERENT_OWNER', None)
        finally:
            fx._remove(root)


def _trust_steps(ui, files, ext, root, config):
    def safe_dirs():
        return subprocess.run(
            ['git', 'config', '--file', config, '--get-all', 'safe.directory'],
            capture_output=True, text=True).stdout.split()

    ui.run_on_main(ext.refresh)
    dialog = gh._dialog(ui, 'Trust Folder')
    assert ui.run_on_main(lambda: str(root) in [
        label.text() for label in dialog.findChildren(QLabel)]), (
        "The dialog doesn't name the folder")
    ui.click_widget(_button(ui, dialog, 'Not Now'))
    gh._wait_closed(ui, dialog)
    ui.wait_until(lambda: not ext.isVisible() and ext.untrusted_root == root,
                  timeout=10, message="The VCS menu shows for an untrusted repo")
    assert safe_dirs() == [], "Not Now trusted the folder"

    ui.run_on_main(ext.refresh)
    time.sleep(1)
    assert ui.run_on_main(lambda: gh._find_dialog('Trust Folder')) is None, (
        "Trust Folder was asked twice")
    _options_menu(ui, files)
    texts = _menu_texts(ui, 'Trust Folder...')
    assert 'Initialize VCS' not in texts, texts

    _options_menu(ui, files, 'Trust Folder...')
    dialog = gh._dialog(ui, 'Trust Folder')
    ui.click_widget(_button(ui, dialog, 'Trust Folder'))
    _until(lambda: safe_dirs() == [root.as_posix()],
           f"Trust Folder didn't add it to safe.directory: {safe_dirs()}")
    ui.wait_until(ext.isVisible, timeout=15,
                  message="The VCS menu didn't show once trusted")
    assert ui.run_on_main(lambda: ext.untrusted_root) is None


def test_vcs_menu(main, ui):
    with fx._isolated_git():
        root = fx._repo({'a.txt': 'a\n', 'docs/b.txt': 'b\n', 'keep.txt': 'k\n'})
        remote = other = None
        try:
            with _vcs_project(main, ui, root) as (files, ext):
                _menu_steps(main, ui, root, files, ext)
                _branch_steps(main, ui, root, ext)
                remote, other = _remote_steps(main, ui, root, ext)
        finally:
            fx._remove(*(p for p in (root, remote, other) if p))


def _menu_steps(main, ui, root, files, ext):
    with ui.feature('Plugins/projects/Version control'):
        assert ui.run_on_main(
            lambda: ext.vcs_menu.inner_widget.btn_vcs.widget_ref.text()) == 'VCS'
        _options_menu(ui, files)
        texts = _menu_texts(ui, 'Show Hidden Files')
        assert 'Initialize VCS' not in texts and 'Trust Folder...' not in texts, texts

    with ui.feature('Plugins/projects/Version control/VCS menu'):
        _vcs_menu(ui, ext)
        assert _menu_texts(ui, 'Refresh') == [
            'Changes...', 'History...', 'Branch: main',
            'Publish to GitHub...', 'Add Remote...', 'Refresh']

    tab_widget = files.file_preview.tab_widget
    with ui.feature('Plugins/projects/Version control/VCS menu/changes'):
        _vcs_menu(ui, ext, 'Changes...')
        ui.wait_until(lambda: ext.vcs_panel is not None
                      and tab_widget.currentWidget() is ext.vcs_panel,
                      message="Changes... didn't show the VCS panel")
        assert ui.run_on_main(lambda: (
            tab_widget.tabText(tab_widget.currentIndex()),
            ext.vcs_panel.tabs.currentIndex())) == ('VCS', 0)

    with ui.feature('Plugins/projects/Version control/VCS menu/history'):
        pg._file_menu(ui, files, root / 'a.txt', 'History')
        ui.click_tab(ext.vcs_panel.tabs, 'Changes')
        _vcs_menu(ui, ext, 'History...')
        ui.wait_until(lambda: ext.vcs_panel.tabs.currentIndex() == 1,
                      message="History... didn't show the History tab")
        history = ext.vcs_panel.history
        ui.wait_until(lambda: history.commit_list.count() == 1,
                      message="History... didn't list the commit")
        assert ui.run_on_main(history.filter_row.isHidden), (
            "History... kept a file's filter")

    with ui.feature('Plugins/projects/Version control/file colours'):
        _colour_steps(ui, root, files, ext)

    with ui.feature('Plugins/projects/Version control/file menu'):
        _file_menu_steps(ui, root, files, ext)


def _colour_steps(ui, root, files, ext):
    fx._git(root, 'switch', '-q', '-c', 'side')
    fx._write(root, {'keep.txt': 'side\n'})
    fx._git(root, 'commit', '-qam', 'Side')
    fx._git(root, 'switch', '-q', 'main')
    fx._write(root, {'keep.txt': 'main\n'})
    fx._git(root, 'commit', '-qam', 'Main')
    subprocess.run(['git', 'merge', 'side'], cwd=root, capture_output=True)
    ui.run_on_main(ext.refresh)
    _colours(ui, files, {root / 'keep.txt': CONFLICT, root / 'a.txt': None})

    fx._write(root, {'keep.txt': 'main\n'})
    fx._git(root, 'add', 'keep.txt')
    fx._git(root, 'commit', '-q', '--no-edit')
    fx._write(root, {'a.txt': 'changed\n', 'docs/b.txt': 'changed\n',
                     'new.txt': 'new\n', 'staged.txt': 'staged\n'})
    fx._git(root, 'add', 'staged.txt')
    ui.run_on_main(ext.refresh)
    _colours(ui, files, {
        root / 'a.txt': MODIFIED, root / 'docs': MODIFIED,
        root / 'new.txt': ADDED, root / 'staged.txt': ADDED,
        root / 'keep.txt': None,
    })


def _file_menu_steps(ui, root, files, ext):
    shown = ('Show Diff', 'History', 'Stage', 'Unstage', 'Revert Changes')
    expected = {
        'a.txt': {'Show Diff', 'History', 'Stage', 'Revert Changes'},
        'staged.txt': {'Show Diff', 'History', 'Unstage'},
        'new.txt': {'Show Diff', 'History', 'Stage'},
        'keep.txt': {'History'},
    }
    for name, actions in expected.items():
        texts = pg._file_menu_actions(ui, files, root / name)
        assert {t for t in texts if t in shown} == actions, (name, texts)

    pg._file_menu(ui, files, root / 'a.txt', 'Stage')
    _until(lambda: _status(root).get('a.txt') == 'M ', "Stage didn't stage it")
    pg._file_menu(ui, files, root / 'a.txt', 'Unstage')
    _until(lambda: _status(root).get('a.txt') == ' M', "Unstage didn't unstage it")

    pg._file_menu(ui, files, root / 'a.txt', 'Revert Changes')
    box = ui.wait_for_modal(QMessageBox)
    assert ui.run_on_main(box.text) == (
        "Discard all changes to 1 item(s)? This can't be undone.")
    ui.confirm(QMessageBox.No)
    time.sleep(0.5)
    assert (root / 'a.txt').read_text() == 'changed\n', "No reverted the file"

    pg._file_menu(ui, files, root / 'a.txt', 'Show Diff')
    changes = ext.vcs_panel.changes
    ui.wait_until(
        lambda: ext.vcs_panel.tabs.currentIndex() == 0
        and [i.data(Qt.UserRole)[0] for i in changes.unstaged_list.selectedItems()]
        == ['a.txt'], message="Show Diff didn't select the file's change")
    ui.wait_until(lambda: '+changed' in changes.diff_view.toPlainText(),
                  message="Show Diff didn't show the diff")


def _branch_steps(main, ui, root, ext):
    with ui.feature('Plugins/projects/Version control/VCS menu/branches'):
        _vcs_menu(ui, ext, 'Branch: main')
        assert _menu_items(ui, 'New Branch...') == [
            ('main', True), ('side', False), ('New Branch...', False)]
        _vcs_menu(ui, ext, 'Branch: main', 'side')
        _on_branch(ui, ext, root, 'side')
        _vcs_menu(ui, ext, 'Branch: side', 'main')
        _on_branch(ui, ext, root, 'main')

    with ui.feature('Plugins/projects/Version control/VCS menu/new branch'):
        _new_branch(ui, ext, 'main', 'zz-new')
        _on_branch(ui, ext, root, 'zz-new')
        _new_branch(ui, ext, 'zz-new', 'zz-cancelled', cancel=True)
        time.sleep(0.5)
        branches = fx._git(root, 'branch', '--format=%(refname:short)').split()
        assert 'zz-cancelled' not in branches, "Cancelling added the branch"
        _vcs_menu(ui, ext, 'Branch: zz-new', 'main')
        _on_branch(ui, ext, root, 'main')

    with ui.feature('Plugins/projects/Version control/VCS menu/errors'):
        _new_branch(ui, ext, 'main', 'side')
        _notified(ui, main, "a branch named 'side' already exists")
        _on_branch(ui, ext, root, 'main')


def _remote_steps(main, ui, root, ext):
    fx._git(root, 'add', '-A')
    fx._git(root, 'commit', '-qm', 'Work')
    remote = fx._bare_remote(root)
    other = Path(tempfile.mkdtemp(prefix='zz_other_')).resolve()

    with ui.feature('Plugins/projects/Version control/VCS menu/remotes'):
        _vcs_menu(ui, ext, 'Refresh')
        ui.wait_until(lambda: ext.repo_remotes == ['origin'], timeout=10,
                      message="Refresh didn't find the remote")
        _vcs_menu(ui, ext)
        texts = _menu_texts(ui, 'Refresh')
        assert texts[3:] == ['Fetch', 'Pull', 'Push...', 'Refresh'], texts

    with ui.feature('Plugins/projects/Version control/VCS menu/push'):
        _vcs_menu(ui, ext, 'Push...')
        box = ui.wait_for_modal(QMessageBox)
        assert ui.run_on_main(box.text) == "Push branch 'main' to the remote?"
        ui.confirm(QMessageBox.No)
        time.sleep(1)
        assert not _rev(remote, 'main'), "No pushed the branch"
        _vcs_menu(ui, ext, 'Push...')
        ui.confirm(QMessageBox.Yes)
        _until(lambda: _rev(remote, 'main') == _rev(root, 'HEAD'),
               "Push didn't push the branch")
        assert _rev(root, '@{upstream}') == _rev(root, 'HEAD'), (
            "Push didn't set the upstream")

    with ui.feature('Plugins/projects/Version control/VCS menu/fetch and pull'):
        fx._git(other, 'clone', '-q', str(remote), '.')
        fx._write(other, {'other.txt': 'other\n'})
        fx._git(other, 'add', '-A')
        fx._git(other, 'commit', '-qm', 'Other')
        fx._git(other, 'push', '-q')
        theirs = _rev(other, 'HEAD')
        _vcs_menu(ui, ext, 'Fetch')
        _until(lambda: _rev(root, 'origin/main') == theirs, "Fetch didn't fetch")
        assert _rev(root, 'HEAD') != theirs, "Fetch changed the branch"
        _vcs_menu(ui, ext, 'Pull')
        _until(lambda: _rev(root, 'HEAD') == theirs, "Pull didn't pull")
        assert (root / 'other.txt').read_text() == 'other\n'

    with ui.feature('Plugins/projects/Version control/VCS menu/GitHub sign in prompt'):
        _github_prompt_steps(main, ui, root, ext, remote)
    return remote, other


def _github_prompt_steps(main, ui, root, ext, remote):
    fetches = []

    async def fetch(path):
        fetches.append(path)
        if len(fetches) == 1:
            raise RuntimeError('fatal: Authentication failed for zz')

    fx._git(root, 'remote', 'set-url', 'origin',
            'https://github.com/zz-owner/zz-repo.git')
    try:
        with gh._fake_github(approved=False) as state, fx._patched(vcs, fetch=fetch):
            _vcs_menu(ui, ext, 'Fetch')
            dialog = gh._dialog(ui, 'Sign in to GitHub')
            assert len(fetches) == 1, fetches
            state['approved'] = True
            gh._wait_closed(ui, dialog)
            _until(lambda: len(fetches) == 2,
                   "The fetch wasn't run again after signing in")
            assert not any('Authentication failed' in n
                           for n in pg._notifications(main)), (
                "The failed fetch was shown as an error")
    finally:
        ui.dismiss_modals()
        fx._git(root, 'remote', 'set-url', 'origin', str(remote))
