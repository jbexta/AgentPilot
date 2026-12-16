import shutil
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt

P = 'Plugins/files'


def Scaffolded_Test(self, main, ui):
    """The page browses from the home folder. Navigation only reads
    folders, and goes back home at the end."""
    nav = self.nav_panel
    bar = nav.history_menu.inner_widget
    tmp = Path(tempfile.mkdtemp(prefix='ap_files_page_')).resolve()
    (tmp / 'sub').mkdir()
    try:
        with ui.feature(f'{P}/Files page'):
            state = ui.run_on_main(lambda: (
                self.root_directory, self.file_view_container.isVisible(),
                self.path_bar.isVisible(), nav.bookmarks_list.count()))
            assert state[:3] == (Path.home(), True, True), state
            assert state[3] > 0, "No bookmarks are listed"

        with ui.feature(f'{P}/Navigation/home button'):
            _go(ui, self, tmp)
            _wait_at(ui, self, tmp, 'Typing a folder')
            ui.click_widget(self.path_bar.home_btn)
            _wait_at(ui, self, Path.home().resolve(), 'Home')

        with ui.feature(f'{P}/Navigation/back and forward'):
            _go(ui, self, tmp)
            _wait_at(ui, self, tmp, 'Typing a folder')
            _go(ui, self, tmp / 'sub')
            _wait_at(ui, self, tmp / 'sub', 'Typing a subfolder')
            assert not ui.run_on_main(bar.btn_forward.isEnabled), (
                "Forward is enabled at the end of the history")
            for button, path in ((bar.btn_back, tmp),
                                 (bar.btn_back, Path.home().resolve()),
                                 (bar.btn_forward, tmp),
                                 (bar.btn_forward, tmp / 'sub')):
                ui.click_widget(button)
                _wait_at(ui, self, path, 'Back/Forward')
            for _ in range(50):
                if not ui.run_on_main(bar.btn_back.isEnabled):
                    break
                ui.click_widget(bar.btn_back)
            first = ui.run_on_main(lambda: self.history[0])
            _wait_at(ui, self, first, 'Back to the start')
            assert ui.run_on_main(bar.btn_forward.isEnabled)

        with ui.feature(f'{P}/Navigation/up'):
            _go(ui, self, tmp / 'sub')
            _wait_at(ui, self, tmp / 'sub', 'Typing a subfolder')
            ui.click_widget(bar.btn_up)
            _wait_at(ui, self, tmp, 'Up')
            _go(ui, self, '/')
            _wait_at(ui, self, Path('/'), "Typing '/'")
            assert not ui.run_on_main(bar.btn_up.isEnabled), (
                "Up is enabled at the root")

        with ui.feature(f'{P}/Navigation/bookmarks'):
            bookmarks = ui.run_on_main(lambda: [
                nav.bookmarks_list.item(i).data(Qt.UserRole)
                for i in range(nav.bookmarks_list.count())])
            assert bookmarks[0] == Path.home(), bookmarks
            assert all(Path(b).exists() for b in bookmarks), bookmarks
            for row in {0, len(bookmarks) - 1}:
                ui.click_coords(*ui.run_on_main(lambda: _bookmark(nav, row)))
                _wait_at(ui, self, Path(bookmarks[row]).resolve(),
                         'Clicking a bookmark')
    finally:
        ui.dismiss_modals()
        ui.click_widget(self.path_bar.home_btn)
        shutil.rmtree(tmp, ignore_errors=True)


def _bookmark(nav, row):
    bookmarks = nav.bookmarks_list
    item = bookmarks.item(row)
    bookmarks.scrollToItem(item)
    center = bookmarks.viewport().mapToGlobal(
        bookmarks.visualItemRect(item).center())
    return center.x(), center.y()


def _go(ui, tree, path):
    ui.click_widget(tree.path_bar.path_edit)
    ui.hotkey('ctrl', 'a')
    ui.type_text(str(path))
    ui.press('enter')


def _wait_at(ui, tree, path, action):
    path = Path(path)
    ui.wait_until(lambda: tree.current_path == path
                  and tree.path_bar.path_edit.text() == str(path),
                  message=f"{action}: not at {path}")
