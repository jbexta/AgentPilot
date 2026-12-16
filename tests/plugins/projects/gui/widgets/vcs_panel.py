"""The VCS panel's Changes and History tabs, on temp repos with a temp
global git config."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractButton, QMessageBox, QWidget

from gui.tests import _load_mirror

fx = _load_mirror('plugins.projects.utils.vcs')
pg = _load_mirror('plugins.projects.gui.pages.projects')
gh = _load_mirror('plugins.projects.gui.gui_utils.github_sign_in')
ftv = _load_mirror('plugins.projects.gui.widgets.file_tree_vcs')


def _rows(view):
    return [view.item(i).text() for i in range(view.count())]


def _point(ui, view, match, what):
    """The screen point of the first row of ``view`` that ``match``es."""
    def find():
        item = next((view.item(i) for i in range(view.count())
                     if match(view.item(i))), None)
        if item is None:
            return None
        view.scrollToItem(item)
        center = view.viewport().mapToGlobal(view.visualItemRect(item).center())
        return center.x(), center.y()
    return ui.wait_until(find, timeout=10, message=f"{what} isn't listed")


def _change(ui, change_list, rel):
    return _point(ui, change_list,
                  lambda item: item.data(Qt.UserRole)[0] == rel, rel)


def _commit(ui, history, subject):
    return _point(ui, history.commit_list,
                  lambda item: item.text().split('\n')[0] == subject, subject)


def _subjects(history):
    return [text.split('\n')[0] for text in _rows(history.commit_list)]


def _menu_at(ui, point, choose=None):
    """Right-click ``point``, and choose ``choose`` in the menu, or
    return its items' texts."""
    pg._right_click(ui, *point)
    if choose:
        ftv._choose(ui, choose)
        return None
    return ftv._menu_texts(ui)


def _tool_button(ui, parent, tooltip):
    return ui.run_on_main(lambda: next(
        b for b in parent.findChildren(QAbstractButton) if b.toolTip() == tooltip))


def _diff_shows(ui, view, *texts):
    ui.wait_until(lambda: all(t in view.toPlainText() for t in texts),
                  timeout=10, message=f"The diff doesn't show {texts}")


def _open_panel(ui, ext, item):
    ftv._vcs_menu(ui, ext, item)
    return ui.wait_until(lambda: ext.vcs_panel and ext.vcs_panel.isVisible() and ext.vcs_panel,
                         message=f"{item} didn't show the VCS panel")


def test_changes(main, ui):
    with fx._isolated_git():
        root = fx._repo({'a.txt': 'a\n', 'b.txt': 'b\n', 'gone.txt': 'g\n',
                         'keep.txt': 'k\n'})
        fx._write(root, {'a.txt': 'changed\n', 'b.txt': 'b2\n', 'new.txt': 'new\n',
                         'newdir/f.txt': 'f\n', 'staged.txt': 'staged\n'})
        (root / 'gone.txt').unlink()
        fx._git(root, 'add', 'staged.txt')
        try:
            with ftv._vcs_project(main, ui, root) as (files, ext):
                panel = _open_panel(ui, ext, 'Changes...')
                _change_steps(ui, root, files, ext, panel)
                _commit_steps(ui, root, ext, panel.changes)
        finally:
            fx._remove(root)


