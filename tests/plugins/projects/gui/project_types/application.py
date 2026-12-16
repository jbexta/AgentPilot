"""An Application project's Features and Tests tabs, on a fake Agent Pilot
source tree in a temp folder, so the real features.yaml and tests are
never touched."""
import os
import shutil
import tempfile
import time
from pathlib import Path

import pyautogui
import yaml
from PySide6.QtCore import QPoint, QProcess, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QDialogButtonBox,
    QInputDialog, QLabel, QMessageBox, QPlainTextEdit, QPushButton,
)

from gui.demo import open_dialog
from gui.gui_utils.icon_button import IconButton
from gui.tests import _load_mirror
from plugins.projects.gui.project_types.application import (
    ApplicationProject,
)

pg = _load_mirror('plugins.projects.gui.pages.projects')
fx = _load_mirror('plugins.projects.utils.vcs')

STEPS = ApplicationProject.Application_Tests.Module_Tests_Tree
CONFIRM = ApplicationProject.Application_Tests.Confirm_Dialog

FEATURES_YAML = """\
# Features of a fake app
Alpha:
  desc: First feature
  Sub:
    desc: A sub feature
  Other:
    desc: Another sub feature
Beta:
  desc: Second feature
Gamma:
  desc: Third feature
Plugins:
  desc: Plugin features
"""
PLUGIN_YAML = 'Widget:\n  desc: A plugin feature\n'
PAGE_TESTS = """\
def Scaffolded_Test(self, main, ui):
    # Checks the sub feature
    with ui.feature('Alpha/Sub'):
        sub = 1
    with ui.feature('Alpha/Other'):
        other = 2
    with ui.feature('Nope'):
        pass
    if main:
        with ui.feature('Gamma'):
            gamma = 3
"""
MAIN_TESTS = """\
def test_beta(main, ui):
    with ui.feature('Beta'):
        beta = 4
"""
FILES = {
    'features.yaml': FEATURES_YAML,
    'src/plugins/zzplug/features.yaml': PLUGIN_YAML,
    'src/gui/pages/zz_page.py': 'X = 1\n',
    'src/gui/pages/zz_new.py': 'X = 2\n',
    'src/core/daemons/zz_daemon.py': 'X = 3\n',
    'tests/gui/pages/zz_page.py': PAGE_TESTS,
    'tests/main_test.py': MAIN_TESTS,
}
RUN_SCRIPT = (
    '#!/bin/sh\nsleep 1\n'
    "printf 'started\\nSummary: 2/2 passed, 0 failed\\n' > run_tests.log\n"
)
PARSE_SOURCE = """\
import os


def helper(ui):
    with ui.feature('Ignored'):
        pass


def Scaffolded_Test(self, main, ui):
    # First comment
    # Second comment
    with ui.feature('A/B'):
        a = 1

        b = 2
    for name in ('x', 'y'):
        with ui.feature(f'A/{name}/C'):
            pass
    with ui.feature():
        pass
    with open(os.devnull) as f:
        pass


def test_more(main, ui):
    with ui.feature("Double quoted") as step:
        if True:
            c = 3
    with ui.feature(PATH + '/D'):
        pass
"""


def test_application_project(main, ui):
    root = Path(tempfile.mkdtemp(prefix='zz_app_'))
    fx._write(root, FILES)
    try:
        with pg._temp_project(main, ui, 'application', path=root) as (
                page, _, _):
            side = ui.run_on_main(lambda: page.config_widget.widgets[1])
            _feature_steps(main, ui, side, root)
            _test_steps(main, ui, side, root)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _reset(ui, side, root, files=None):
    """Rewrite the fake source tree, with ``files`` changed, and reload
    both tabs."""
    for name in ('features.yaml', 'src', 'tests', 'scripts', 'run_tests.log'):
        target = root / name
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()
    fx._write(root, {**FILES, **(files or {})})
    ui.run_on_main(side.pages['Tests'].load)


def _yaml(path):
    return yaml.safe_load(Path(path).read_text())


def _steps(path):
    return [step.name for step in STEPS.read_steps(Path(path))]


def _find(tree, names):
    """The item of ``tree`` at ``names``, the texts from the top."""
    item = tree.invisibleRootItem()
    for name in names:
        item = next(
            item.child(i) for i in range(item.childCount())
            if item.child(i).text(0) == name)
    return item


