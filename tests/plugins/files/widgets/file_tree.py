import os
import shutil
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from unittest import SkipTest

import pyautogui
from PySide6.QtCore import QModelIndex, QPoint, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QApplication, QFormLayout, QInputDialog, QMenu,
                               QMessageBox, QPushButton, QTabBar)

from gui.demo import open_dialog
from gui.tests import scratch_window
from plugins.files.widgets import file_tree as ft
from plugins.files.widgets.file_tree import (FilePropertiesDialog, FileTree,
                                             FileTreeExtension)

P = 'Plugins/files'


def test_navigation(main, ui):
    layout = {'a/b/c.txt': 'c', 'a/d.txt': 'd', 'e': None}
    with _tree(main, ui, layout) as (tree, root):
        with ui.feature(f'{P}/Navigation/path bar'):
            _go(ui, tree, root / 'a')
            _wait_at(ui, tree, root / 'a', 'Typing a folder')

        with ui.feature(f'{P}/Navigation/path to a file'):
            _go(ui, tree, root / 'a' / 'd.txt')
            ui.wait_until(
                lambda: (tree.current_path, tree.current_file)
                == (root / 'a', root / 'a' / 'd.txt'),
                message="A file's path didn't open its folder with it current")
            assert _selected(ui, tree) == ['d.txt'], "The file isn't selected"

        with ui.feature(f'{P}/Navigation/open folder'):
            _click_row(ui, tree, 'b', double=True)
            _wait_at(ui, tree, root / 'a' / 'b', 'Double-clicking b')

        with ui.feature(f'{P}/Navigation/folder tree'):
            ui.click_coords(*_tree_point(ui, tree, root / 'e'))
            _wait_at(ui, tree, root / 'e', 'Selecting e in the tree')


def test_fixed_directory(main, ui):
    with _tree(main, ui, {'sub/x.txt': 'x'},
               fixed_directory=True) as (tree, root):
        with ui.feature(f'{P}/Navigation/fixed directory'):
            _click_row(ui, tree, 'sub', double=True)
            time.sleep(0.5)
            assert ui.run_on_main(lambda: tree.current_path) == root, (
                "Double-clicking a folder left the fixed folder")


def test_file_list(main, ui):
    layout = {'Beta': None, 'alpha': None, 'big.txt': 'x' * 2048,
              'a.py': 'print(1)\n', 'README': 'r', 'Zed.md': ''}
    with _tree(main, ui, layout) as (tree, root):
        with ui.feature(f'{P}/File list/sorting'):
            assert _names(ui, tree) == [
                'alpha', 'Beta', 'a.py', 'big.txt', 'README', 'Zed.md']
            by_size = (
                ['alpha', 'Beta', 'Zed.md', 'README', 'a.py', 'big.txt'],
                ['Beta', 'alpha', 'big.txt', 'a.py', 'README', 'Zed.md'])
            ui.click_coords(*ui.run_on_main(lambda: _header_point(
                tree.file_view.detail_view, 1)))
            ui.wait_until(lambda: _names(ui, tree) in by_size,
                          message="Clicking Size didn't sort by size")

        with ui.feature(f'{P}/File list/search'):
            ui.click_widget(tree.nav_panel.search_field)
            ui.type_text('A')
            ui.wait_until(
                lambda: sorted(_names(ui, tree)) == sorted(
                    ['alpha', 'Beta', 'a.py', 'README']),
                message="Searching 'A' didn't filter by name ignoring case")
            ui.hotkey('ctrl', 'a')
            ui.press('backspace')
            ui.wait_until(lambda: len(_names(ui, tree)) == 6,
                          message="Clearing the search didn't show all")

        with ui.feature(f'{P}/File list/live updates'):
            _click_row(ui, tree, 'a.py')
            (root / 'new.txt').write_text('new')
            ui.wait_until(lambda: 'new.txt' in _names(ui, tree),
                          message="A new file didn't show up")
            (root / 'Zed.md').unlink()
            ui.wait_until(lambda: 'Zed.md' not in _names(ui, tree),
                          message="A deleted file didn't go away")
            assert _selected(ui, tree) == ['a.py'], "The selection was lost"

        with ui.feature(f'{P}/File list/open file'):
            with _opened(ui, tree) as opened:
                _click_row(ui, tree, 'a.py', double=True)
                ui.wait_until(lambda: opened == [root / 'a.py'],
                              message="Double-clicking a file didn't open it")

    with ui.feature(f'{P}/File list/big folders'):
        many = {f'f{i:03}.txt': '' for i in range(250)}
        with _tree(main, ui, many) as (tree, root):
            def batches():
                model = ft.LazyFileSystemModel()
                model.setRootPath(str(root))
                top = QModelIndex()
                first = (model.rowCount(), model.canFetchMore(top))
                model.fetchMore(top)
                return first, (model.rowCount(), model.canFetchMore(top))
            assert ui.run_on_main(batches) == ((200, True), (250, False))