def _change_steps(ui, root, files, ext, panel):
    changes = panel.changes
    unstaged, staged = changes.unstaged_list, changes.staged_list
    status = lambda: ftv._status(root)  # noqa: E731

    with ui.feature('Plugins/projects/Version control/Changes'):
        assert ui.run_on_main(lambda: (
            [panel.tabs.tabText(i) for i in range(panel.tabs.count())],
            panel.tabs.currentIndex(), changes.message_edit.placeholderText(),
            changes.diff_view.isReadOnly(),
        )) == (['Changes', 'History'], 0, 'Commit message', True)

    with ui.feature('Plugins/projects/Version control/Changes/lists'):
        expected = ['M   a.txt', 'M   b.txt', 'D   gone.txt', 'U   new.txt',
                    'U   newdir/']
        ui.wait_until(lambda: _rows(unstaged) == expected, timeout=10,
                      message="The unstaged changes aren't listed")
        assert ui.run_on_main(lambda: (
            _rows(staged), changes.staged_lbl.text(), changes.unstaged_lbl.text(),
            changes.commit_btn.text(), changes.commit_btn.isEnabled(),
        )) == (['A   staged.txt'], 'Staged Changes (1)', 'Changes (5)', 'Commit', True)
        colours = ui.run_on_main(lambda: {
            view.item(i).data(Qt.UserRole)[0]: view.item(i).foreground().color().name()
            for view in (unstaged, staged) for i in range(view.count())})
        assert colours == {
            'a.txt': ftv.MODIFIED, 'b.txt': ftv.MODIFIED, 'gone.txt': ftv.DELETED,
            'new.txt': ftv.ADDED, 'newdir/': ftv.ADDED, 'staged.txt': ftv.ADDED,
        }, colours

    with ui.feature('Plugins/projects/Version control/Changes/diff'):
        ui.click_coords(*_change(ui, unstaged, 'a.txt'))
        _diff_shows(ui, changes.diff_view, '-a', '+changed')
        ui.click_coords(*_change(ui, staged, 'staged.txt'))
        _diff_shows(ui, changes.diff_view, '+staged')
        assert not ui.run_on_main(unstaged.selectedItems), (
            "Selecting a staged change kept the unstaged selection")
        ui.click_coords(*_change(ui, unstaged, 'new.txt'))
        _diff_shows(ui, changes.diff_view, '+new')
        ui.click_coords(*_change(ui, unstaged, 'newdir/'))
        _diff_shows(ui, changes.diff_view, 'New folder:', 'newdir/f.txt')
        ui.click_coords(*_change(ui, unstaged, 'gone.txt'))
        _diff_shows(ui, changes.diff_view, '-g')

    with ui.feature('Plugins/projects/Version control/Changes/stage and unstage'):
        ui.click_coords(*_change(ui, unstaged, 'a.txt'), double=True)
        ftv._until(lambda: status().get('a.txt') == 'M ', "Double-click didn't stage")
        ui.click_coords(*_change(ui, staged, 'a.txt'), double=True)
        ftv._until(lambda: status().get('a.txt') == ' M', "Double-click didn't unstage")
        point = _change(ui, unstaged, 'b.txt')
        ui.click_coords(*point)
        _menu_at(ui, point, 'Stage')
        ftv._until(lambda: status().get('b.txt') == 'M ', "Stage didn't stage")
        point = _change(ui, staged, 'b.txt')
        ui.click_coords(*point)
        _menu_at(ui, point, 'Unstage')
        ftv._until(lambda: status().get('b.txt') == ' M', "Unstage didn't unstage")
        ui.click_widget(_tool_button(ui, changes, 'Stage All'))
        ftv._until(lambda: all(code[1] == ' ' for code in status().values()),
                   "Stage All didn't stage everything")
        ui.wait_until(lambda: unstaged.count() == 0, timeout=10,
                      message="Stage All left changes listed")
        ui.click_widget(_tool_button(ui, changes, 'Unstage All'))
        ftv._until(lambda: all(code[0] in ' ?' for code in status().values()),
                   "Unstage All didn't unstage everything")
        ui.wait_until(lambda: staged.count() == 0, timeout=10,
                      message="Unstage All left staged changes listed")

    with ui.feature('Plugins/projects/Version control/Changes/revert'):
        point = _change(ui, unstaged, 'new.txt')
        ui.click_coords(*point)
        texts = _menu_at(ui, point)
        assert 'Revert Changes' not in texts and 'Stage' in texts, texts
        point = _change(ui, unstaged, 'a.txt')
        ui.click_coords(*point)
        _menu_at(ui, point, 'Revert Changes')
        ui.confirm(QMessageBox.No)
        assert (root / 'a.txt').read_text() == 'changed\n', "No reverted it"
        _menu_at(ui, point, 'Revert Changes')
        ui.confirm(QMessageBox.Yes)
        ftv._until(lambda: 'a.txt' not in status(), "Revert didn't discard it")
        assert (root / 'a.txt').read_text() == 'a\n'

    with ui.feature('Plugins/projects/Version control/Changes/open file'):
        point = _change(ui, unstaged, 'newdir/')
        ui.click_coords(*point)
        assert 'Open File' not in _menu_at(ui, point), "A folder offers Open File"
        point = _change(ui, unstaged, 'b.txt')
        ui.click_coords(*point)
        _menu_at(ui, point, 'Open File')
        preview = files.file_preview
        path = str(root / 'b.txt')
        ui.wait_until(lambda: path in preview.open_files
                      and preview.tab_widget.currentWidget() is preview.open_files[path],
                      message="Open File didn't open the file")
        _open_panel(ui, ext, 'Changes...')

    with ui.feature('Plugins/projects/Version control/Changes/select all'):
        menu = ui.run_on_main(lambda: next(
            w for w in changes.findChildren(QWidget)
            if type(w).__name__ == 'CustomMenu'
            and w.parentWidget() is unstaged.parentWidget()))
        ui.click_widget(menu.inner_widget.btn_options.widget_ref)
        ftv._choose(ui, 'Select All')
        ui.wait_until(lambda: len(unstaged.selectedItems()) == unstaged.count() > 1,
                      message="Select All didn't select every change")