def _point(tree, names, column=0, edge=None):
    """The screen point of a cell of the row at ``names``: its centre, its
    upper quarter (``edge='upper'``) or its top pixel (``edge='top'``)."""
    item = _find(tree, names)
    tree.scrollToItem(item)
    header = tree.header()
    left = header.sectionViewportPosition(column)
    if left < 0 or left + header.sectionSize(column) > tree.viewport().width():
        tree.horizontalScrollBar().setValue(header.sectionPosition(column))
        left = header.sectionViewportPosition(column)
    width = min(header.sectionSize(column), tree.viewport().width() - left)
    rect = tree.visualItemRect(item)
    y = {None: rect.center().y(), 'upper': rect.top() + rect.height() // 4,
         'top': rect.top() + 1}[edge]
    point = tree.viewport().mapToGlobal(QPoint(left + width // 2, y))
    return point.x(), point.y()


def _click(ui, tree, names, column=0, double=False):
    ui.click_coords(*ui.run_on_main(lambda: _point(tree, names, column)),
                    double=double)
    time.sleep(0.3)


def _current(tree):
    """The names of the current item, from the top."""
    item, names = tree.currentItem(), []
    while item is not None:
        names.insert(0, item.text(0))
        item = item.parent()
    return tuple(names)


def _rows(tree):
    """Each row's (description, test file), by its path, in tree order."""
    rows = {}

    def walk(parent, prefix):
        for i in range(parent.childCount()):
            item = parent.child(i)
            rows[prefix + item.text(0)] = (item.text(1), item.text(2))
            walk(item, f'{prefix}{item.text(0)}/')
    walk(tree.invisibleRootItem(), '')
    return list(rows.items())


def _edit_cell(ui, tree, names, column, text):
    """Double-click a cell, replace its text and press Enter."""
    _open_editor(ui, tree, names, column)
    ui.hotkey('ctrl', 'a')
    if text:
        ui.type_text(text)
    else:
        ui.press('backspace')
    ui.press('enter')
    time.sleep(0.3)


def _open_editor(ui, tree, names, column):
    _click(ui, tree, names, column, double=True)
    ui.wait_until(lambda: tree.state() == QAbstractItemView.EditingState,
                  message=f"Double-clicking {names} didn't edit it")


def _drag(ui, start, end):
    """Drag with the mouse between two screen points."""
    ui.move_mouse(*start)
    pyautogui.mouseDown(*start)
    pyautogui.moveTo(start[0] + 20, start[1], duration=0.2)
    pyautogui.moveTo(*end, duration=0.5)
    time.sleep(0.3)
    pyautogui.mouseUp(*end)
    time.sleep(0.5)


def _clear_notes(ui, main):
    manager = main.notification_manager
    ui.run_on_main(lambda: [manager.remove_notification(n)
                            for n in list(manager.notifications)])


def _warned(ui, main, text):
    ui.wait_until(
        lambda: any(text in shown for shown in pg._notifications(main)),
        timeout=5, message=f"No warning {text!r}")


def _box_text(ui):
    """The text of the message box that's open."""
    def text():
        box = open_dialog()
        return isinstance(box, QMessageBox) and box.text()
    return ui.wait_until(text, message="No message box opened")


def _add_feature(ui, features, name):
    """Click Add and enter ``name``. None cancels."""
    ui.click_widget(features.tree_buttons.inner_widget.btn_add)
    dialog = ui.wait_for_modal(QInputDialog)
    assert ui.run_on_main(lambda: (dialog.windowTitle(), dialog.labelText())) == (
        'Add Feature', 'Enter a name:')
    if name is None:
        ui.press('esc')
    else:
        ui.type_text(name)
        ui.press('enter')
    ui.wait_until(lambda: not dialog.isVisible(), message="The dialog didn't close")


def _feature_steps(main, ui, side, root):
    features = side.pages['Features']
    tree = features.tree
    buttons = features.tree_buttons.inner_widget
    root_file = root / 'features.yaml'
    plugin_file = root / 'src' / 'plugins' / 'zzplug' / 'features.yaml'

    with ui.feature('Plugins/projects/Project types/Application'):
        tabs = ui.run_on_main(lambda: [
            side.content.tabText(i) for i in range(side.content.count())])
        assert tabs == ['Files', 'Features', 'Tests', 'Context'], tabs
        ui.click_tab(side.content, 'Features')
        ui.wait_until(features.isVisible, message="The Features tab didn't show")

    with ui.feature('Plugins/projects/Project types/Application/Features/tree'):
        _reset(ui, side, root)
        rows = ui.run_on_main(lambda: _rows(tree))
        assert rows == [
            ('Alpha', ('First feature', '')),
            ('Alpha/Sub', ('A sub feature', 'gui/pages/zz_page.py')),
            ('Alpha/Other', ('Another sub feature', 'gui/pages/zz_page.py')),
            ('Beta', ('Second feature', 'main_test.py')),
            ('Gamma', ('Third feature', 'gui/pages/zz_page.py')),
            ('Plugins', ('Plugin features', '')),
            ('Plugins/zzplug', ('', '')),
            ('Plugins/zzplug/Widget', ('A plugin feature', '')),
        ], rows

    with ui.feature('Plugins/projects/Project types/Application/Features'):
        _reset(ui, side, root)
        _click(ui, tree, ('Plugins', 'zzplug', 'Widget'))
        _add_feature(ui, features, 'Gadget')
        ui.wait_until(lambda: list(_yaml(plugin_file)) == ['Widget', 'Gadget'],
                      message="The plugin's features.yaml didn't get Gadget")
        assert root_file.read_text() == FEATURES_YAML, (
            "The project's features.yaml was rewritten, though it didn't change")
        ui.wait_until(lambda: _current(tree) == ('Plugins', 'zzplug', 'Gadget'),
                      message="The new plugin feature isn't selected")

    with ui.feature('Plugins/projects/Project types/Application/Features/add'):
        _reset(ui, side, root)
        _click(ui, tree, ('Beta',))
        _add_feature(ui, features, 'Delta')
        ui.wait_until(lambda: list(_yaml(root_file)) == [
            'Alpha', 'Beta', 'Delta', 'Gamma', 'Plugins'],
            message="Delta wasn't added after Beta")
        assert _yaml(root_file)['Delta'] == {'desc': ''}
        ui.wait_until(lambda: _current(tree) == ('Delta',),
                      message="The new feature isn't selected")
        ui.click_widget(buttons.btn_refresh)
        ui.wait_until(lambda: tree.currentItem() is None,
                      message="Refresh kept a selection")
        _add_feature(ui, features, 'Omega')
        ui.wait_until(lambda: list(_yaml(root_file))[-1] == 'Omega',
                      message="With nothing selected, Omega wasn't added last")
        text = root_file.read_text()
        _add_feature(ui, features, None)
        _add_feature(ui, features, '')
        _add_feature(ui, features, '   ')
        time.sleep(0.3)
        assert root_file.read_text() == text, "Cancel or an empty name changed it"

    with ui.feature('Plugins/projects/Project types/Application/Features/duplicate name'):
        _reset(ui, side, root)
        _clear_notes(ui, main)
        _click(ui, tree, ('Alpha',))
        _add_feature(ui, features, 'Beta')
        _warned(ui, main, "Can't change features.yaml: 'Beta' already exists there")
        _click(ui, tree, ('Alpha', 'Sub'))
        _add_feature(ui, features, 'Other')
        _warned(ui, main, "'Other' already exists there")
        assert root_file.read_text() == FEATURES_YAML, "A duplicate changed the file"

    with ui.feature('Plugins/projects/Project types/Application/Features/named desc'):
        _reset(ui, side, root)
        _clear_notes(ui, main)
        _edit_cell(ui, tree, ('Gamma',), 0, 'desc')
        _warned(ui, main, "a feature can't be named 'desc'")
        ui.wait_until(lambda: 'Gamma' in ui.tree_names(tree),
                      message="The refused rename wasn't undone in the tree")
        _clear_notes(ui, main)
        _click(ui, tree, ('Beta',))
        _add_feature(ui, features, 'desc')
        _warned(ui, main, "a feature can't be named 'desc'")
        assert root_file.read_text() == FEATURES_YAML, "'desc' changed the file"

    page_tests = root / 'tests' / 'gui' / 'pages' / 'zz_page.py'
    with ui.feature('Plugins/projects/Project types/Application/Features/rename'):
        _reset(ui, side, root)
        _edit_cell(ui, tree, ('Alpha',), 0, 'Alfa')
        ui.wait_until(lambda: list(_yaml(root_file)) == [
            'Alfa', 'Beta', 'Gamma', 'Plugins'], message="Alpha wasn't renamed in place")
        assert list(_yaml(root_file)['Alfa']) == ['desc', 'Sub', 'Other']
        assert _steps(page_tests) == ['Alfa/Sub', 'Alfa/Other', 'Nope', 'Gamma'], (
            _steps(page_tests))
        ui.wait_until(lambda: _current(tree) == ('Alfa',),
                      message="The renamed feature isn't selected")
        text = root_file.read_text()
        _edit_cell(ui, tree, ('Beta',), 0, '')
        ui.wait_until(lambda: 'Beta' in ui.tree_names(tree),
                      message="An empty name wasn't undone")
        assert root_file.read_text() == text, "An empty name changed the file"

    with ui.feature('Plugins/projects/Project types/Application/Features/edit description'):
        _reset(ui, side, root)
        _open_editor(ui, tree, ('Beta',), 1)
        assert ui.run_on_main(lambda: any(
            editor.isVisible()
            for editor in tree.viewport().findChildren(QPlainTextEdit))), (
            "The description isn't edited in a multi-line editor")
        ui.hotkey('ctrl', 'a')
        ui.type_text('Edited desc')
        ui.press('enter')
        ui.type_text('line two')
        _click(ui, tree, ('Beta',))
        ui.wait_until(
            lambda: _yaml(root_file)['Beta'] == {'desc': 'Edited desc\nline two'},
            message="The edited description wasn't saved")
        _open_editor(ui, tree, ('Alpha',), 1)
        ui.hotkey('ctrl', 'a')
        ui.type_text('New')
        _click(ui, tree, ('Alpha',))
        ui.wait_until(lambda: _yaml(root_file)['Alpha']['desc'] == 'New',
                      message="Alpha's description wasn't saved")
        assert list(_yaml(root_file)['Alpha']) == ['desc', 'Sub', 'Other']

    with ui.feature('Plugins/projects/Project types/Application/Features/delete'):
        _reset(ui, side, root)
        _click(ui, tree, ('Alpha',))
        ui.click_widget(buttons.btn_delete)
        assert _box_text(ui) == "Delete the feature 'Alpha' and its sub-features?"
        ui.confirm(QMessageBox.No)
        assert root_file.read_text() == FEATURES_YAML, "No deleted it"
        _click(ui, tree, ('Beta',))
        ui.click_widget(buttons.btn_delete)
        assert _box_text(ui) == "Delete the feature 'Beta'?"
        ui.confirm(QMessageBox.Yes)
        ui.wait_until(lambda: list(_yaml(root_file)) == ['Alpha', 'Gamma', 'Plugins'],
                      message="Yes didn't delete Beta")
        ui.wait_until(lambda: 'Beta' not in ui.tree_names(tree),
                      message="Beta is still in the tree")

    with ui.feature("Plugins/projects/Project types/Application/Features/plugin can't be deleted"):
        _reset(ui, side, root)
        refused = "'zzplug' is a plugin, which can't be moved, renamed or deleted"
        _clear_notes(ui, main)
        _click(ui, tree, ('Plugins', 'zzplug'))
        ui.click_widget(buttons.btn_delete)
        assert _box_text(ui) == "Delete the feature 'zzplug' and its sub-features?"
        ui.confirm(QMessageBox.Yes)
        _warned(ui, main, refused)
        _clear_notes(ui, main)
        _edit_cell(ui, tree, ('Plugins', 'zzplug'), 0, 'zzx')
        _warned(ui, main, refused)
        ui.wait_until(lambda: 'zzplug' in ui.tree_names(tree),
                      message="The refused rename wasn't undone")
        assert ui.run_on_main(lambda: not (
            _find(tree, ('Plugins', 'zzplug')).flags() & Qt.ItemIsDragEnabled)), (
            "A plugin can be dragged")
        start = ui.run_on_main(lambda: _point(tree, ('Plugins', 'zzplug')))
        end = ui.run_on_main(lambda: _point(tree, ('Alpha',)))
        _drag(ui, start, end)
        assert plugin_file.read_text() == PLUGIN_YAML, "The plugin's file changed"
        assert root_file.read_text() == FEATURES_YAML, "The project's file changed"
        assert ui.run_on_main(lambda: _find(tree, ('Plugins', 'zzplug')) is not None)

    with ui.feature('Plugins/projects/Project types/Application/Features/reorder'):
        _reset(ui, side, root)
        start = ui.run_on_main(lambda: _point(tree, ('Gamma',)))
        end = ui.run_on_main(lambda: _point(tree, ('Alpha',), edge='top'))
        _drag(ui, start, end)
        ui.wait_until(lambda: list(_yaml(root_file)) == [
            'Gamma', 'Alpha', 'Beta', 'Plugins'], timeout=5,
            message="Dragging Gamma to the top didn't rewrite the file")
        assert list(_yaml(root_file)['Alpha']) == ['desc', 'Sub', 'Other']
        _reset(ui, side, root)
        start = ui.run_on_main(lambda: _point(tree, ('Beta',)))
        end = ui.run_on_main(lambda: _point(tree, ('Gamma',)))
        _drag(ui, start, end)
        ui.wait_until(lambda: list(_yaml(root_file)) == ['Alpha', 'Gamma', 'Plugins'],
                      timeout=5, message="Dropping Beta on Gamma didn't move it")
        assert _yaml(root_file)['Gamma'] == {
            'desc': 'Third feature', 'Beta': {'desc': 'Second feature'}}
        assert _steps(root / 'tests' / 'main_test.py') == ['Gamma/Beta'], (
            "The moved feature's step wasn't pointed at its new path")

    with ui.feature('Plugins/projects/Project types/Application/Features/changed on disk'):
        _reset(ui, side, root)
        _clear_notes(ui, main)
        _click(ui, tree, ('Beta',))
        changed = FEATURES_YAML + 'Delta:\n  desc: Added outside\n'
        root_file.write_text(changed)
        ui.click_widget(buttons.btn_delete)
        ui.confirm(QMessageBox.Yes)
        _warned(ui, main, "Can't change features.yaml: it changed since the "
                          "features were loaded")
        ui.wait_until(lambda: 'Delta' in ui.tree_names(tree),
                      message="The tree didn't reload the changed file")
        assert root_file.read_text() == changed, "The refused change was written"

    with ui.feature('Plugins/projects/Project types/Application/Features/invalid file'):
        cases = (
            ({'features.yaml': '- a\n- b\n'}, 'expected a mapping of features'),
            ({'features.yaml': 'Alpha: 3\n'}, "'Alpha' is not a feature"),
            ({'features.yaml': 'Alpha:\n  desc: [1]\n'}, 'a desc is not text'),
            ({'features.yaml': 'Alpha: [\n'}, ''),
            ({'src/plugins/zzplug/features.yaml': '- x\n'},
             'expected a mapping of features'),
        )
        for files, error in cases:
            _reset(ui, side, root, files)
            _clear_notes(ui, main)
            ui.click_widget(buttons.btn_refresh)
            _warned(ui, main, f"Can't read features.yaml: {error}")
            ui.wait_until(lambda: not ui.tree_names(tree),
                          message=f"{files} didn't empty the tree")
        _reset(ui, side, root)
        assert 'Alpha' in ui.tree_names(tree), "A valid file didn't load again"

    with ui.feature('Plugins/projects/Project types/Application/Features/refresh'):
        _reset(ui, side, root)
        root_file.write_text(FEATURES_YAML + 'Delta:\n  desc: Added outside\n')
        plugin_file.write_text(PLUGIN_YAML + 'Gadget:\n  desc: Another\n')
        assert 'Delta' not in ui.tree_names(tree)
        ui.click_widget(buttons.btn_refresh)
        ui.wait_until(lambda: {'Delta', 'Gadget'} <= set(ui.tree_names(tree)),
                      message="Refresh didn't reload the files")

    with ui.feature('Plugins/projects/Project types/Application/Features/code popup'):
        _reset(ui, side, root)
        popup = features.code_popup
        ui.move_mouse(*ui.run_on_main(lambda: _point(tree, ('Alpha', 'Sub'), 2)))
        ui.wait_until(
            lambda: popup.isVisible() and popup.code_wgt.get_value() == 'sub = 1',
            message="Hovering the Test cell didn't show the step's code")
        ui.move_mouse(*ui.run_on_main(lambda: _point(tree, ('Alpha', 'Sub'), 0)))
        ui.wait_until(lambda: not popup.isVisible(),
                      message="The popup stayed outside the Test cell")
        ui.move_mouse(*ui.run_on_main(lambda: _point(tree, ('Alpha',), 2)))
        time.sleep(0.3)
        assert not ui.run_on_main(popup.isVisible), "A feature without a step popped up"


def _open_module(ui, tests, name):
    ui.click_tree_item_cell(tests.module_tree, name, 0)
    ui.wait_until(tests.tests_tree.isVisible,
                  message=f"Selecting {name} didn't show its steps")


def _open_add_test(ui, steps):
    ui.click_widget(steps.tree_buttons.inner_widget.btn_add)
    dialog = ui.wait_for_modal(QInputDialog)
    assert ui.run_on_main(lambda: (dialog.windowTitle(), dialog.labelText())) == (
        'Add Test', 'Feature to test:')
    return dialog


def _add_test(ui, steps, name):
    """Add a step for the feature ``name``, and return the features that
    were offered."""
    dialog = _open_add_test(ui, steps)
    combo = ui.run_on_main(lambda: dialog.findChild(QComboBox))
    offered = ui.run_on_main(lambda: [combo.itemText(i) for i in range(combo.count())])
    pg._choose_combo_row(ui, combo, name)
    ui.click_widget(ui.run_on_main(lambda: dialog.findChild(
        QDialogButtonBox).button(QDialogButtonBox.Ok)))
    ui.wait_until(lambda: not dialog.isVisible(), message="Add Test didn't close")
    return offered


def _confirm_dialog():
    return next((w for w in QApplication.topLevelWidgets()
                 if isinstance(w, CONFIRM) and w.isVisible()), None)


def _confirm_state(ui):
    """The open Confirm_Dialog's title, text and whether its action is
    enabled."""
    dialog = ui.wait_until(_confirm_dialog, message="No confirm dialog opened")
    return ui.run_on_main(lambda: (
        dialog.windowTitle(), dialog.findChild(QLabel).text(),
        dialog.action_btn.isEnabled()))


def _click_confirm(ui, text):
    ui.click_widget(ui.run_on_main(lambda: next(
        b for b in _confirm_dialog().findChildren(QPushButton) if b.text() == text)))
    ui.wait_until(lambda: _confirm_dialog() is None,
                  message="The confirm dialog didn't close")


def _test_steps(main, ui, side, root):
    tests = side.pages['Tests']
    steps = tests.tests_tree
    buttons = steps.tree_buttons.inner_widget
    page_tests = root / 'tests' / 'gui' / 'pages' / 'zz_page.py'
    main_tests = root / 'tests' / 'main_test.py'
    log = root / 'run_tests.log'
    refresh = ui.run_on_main(lambda: next(
        b for b in tests.findChildren(IconButton)
        if b.toolTip() == 'Reload tests and results'))

    with ui.feature('Plugins/projects/Project types/Application/Tests'):
        _reset(ui, side, root)
        ui.click_tab(side.content, 'Tests')
        ui.wait_until(tests.isVisible, message="The Tests tab didn't show")
        assert ui.run_on_main(lambda: (
            tests.status.text(), tests.run_btn.isEnabled(),
            tests.module_tree.isVisible(), steps.isVisible(),
        )) == ('No test run yet', False, True, False)

    with ui.feature('Plugins/projects/Project types/Application/Tests/modules'):
        def modules():
            tree = tests.module_tree
            top = [tree.topLevelItem(i) for i in range(tree.topLevelItemCount())]
            return [
                (item.text(0), item.isDisabled(), item.toolTip(0),
                 [(item.child(j).text(0), item.child(j).toolTip(0))
                  for j in range(item.childCount())])
                for item in top
            ], top[1].isExpanded()
        assert ui.run_on_main(modules) == ([
            ('Generic', False, 'tests/main_test.py', []),
            ('pages', False, '', [('zz_new', 'gui/pages/zz_new.py'),
                                  ('zz_page', 'gui/pages/zz_page.py')]),
            ('daemons', True, '', []),
        ], True), ui.run_on_main(modules)

    with ui.feature('Plugins/projects/Project types/Application/Tests/add scaffold'):
        tree = tests.module_tree
        ui.move_mouse(*ui.run_on_main(lambda: _point(tree, ('daemons',))))
        cell = ui.wait_until(lambda: tree.itemWidget(_find(tree, ('daemons',)), 0),
                             message="Hovering daemons showed no button")
        button = ui.run_on_main(lambda: cell.findChild(QPushButton))
        assert ui.run_on_main(button.text) == 'Add scaffold'
        ui.click_widget(button)
        title, text, enabled = _confirm_state(ui)
        assert title == 'Add Test Scaffold' and not enabled, (title, enabled)
        assert 'The daemons module type has no test scaffold, so its tests never run.' in text, text
        _click_confirm(ui, 'Cancel')
        ui.move_mouse(*ui.run_on_main(lambda: _point(tree, ('pages',))))
        ui.wait_until(lambda: tree.itemWidget(_find(tree, ('daemons',)), 0) is None,
                      message="The button stayed after the mouse left")
        assert ui.run_on_main(lambda: tree.itemWidget(_find(tree, ('pages',)), 0)) is None, (
            "A module type with a scaffold has an Add scaffold button")

    with ui.feature('Plugins/projects/Project types/Application/Tests/steps'):
        _reset(ui, side, root)
        _open_module(ui, tests, 'zz_page')
        assert ui.tree_names(steps.tree) == ['Alpha', 'Sub', 'Other', 'Nope', 'Gamma']

        def marks():
            return {
                name: (item.data(0, Qt.UserRole) == 'folder',
                       item.foreground(0).color() == QColor('red'), item.toolTip(0))
                for item in steps.tree.findItems('', Qt.MatchContains | Qt.MatchRecursive)
                for name in [item.text(0)]
            }
        assert ui.run_on_main(marks) == {
            'Alpha': (True, False, ''), 'Sub': (False, False, ''),
            'Other': (False, False, ''), 'Nope': (False, True, 'Not a feature'),
            'Gamma': (False, False, ''),
        }, ui.run_on_main(marks)
        _open_module(ui, tests, 'Generic')
        assert ui.tree_names(steps.tree) == ['Beta']
        _clear_notes(ui, main)
        page_tests.write_text('def Scaffolded_Test(:\n')
        _open_module(ui, tests, 'zz_page')
        _warned(ui, main, "Can't read zz_page.py")
        assert not ui.tree_names(steps.tree), "An unreadable file shows steps"

    with ui.feature('Plugins/projects/Project types/Application/Tests/step code'):
        _reset(ui, side, root)
        _open_module(ui, tests, 'zz_page')
        ui.click_tree_item_cell(steps.tree, 'Sub', 0)
        fields = steps.config_widget.widgets
        ui.wait_until(steps.config_widget.isVisible,
                      message="Selecting a step didn't show its code")
        assert ui.run_on_main(lambda: (
            fields[0].description_wgt.get_value(), fields[1].code_wgt.get_value(),
            fields[0].description_wgt.widget.isReadOnly(),
            fields[1].code_wgt.widget.isReadOnly(),
        )) == ('A sub feature', 'sub = 1', True, True)
        ui.click_tree_item_cell(steps.tree, 'Gamma', 0)
        ui.wait_until(lambda: fields[1].code_wgt.get_value() == 'gamma = 3',
                      message="Gamma's code wasn't shown")
        assert ui.run_on_main(fields[0].description_wgt.get_value) == 'Third feature'
        ui.click_tree_item_cell(steps.tree, 'Alpha', 0)
        ui.wait_until(lambda: not steps.config_widget.isVisible(),
                      message="A folder shows code")

    with ui.feature('Plugins/projects/Project types/Application/Tests/add test'):
        _reset(ui, side, root)
        _open_module(ui, tests, 'zz_page')
        ui.click_tree_item_cell(steps.tree, 'Sub', 0)
        offered = _add_test(ui, steps, 'Plugins/zzplug/Widget')
        assert offered == ['Alpha', 'Plugins', 'Plugins/zzplug',
                           'Plugins/zzplug/Widget'], offered
        ui.wait_until(lambda: _steps(page_tests) == [
            'Alpha/Sub', 'Plugins/zzplug/Widget', 'Alpha/Other', 'Nope', 'Gamma'],
            message="The step wasn't added after Sub")
        assert ("        sub = 1\n    with ui.feature('Plugins/zzplug/Widget'):\n"
                "        pass\n") in page_tests.read_text()
        ui.wait_until(lambda: _current(steps.tree)[-1:] == ('Widget',),
                      message="The new step isn't selected")
        text = page_tests.read_text()
        _open_add_test(ui, steps)
        ui.press('esc')
        ui.wait_until(lambda: not isinstance(open_dialog(), QInputDialog),
                      message="Esc didn't close Add Test")
        assert page_tests.read_text() == text, "Cancel added a step"
        _click(ui, steps.tree, ('Alpha',))
        _add_test(ui, steps, 'Alpha')
        ui.wait_until(lambda: _steps(page_tests) == [
            'Alpha/Sub', 'Plugins/zzplug/Widget', 'Alpha/Other', 'Alpha', 'Nope',
            'Gamma'], message="A folder's step wasn't added after its last one")
        _open_module(ui, tests, 'zz_new')
        _add_test(ui, steps, 'Plugins')
        new_tests = root / 'tests' / 'gui' / 'pages' / 'zz_new.py'
        ui.wait_until(new_tests.is_file, message="No test file was created")
        assert new_tests.read_text() == (
            "def Scaffolded_Test(self, main, ui):\n"
            "    with ui.feature('Plugins'):\n        pass\n"), new_tests.read_text()
        _reset(ui, side, root, {'tests/main_test.py': 'import os\n'})
        _open_module(ui, tests, 'Generic')
        _add_test(ui, steps, 'Beta')
        ui.wait_until(lambda: 'def test_main' in main_tests.read_text(),
                      message="No test function was added to main_test.py")
        assert main_tests.read_text() == (
            "import os\n\n\ndef test_main(main, ui):\n"
            "    with ui.feature('Beta'):\n        pass\n"), main_tests.read_text()

    with ui.feature('Plugins/projects/Project types/Application/Tests/delete test'):
        _reset(ui, side, root)
        _open_module(ui, tests, 'zz_page')
        ui.click_tree_item_cell(steps.tree, 'Sub', 0)
        ui.click_widget(buttons.btn_delete)
        assert _box_text(ui) == (
            "Delete the test 'Sub'? This deletes its code from zz_page.py.")
        ui.confirm(QMessageBox.No)
        assert page_tests.read_text() == PAGE_TESTS, "No deleted the step"
        ui.click_widget(buttons.btn_delete)
        ui.confirm(QMessageBox.Yes)
        ui.wait_until(lambda: _steps(page_tests) == ['Alpha/Other', 'Nope', 'Gamma'],
                      message="Yes didn't delete Sub")
        assert '# Checks the sub feature' not in page_tests.read_text(), (
            "The step's comment was left behind")
        ui.click_tree_item_cell(steps.tree, 'Gamma', 0)
        ui.click_widget(buttons.btn_delete)
        ui.confirm(QMessageBox.Yes)
        ui.wait_until(lambda: _steps(page_tests) == ['Alpha/Other', 'Nope'],
                      message="Yes didn't delete Gamma")
        assert '    if main:\n        pass\n' in page_tests.read_text(), (
            "The emptied block has no pass")
        _reset(ui, side, root)
        _open_module(ui, tests, 'zz_page')
        _click(ui, steps.tree, ('Alpha',))
        ui.click_widget(buttons.btn_delete)
        assert _box_text(ui) == (
            "Delete the folder 'Alpha' and its 2 tests? This deletes their "
            "code from zz_page.py.")
        ui.confirm(QMessageBox.Yes)
        ui.wait_until(lambda: _steps(page_tests) == ['Nope', 'Gamma'],
                      message="Deleting the folder didn't delete its steps")
        _clear_notes(ui, main)
        ui.click_tree_item_cell(steps.tree, 'Nope', 0)
        changed = PAGE_TESTS.replace("'Nope'", "'Nope2'")
        page_tests.write_text(changed)
        ui.click_widget(buttons.btn_delete)
        ui.confirm(QMessageBox.Yes)
        _warned(ui, main, "Can't change zz_page.py: it changed since the tests "
                          "were loaded")
        assert page_tests.read_text() == changed, "The refused delete was written"

    with ui.feature('Plugins/projects/Project types/Application/Tests/reorder'):
        _reset(ui, side, root)
        _open_module(ui, tests, 'zz_page')
        start = ui.run_on_main(lambda: _point(steps.tree, ('Alpha', 'Other')))
        end = ui.run_on_main(lambda: _point(steps.tree, ('Alpha', 'Sub'), edge='upper'))
        _drag(ui, start, end)
        ui.wait_until(lambda: _steps(page_tests) == [
            'Alpha/Other', 'Alpha/Sub', 'Nope', 'Gamma'], timeout=5,
            message="Dragging Other above Sub didn't rewrite the file")
        text = page_tests.read_text()
        assert (text.index("'Alpha/Other'") < text.index('# Checks the sub feature')
                < text.index("'Alpha/Sub'")), "The comment didn't move with its step"
        _reset(ui, side, root)
        _open_module(ui, tests, 'zz_page')
        _clear_notes(ui, main)
        start = ui.run_on_main(lambda: _point(steps.tree, ('Gamma',)))
        end = ui.run_on_main(lambda: _point(steps.tree, ('Nope',), edge='upper'))
        _drag(ui, start, end)
        _warned(ui, main, "can't move to a block indented differently")
        assert page_tests.read_text() == PAGE_TESTS, "The refused move was written"
        ui.wait_until(lambda: ui.tree_names(steps.tree) == [
            'Alpha', 'Sub', 'Other', 'Nope', 'Gamma'],
            message="The tree didn't go back to the file's order")

    with ui.feature('Plugins/projects/Project types/Application/Tests/run'):
        _reset(ui, side, root)
        assert not ui.run_on_main(tests.run_btn.isEnabled), (
            "Run is enabled without scripts/run_tests.sh")
        script = root / 'scripts' / 'run_tests.sh'
        fx._write(root, {'scripts/run_tests.sh': RUN_SCRIPT})
        script.chmod(0o755)
        ui.click_widget(refresh)
        ui.wait_until(tests.run_btn.isEnabled,
                      message="Run isn't enabled with scripts/run_tests.sh")
        ui.click_widget(tests.run_btn)
        title, text, enabled = _confirm_state(ui)
        assert (title, enabled) == ('Run Tests', True) and 'Press Esc' in text, text
        _click_confirm(ui, 'Cancel')
        time.sleep(1.5)
        assert not log.exists(), "Cancel ran the tests"
        ui.click_widget(tests.run_btn)
        _confirm_state(ui)
        _click_confirm(ui, 'Run')
        ui.wait_until(lambda: tests.status.text() == 'Running...'
                      and not tests.run_btn.isEnabled(),
                      message="The run didn't show Running...")
        ui.wait_until(
            lambda: tests.status.text().endswith('  Summary: 2/2 passed, 0 failed'),
            timeout=15, message="The run's summary wasn't shown when it ended")
        assert ui.run_on_main(lambda: (
            tests.run_btn.isEnabled(),
            tests.process.state() == QProcess.NotRunning)) == (True, True)

    with ui.feature('Plugins/projects/Project types/Application/Tests/last run'):
        _reset(ui, side, root)
        ui.click_widget(refresh)
        assert ui.run_on_main(tests.status.text) == 'No test run yet'
        for text, summary in (
            ('started\n', 'Run did not finish'),
            ('Summary: 1/2 passed, 1 failed\nmore output\n',
             'Summary: 1/2 passed, 1 failed'),
            ('Summary: 1/2 passed, 1 failed\nTests stopped by user.\n',
             'Tests stopped by user.'),
        ):
            log.write_text(text)
            when = time.strftime('%Y-%m-%d %H:%M',
                                 time.localtime(os.path.getmtime(log)))
            ui.click_widget(refresh)
            ui.wait_until(lambda: tests.status.text() == f'{when}  {summary}',
                          message=f"The status isn't {summary!r}: "
                                  f"{ui.run_on_main(tests.status.text)!r}")


def test_application_step_parsing(main, ui):
    folder = Path(tempfile.mkdtemp(prefix='zz_steps_'))
    try:
        with ui.feature('Plugins/projects/Project types/Application/Tests/step parsing'):
            path = folder / 'zz_test.py'
            path.write_text(PARSE_SOURCE)
            steps = STEPS.read_steps(path)
            assert [step.name for step in steps] == [
                'A/B', 'A/{name}/C', 'Double quoted', "PATH + '/D'"], steps
            assert [step.code for step in steps] == [
                'a = 1\n\nb = 2', 'pass', 'if True:\n    c = 3', 'pass'], steps
            assert [step.index for step in steps] == [0, 1, 2, 3]
            lines = PARSE_SOURCE.splitlines()
            first = STEPS.find_calls(PARSE_SOURCE)[0]
            assert (first.start, first.end) == (
                lines.index('    # First comment') + 1,
                lines.index('        b = 2') + 1), (first.start, first.end)
            assert STEPS.find_hooks('def helper():\n    pass\n') == []
    finally:
        shutil.rmtree(folder, ignore_errors=True)