def test_file_operations(main, ui):
    layout = {'doc.txt': 'one', 'folder/inner.txt': 'two'}
    with _tree(main, ui, layout) as (tree, root), _clipboard_kept(ui):
        with ui.feature(f'{P}/File operations/new folder'):
            ui.click_widget(tree.nav_panel.new_folder_btn)
            ui.wait_for_modal(QInputDialog)
            ui.type_text('dir1')
            ui.press('enter')
            ui.wait_until(lambda: 'dir1' in _names(ui, tree),
                          message="New Folder didn't add it to the list")
            assert (root / 'dir1').is_dir()

        with ui.feature(f'{P}/File operations/rename'):
            _menu_action(ui, tree, 'doc.txt', 'Rename')
            ui.wait_for_modal(QInputDialog)
            ui.hotkey('ctrl', 'a')
            ui.type_text('src.txt')
            ui.press('enter')
            ui.wait_until(lambda: 'src.txt' in _names(ui, tree),
                          message="Rename didn't rename it in the list")
            assert not (root / 'doc.txt').exists()

        with ui.feature(f'{P}/File operations/delete'):
            _menu_action(ui, tree, 'folder', 'Delete')
            ui.confirm(QMessageBox.Yes)
            ui.wait_until(lambda: not (root / 'folder').exists(),
                          message="Delete didn't delete the folder")

        with ui.feature(f'{P}/File operations/copy and paste'):
            _click_row(ui, tree, 'src.txt')
            ui.hotkey('ctrl', 'c')
            assert _clipboard_paths(ui) == [root / 'src.txt']
            ui.hotkey('ctrl', 'v')
            ui.wait_until(lambda: (root / 'src (copy).txt').is_file(),
                          message="Pasting didn't make a copy")

        with ui.feature(f'{P}/File operations/paste into folder'):
            _click_row(ui, tree, 'src (copy).txt')
            ui.hotkey('ctrl', 'c')
            _menu_action(ui, tree, 'dir1', 'Paste Into')
            ui.wait_until(lambda: (root / 'dir1' / 'src (copy).txt').is_file(),
                          message="Paste Into didn't paste into the folder")

        with ui.feature(f'{P}/File operations/cut and paste'):
            _click_row(ui, tree, 'src.txt')
            ui.hotkey('ctrl', 'x')
            _click_row(ui, tree, 'dir1', double=True)
            _wait_at(ui, tree, root / 'dir1', 'Opening dir1')
            ui.hotkey('ctrl', 'v')
            ui.wait_until(lambda: (root / 'dir1' / 'src.txt').is_file()
                          and not (root / 'src.txt').exists(),
                          message="Pasting a cut didn't move it")


def test_context_menu(main, ui):
    layout = {'f.txt': 'hello', 'g.txt': 'g', 'h.txt': 'h',
              'dir/x.txt': 'xyz', 'dir/y.txt': 'abcd'}
    with _tree(main, ui, layout) as (tree, root), _clipboard_kept(ui):
        with ui.feature(f'{P}/Context menu/item menu'):
            with _opened(ui, tree) as opened:
                _menu_action(ui, tree, 'f.txt', 'Open')
                ui.wait_until(lambda: opened == [root / 'f.txt'],
                              message="Open didn't open the file")

        with ui.feature(f'{P}/Context menu/background menu'):
            _click_row(ui, tree, 'g.txt')
            ui.hotkey('ctrl', 'c')
            _menu(ui, ui.run_on_main(lambda: _empty_point(tree)))
            ui.choose_menu_action('Paste')
            ui.wait_until(lambda: (root / 'g (copy).txt').is_file(),
                          message="Paste didn't paste into the folder")

        with ui.feature(f'{P}/Context menu/whole selection'):
            _click_row(ui, tree, 'f.txt')
            _ctrl_click(ui, _row_of(ui, tree, 'g.txt'))
            _menu_action(ui, tree, 'g.txt', 'Copy')
            assert sorted(_clipboard_paths(ui)) == [root / 'f.txt',
                                                    root / 'g.txt']
            _menu_action(ui, tree, 'h.txt', 'Copy')
            assert _clipboard_paths(ui) == [root / 'h.txt'], (
                "An item outside the selection copied the selection")

        with ui.feature(f'{P}/Context menu/select all'):
            _menu_action(ui, tree, 'f.txt', 'Select All')
            ui.wait_until(lambda: len(tree.file_view.get_selected_items())
                          == len(os.listdir(root)),
                          message="Select All didn't select everything")

        with ui.feature(f'{P}/Context menu/properties'):
            _menu_action(ui, tree, 'dir', 'Properties')
            props = _properties(ui)
            assert (props['Name:'], props['Type:'], props['Size:']) == (
                'dir', 'Directory', '7.0 B'), props
            _close_properties(ui)