def _commit_steps(ui, root, ext, changes):
    head = ftv._rev(root, 'HEAD')

    def message(text):
        ui.click_widget(changes.message_edit)
        ui.hotkey('ctrl', 'a')
        ui.press('backspace')
        ui.type_text(text)

    with ui.feature('Plugins/projects/Version control/Changes/commit needs a message'):
        message('')
        ui.click_widget(changes.staged_list)
        ui.wait_until(lambda: not changes.message_edit.hasFocus(),
                      message="The message box kept the focus")
        ui.click_widget(changes.commit_btn)
        ui.wait_until(changes.message_edit.hasFocus,
                      message="Commit didn't focus the empty message box")
        assert ftv._rev(root, 'HEAD') == head, "Commit without a message committed"

    with ui.feature('Plugins/projects/Version control/Changes/commit'):
        ui.click_coords(*_change(ui, changes.unstaged_list, 'b.txt'), double=True)
        ui.wait_until(lambda: changes.commit_btn.text() == 'Commit', timeout=10,
                      message="Staging didn't make the button Commit")
        message('ZZ staged commit')
        ui.click_widget(changes.commit_btn)
        ftv._until(lambda: ftv._subject(root) == 'ZZ staged commit',
                   "Commit didn't commit")
        committed = fx._git(root, 'show', '--name-only', '--format=', 'HEAD').split()
        assert committed == ['b.txt'], f"Commit committed {committed}"
        ui.wait_until(lambda: not changes.message_edit.toPlainText(),
                      message="Commit didn't clear the message")
        ui.wait_until(lambda: changes.commit_btn.text() == 'Commit All', timeout=10,
                      message="With nothing staged the button isn't Commit All")
        message('ZZ commit all')
        ui.click_widget(changes.commit_btn)
        ftv._until(lambda: ftv._subject(root) == 'ZZ commit all',
                   "Commit All didn't commit")
        assert ftv._status(root) == {}, "Commit All left changes"
        ui.wait_until(lambda: not changes.commit_btn.isEnabled()
                      and changes.unstaged_lbl.text() == 'Changes (0)',
                      timeout=10, message="Commit is enabled without changes")

    with ui.feature('Plugins/projects/Version control/Changes/commit identity'):
        for key in ('user.name', 'user.email'):
            fx._git(root, 'config', '--unset', key)
        fx._write(root, {'a.txt': 'identity\n'})
        with fx._isolated_git(identity=False):
            ui.run_on_main(ext.refresh)
            ui.wait_until(changes.commit_btn.isEnabled, timeout=10,
                          message="The change wasn't listed")
            message('ZZ identity commit')
            ui.click_widget(changes.commit_btn)
            dialog = gh._dialog(ui, 'Commit Identity')
            assert ftv._subject(root) == 'ZZ commit all', "It committed without asking"
            ui.click_widget(dialog.fields['name'])
            ui.type_text('ZZ Ident')
            ui.click_widget(dialog.fields['email'])
            ui.type_text('zzid@example.com')
            ui.click_widget(dialog.action_btn)
            ftv._until(lambda: ftv._subject(root) == 'ZZ identity commit',
                       "It didn't commit once the identity was given")
            author = fx._git(root, 'log', '-1', '--format=%an <%ae>').strip()
            assert author == 'ZZ Ident <zzid@example.com>', author