def test_options_menu(main, ui):
    layout = {'.secret.txt': 's', 'vis.txt': 'v'}
    with _tree(main, ui, layout) as (tree, root):
        with ui.feature(f'{P}/Options menu/show hidden files'):
            _option(ui, tree, 'Show Hidden Files')
            ui.wait_until(lambda: '.secret.txt' in _names(ui, tree),
                          message="Hidden files didn't show in the list")
            _option(ui, tree, 'Show Hidden Files')
            ui.wait_until(lambda: '.secret.txt' not in _names(ui, tree),
                          message="Hidden files didn't hide again")

        with ui.feature(f'{P}/Options menu/show files in tree'):
            _option(ui, tree, 'Show Files in Tree')
            ui.wait_until(lambda: tree.file_view_container.isHidden(),
                          message="The list didn't hide")
            ui.click_coords(*_tree_point(ui, tree, root / 'vis.txt'))
            ui.wait_until(lambda: tree.current_file == root / 'vis.txt',
                          message="Selecting a file in the tree didn't "
                                  "make it current")
            _option(ui, tree, 'Show Files in Tree')


def test_find_in_files(main, ui):
    layout = {
        'notes.txt': 'Hello World\nsecond line\nhello again\n',
        'sub/code.py': 'x = 1\n# HELLO\n',
        'node_modules/dep.js': 'hello',
        '.hidden.txt': 'hello',
        'bin.dat': b'hello\0\0binary',
        'huge.txt': 'hello\n' + 'x' * 2_100_000,
    }
    with _tree(main, ui, layout) as (tree, root):
        find = tree.nav_panel.find_in_files

        with ui.feature(f'{P}/Options menu/find in files'):
            _option(ui, tree, 'Find in Files')
            ui.wait_until(find.isVisible,
                          message="Find in Files didn't show the search")
            ui.click_widget(find.query_field)
            ui.type_text('hello')

        with ui.feature(f'{P}/Options menu/find in files/results'):
            ui.wait_until(lambda: _find_results(find) == {
                'notes.txt': ['1: Hello World', '3: hello again'],
                'code.py': ['2: # HELLO']},
                message="Searching 'hello' didn't find 3 in 2 files")

        with ui.feature(f'{P}/Options menu/find in files/skipped files'):
            found = {p.name for p, _ in ft.search_in_files(
                root, 'hello', show_hidden=True)}
            assert found == {'notes.txt', 'code.py', '.hidden.txt'}, found

        with ui.feature(f'{P}/Options menu/find in files/open result'):
            ui.click_tree_item_cell(find.tree, '3: hello again', 0)
            ui.wait_until(lambda: tree.current_file == root / 'notes.txt',
                          message="Clicking a match didn't open its file")
            _option(ui, tree, 'Find in Files')


def test_preview(main, ui):
    if 'txt' not in ui.run_on_main(FileTree.FilePreview.get_ext_studios):
        raise SkipTest("No studio opens .txt files")
    layout = {'one.txt': '1', 'two.txt': '2', 'three.txt': '3'}
    with _tree(main, ui, layout) as (tree, root):
        preview = tree.file_preview
        tabs = preview.tab_widget

        with ui.feature(f'{P}/Preview/open file'):
            _click_row(ui, tree, 'one.txt')
            ui.wait_until(lambda: list(preview.open_files)
                          == [str(root / 'one.txt')],
                          message="Selecting a file didn't open it")

        with ui.feature(f'{P}/Preview/preview tab'):
            _click_row(ui, tree, 'two.txt')
            ui.wait_until(lambda: list(preview.open_files)
                          == [str(root / 'two.txt')] and tabs.count() == 1,
                          message="The next file didn't replace the preview")

        with ui.feature(f'{P}/Preview/pin tab'):
            ui.click_coords(*ui.run_on_main(lambda: _tab_point(tabs, 0)),
                            double=True)
            ui.wait_until(lambda: not tabs.tabBar().tabData(0),
                          message="Double-clicking didn't pin the tab")
            _click_row(ui, tree, 'three.txt')
            ui.wait_until(lambda: tabs.count() == 2,
                          message="The pinned tab was replaced")

        with ui.feature(f'{P}/Preview/already open'):
            _click_row(ui, tree, 'two.txt')
            ui.wait_until(lambda: tabs.currentIndex() == 0,
                          message="Selecting an open file didn't switch")
            assert ui.run_on_main(tabs.count) == 2

        with ui.feature(f'{P}/Preview/close tab'):
            ui.click_widget(ui.run_on_main(lambda: _close_button(tabs)))
            ui.wait_until(lambda: tabs.count() == 1,
                          message="The close button didn't close it")


def test_recent_files(main, ui):
    if 'txt' not in ui.run_on_main(FileTree.FilePreview.get_ext_studios):
        raise SkipTest("No studio opens .txt files")
    layout = {'old.txt': 'o', 'new.txt': 'n', '.hidden.txt': 'h',
              'node_modules/m.txt': 'm', 'skip.zzz': 'z'}
    three_days = time.time() - 3 * 86400
    with _tree(main, ui, layout, mtimes={'old.txt': three_days}) as (
            tree, root):
        recent = tree.file_preview.recent_files

        with ui.feature(f'{P}/Preview/recent files'):
            rows = ui.wait_until(lambda: _recent_rows(recent),
                                 message="No recent files were listed")
            assert [r[0] for r in rows] == ['new.txt', 'old.txt'], rows
            ui.click_tree_item_cell(recent.tree, 'old.txt', 0)
            ui.wait_until(lambda: tree.current_file == root / 'old.txt',
                          message="Clicking a recent file didn't open it")

        with ui.feature(f'{P}/Preview/recent files/skipped'):
            found = ft.scan_recent_files(root, {'txt'}, max_files=1)
            assert [Path(p).name for _, p in found] == ['new.txt'], found


def test_extensions(main, ui):
    with _tree(main, ui, {'a.py': '', 'b.txt': '', 'sub': None}) as (
            tree, root):
        with ui.feature(f'{P}/Extensions'):
            ext = ui.run_on_main(lambda: _add_extension(tree))
            _go(ui, tree, root / 'sub')
            _wait_at(ui, tree, root / 'sub', 'Typing sub')
            assert ui.run_on_main(lambda: ext.refreshed) >= 1, (
                "Navigating didn't refresh the extension")
            ui.click_widget(tree.nav_panel.back_btn)
            _wait_at(ui, tree, root, 'Back')
            colors = ui.run_on_main(lambda: {
                name: tree.file_view.file_model.data(
                    tree.file_view.file_model.indexFromName(name),
                    Qt.ForegroundRole)
                for name in ('a.py', 'b.txt')})
            assert colors == {'a.py': QColor('#ff0000'), 'b.txt': None}, (
                f"Item colours aren't the extension's: {colors}")
            _menu_action(ui, tree, 'a.py', 'ZZ ext item')
            ui.wait_until(lambda: ext.menu_paths == [root / 'a.py'],
                          message="The extension's menu item didn't run")
            _option(ui, tree, 'ZZ ext option')
            ui.wait_until(lambda: ext.option_clicks == 1,
                          message="The extension's option didn't run")