def test_history(main, ui):
    with fx._isolated_git():
        root = fx._repo({'a.txt': 'a\n'})
        fx._write(root, {'b.txt': 'b\n'})
        fx._git(root, 'add', '-A')
        fx._git(root, 'commit', '-qm', 'Second')
        fx._write(root, {'a.txt': 'a3\n'})
        fx._git(root, 'commit', '-qam', 'Third')
        try:
            with ftv._vcs_project(main, ui, root) as (files, ext):
                panel = _open_panel(ui, ext, 'History...')
                _history_steps(ui, root, files, panel.history)
        finally:
            fx._remove(root)


def _history_steps(ui, root, files, history):
    shas = fx._git(root, 'log', '--format=%H').split()
    third = shas[0]

    with ui.feature('Plugins/projects/Version control/History'):
        ui.wait_until(lambda: history.commit_list.count() == 3, timeout=10,
                      message="The commits aren't listed")
        assert ui.run_on_main(history.filter_row.isHidden)
        _diff_shows(ui, history.diff_view, f'commit {third}')

    with ui.feature('Plugins/projects/Version control/History/commits'):
        assert ui.run_on_main(lambda: _subjects(history)) == ['Third', 'Second', 'First']
        short = fx._git(root, 'rev-parse', '--short', third).strip()
        detail = ui.run_on_main(lambda: history.commit_list.item(0).text()).split('\n')[1]
        assert detail.startswith('ZZ Tester · ') and detail.endswith(f' · {short}'), detail
        assert ui.run_on_main(history.commit_list.currentRow) == 0
        ui.click_coords(*_commit(ui, history, 'Second'))
        _diff_shows(ui, history.diff_view, f'commit {shas[1]}', 'b.txt')

    with ui.feature('Plugins/projects/Version control/History/file history'):
        pg._file_menu(ui, files, root / 'b.txt', 'History')
        ui.wait_until(lambda: not history.filter_row.isHidden()
                      and _subjects(history) == ['Second'], timeout=10,
                      message="A file's History didn't show only its commits")
        assert ui.run_on_main(history.filter_lbl.text) == 'History of b.txt'
        assert _menu_at(ui, _commit(ui, history, 'Second')) == ['Revert Commit'], (
            "Roll Back to Here is offered in a file's history")
        ui.click_widget(_tool_button(ui, history, 'Show all history'))
        ui.wait_until(lambda: history.filter_row.isHidden()
                      and history.commit_list.count() == 3, timeout=10,
                      message="Closing the filter didn't show all commits")

    with ui.feature('Plugins/projects/Version control/History/revert commit'):
        point = _commit(ui, history, 'Second')
        _menu_at(ui, point, 'Revert Commit')
        box = ui.wait_for_modal(QMessageBox)
        assert ui.run_on_main(box.text) == 'Add a new commit that undoes "Second"?'
        ui.confirm(QMessageBox.No)
        assert ftv._rev(root, 'HEAD') == third, "No reverted the commit"
        _menu_at(ui, point, 'Revert Commit')
        ui.confirm(QMessageBox.Yes)
        ftv._until(lambda: ftv._subject(root) == 'Revert "Second"',
                   "Revert Commit didn't add a commit")
        assert not (root / 'b.txt').exists(), "The revert didn't undo the commit"
        ui.wait_until(lambda: _subjects(history)[:2] == ['Revert "Second"', 'Third'],
                      timeout=10, message="The revert isn't listed")

    with ui.feature('Plugins/projects/Version control/History/roll back'):
        texts = _menu_at(ui, _commit(ui, history, 'Revert "Second"'))
        assert 'Roll Back to Here' not in texts, "The newest commit offers Roll Back"
        point = _commit(ui, history, 'Third')
        _menu_at(ui, point, 'Roll Back to Here')
        box = ui.wait_for_modal(QMessageBox)
        assert 'Remove the commits after "Third"' in ui.run_on_main(box.text)
        ui.confirm(QMessageBox.No)
        assert ftv._subject(root) == 'Revert "Second"', "No rolled back"
        _menu_at(ui, point, 'Roll Back to Here')
        ui.confirm(QMessageBox.Yes)
        ftv._until(lambda: ftv._rev(root, 'HEAD') == third, "Roll Back didn't move back")
        assert ftv._status(root) == {'b.txt': 'D '}, "The later changes weren't kept staged"
        ui.wait_until(lambda: _subjects(history) == ['Third', 'Second', 'First'],
                      timeout=10, message="The rolled back commit is still listed")