def test_page_state(main, ui):
    root = Path(tempfile.mkdtemp(prefix='ap_files_')).resolve()
    _make(root, {'sub/a.txt': 'a'})
    try:
        with ui.feature(f'{P}/Page state'):
            with _tree(main, ui, root=root) as (tree, _):
                _go(ui, tree, root / 'sub')
                _wait_at(ui, tree, root / 'sub', 'Typing sub')
                _click_row(ui, tree, 'a.txt')
                ui.wait_until(lambda: tree.current_file
                              == root / 'sub' / 'a.txt')
                state = ui.run_on_main(tree.get_page_state)
            with _tree(main, ui, root=root) as (tree, _):
                ui.run_on_main(lambda: tree.set_page_state(state))
                ui.wait_until(
                    lambda: (tree.current_path, tree.current_file)
                    == (root / 'sub', root / 'sub' / 'a.txt'),
                    message="set_page_state didn't restore the state")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_agent_tools(main, ui):
    layout = {'sub/c.txt': 'c', 'b.txt': 'b', 'Adir': None}
    with _tree(main, ui, layout) as (tree, root):
        with ui.feature(f'{P}/Agent tools/list_directory()'):
            assert ui.run_on_main(tree.list_directory) == 'Adir/\nsub/\nb.txt'

        with ui.feature(f'{P}/Agent tools/invalid paths'):
            try:
                ui.run_on_main(lambda: tree.select('../..'))
            except ValueError as e:
                assert 'outside the root' in str(e), e
            else:
                raise AssertionError("Selecting outside the root didn't fail")

        with ui.feature(f'{P}/Agent tools/select()'):
            ui.run_on_main(lambda: tree.select('sub/c.txt'))
            ui.wait_until(lambda: tree.current_file == root / 'sub' / 'c.txt',
                          message="Selecting a file didn't make it current")


class _Extension(FileTreeExtension):
    def __init__(self, tree):
        super().__init__(tree)
        self.refreshed = 0
        self.menu_paths = []
        self.option_clicks = 0

    def refresh(self):
        self.refreshed += 1

    def item_color(self, path, is_dir):
        return QColor('#ff0000') if path.endswith('.py') else None

    def context_menu_items(self, paths):
        return [{'text': 'ZZ ext item',
                 'target': lambda: self.menu_paths.extend(paths)}]

    def options_menu_schema(self):
        return [{'text': 'ZZ ext option',
                 'target': lambda: setattr(self, 'option_clicks',
                                           self.option_clicks + 1)}]


def _add_extension(tree):
    extension = _Extension(tree)
    tree.extensions.append(extension)
    return extension


@contextmanager
def _tree(main, ui, layout=None, root=None, mtimes=None, **kwargs):
    """A FileTree in a window, rooted at a temp folder filled with
    ``layout``, which is deleted afterwards unless ``root`` is given."""
    own_root = root is None
    root = root or Path(tempfile.mkdtemp(prefix='ap_files_')).resolve()
    _make(root, layout or {})
    for name, mtime in (mtimes or {}).items():
        os.utime(root / name, (mtime, mtime))
    kwargs.setdefault('files_in_tree', False)

    def show(tree):
        window = tree.window()
        window.resize(1000, 640)
        window.move(main.geometry().center() - window.rect().center())
        tree.load()

    try:
        with scratch_window(main, lambda window: FileTree(
                window, root_directory=root, **kwargs)) as tree:
            ui.run_on_main(lambda: show(tree))
            _wait_at(ui, tree, root, 'Opening the tree', path_bar=False)
            yield tree, root
    finally:
        if own_root:
            shutil.rmtree(root, ignore_errors=True)


def _make(root, layout):
    """Create ``layout``: relative paths to text or bytes, None for a
    folder."""
    for rel, content in layout.items():
        path = root / rel
        if content is None:
            path.mkdir(parents=True, exist_ok=True)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content)


@contextmanager
def _clipboard_kept(ui):
    text = ui.run_on_main(lambda: QApplication.clipboard().text())
    try:
        yield
    finally:
        ui.run_on_main(lambda: QApplication.clipboard().setText(text))


@contextmanager
def _opened(ui, tree):
    """Record the paths the tree opens instead of opening them."""
    opened = []
    ui.run_on_main(lambda: setattr(tree, 'open_file', opened.append))
    try:
        yield opened
    finally:
        ui.run_on_main(lambda: vars(tree).pop('open_file', None))


def _go(ui, tree, path):
    """Type ``path`` into the path bar and press Enter."""
    ui.click_widget(tree.path_bar.path_edit)
    ui.hotkey('ctrl', 'a')
    ui.type_text(str(path))
    ui.press('enter')


def _wait_at(ui, tree, path, action, path_bar=True):
    path = Path(path)
    ui.wait_until(
        lambda: tree.current_path == path and (
            not path_bar or tree.path_bar.path_edit.text() == str(path)),
        message=f"{action}: not at {path}")


def _names(ui, tree):
    def names():
        model = tree.file_view.file_model
        return [model.data(model.index(row, 0))
                for row in range(model.rowCount())]
    return ui.run_on_main(names)


def _selected(ui, tree):
    return ui.run_on_main(lambda: sorted(
        p.name for p in tree.file_view.get_selected_items()))


def _row(tree, name):
    """Screen point of ``name`` in the list, or None."""
    view = tree.file_view.get_current_view()
    index = tree.file_view.file_model.indexFromName(name)
    if not index.isValid():
        return None
    view.scrollTo(index)
    point = view.viewport().mapToGlobal(view.visualRect(index).center())
    return point.x(), point.y()


def _row_of(ui, tree, name):
    return ui.wait_until(lambda: _row(tree, name),
                         message=f"{name!r} isn't in the list")


def _click_row(ui, tree, name, double=False):
    ui.click_coords(*_row_of(ui, tree, name), double=double)


def _ctrl_click(ui, point):
    pyautogui.keyDown('ctrl')
    try:
        ui.click_coords(*point)
    finally:
        pyautogui.keyUp('ctrl')


def _tree_point(ui, tree, path):
    """Screen point of ``path`` in the folder tree, once it's loaded."""
    def point():
        dir_tree = tree.nav_panel.dir_tree
        index = tree.nav_panel.dir_model.index(str(path))
        if not index.isValid():
            return None
        dir_tree.scrollTo(index)
        rect = dir_tree.visualRect(index)
        if rect.isEmpty():
            return None
        center = dir_tree.viewport().mapToGlobal(rect.center())
        return center.x(), center.y()
    return ui.wait_until(point, timeout=5,
                         message=f"{path.name!r} isn't in the folder tree")


def _header_point(view, column):
    header = view.header()
    x = header.sectionViewportPosition(column) + header.sectionSize(
        column) // 2
    point = header.viewport().mapToGlobal(QPoint(x, header.height() // 2))
    return point.x(), point.y()


def _empty_point(tree):
    viewport = tree.file_view.get_current_view().viewport()
    point = viewport.mapToGlobal(QPoint(30, viewport.height() - 10))
    return point.x(), point.y()


def _menu(ui, point):
    """Right-click ``point`` and wait for the menu it opens."""
    ui.move_mouse(*point)
    pyautogui.rightClick(*point)
    ui.wait_until(lambda: isinstance(QApplication.activePopupWidget(), QMenu),
                  message="Right-clicking opened no menu")


def _menu_action(ui, tree, name, action):
    _menu(ui, _row_of(ui, tree, name))
    ui.choose_menu_action(action)


def _option(ui, tree, text):
    ui.click_widget(tree.nav_panel.options_menu.inner_widget.btn_options)
    ui.choose_menu_action(text)


def _clipboard_paths(ui):
    return ui.run_on_main(lambda: [
        Path(url.toLocalFile())
        for url in QApplication.clipboard().mimeData().urls()])


def _properties(ui):
    def rows():
        dialog = open_dialog()
        if not isinstance(dialog, FilePropertiesDialog):
            return None
        form = dialog.findChild(QFormLayout)
        return {
            form.itemAt(row, QFormLayout.LabelRole).widget().text():
            form.itemAt(row, QFormLayout.FieldRole).widget().text()
            for row in range(form.rowCount())
        }
    return ui.wait_until(rows, message="Properties didn't open")


def _close_properties(ui):
    button = ui.run_on_main(lambda: next(
        b for b in open_dialog().findChildren(QPushButton)
        if b.text() == 'Close'))
    ui.click_widget(button)
    ui.wait_until(lambda: not isinstance(open_dialog(), FilePropertiesDialog),
                  message="Close didn't close Properties")


def _find_results(find):
    results = {}
    for i in range(find.tree.topLevelItemCount()):
        item = find.tree.topLevelItem(i)
        path, _ = item.data(0, Qt.UserRole)
        results[path.name] = [item.child(j).text(0)
                              for j in range(item.childCount())]
    return results


def _recent_rows(recent):
    tree = recent.tree
    return [tuple(tree.topLevelItem(i).text(c) for c in range(3))
            for i in range(tree.topLevelItemCount())]


def _tab_point(tabs, index):
    bar = tabs.tabBar()
    center = bar.mapToGlobal(bar.tabRect(index).center())
    return center.x(), center.y()


def _close_button(tabs):
    bar = tabs.tabBar()
    index = bar.count() - 1
    return (bar.tabButton(index, QTabBar.RightSide)
            or bar.tabButton(index, QTabBar.LeftSide))
