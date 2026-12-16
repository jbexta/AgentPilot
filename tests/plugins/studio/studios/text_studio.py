import os
import shutil
import tempfile
import time
from contextlib import contextmanager

from PySide6.QtWidgets import (QApplication, QMessageBox, QPlainTextEdit,
                               QPushButton)

from gui.tests import _load_mirror
from plugins.studio.studios import text_studio
from plugins.studio.studios.text_studio import SearchDialog, TextStudio

S = _load_mirror('plugins.studio.__init__')
F = 'Plugins/studio/Text studio'


@contextmanager
def _studio(main, ui):
    """A text studio in a test window, with file prompts stood in for and a
    temp dir. ``studio.closes`` and ``studio.edits`` count its
    close_requested and modified signals."""
    tmp = tempfile.mkdtemp(prefix='ap_text_test_')
    dialogs = S.FileDialogs()

    def build(window):
        studio = TextStudio(parent=window)
        studio.tmp, studio.dialogs = tmp, dialogs
        studio.closes, studio.edits = [], []
        studio.close_requested.connect(lambda: studio.closes.append(1))
        studio.modified.connect(lambda: studio.edits.append(1))
        return studio
    try:
        with S.patched(text_studio, 'QFileDialog', dialogs), \
                S.studio_window(main, ui, build) as studio:
            yield studio
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _write(path, text):
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)
    return path


def _read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def _text(ui, studio):
    return ui.run_on_main(studio.editor.toPlainText)


def _open(ui, studio, path):
    studio.dialogs.answers = [path]
    S.menu(ui, studio.menubar, 'File', 'Open')
    ui.wait_until(lambda: studio.filepath == path,
                  message=f"Open didn't open {path}")


def _type_at_end(ui, studio, text):
    ui.click_widget(studio.editor)
    ui.hotkey('ctrl', 'end')
    ui.type_text(text)
    time.sleep(0.2)


def _selection(ui, studio):
    def sel():
        cursor = studio.editor.textCursor()
        return cursor.selectionStart(), cursor.selectedText()
    return ui.run_on_main(sel)


def _checked(ui, studio, menu, text):
    S.open_menubar(ui, studio.menubar, menu)
    S.popup_actions(ui, with_text=text)

    def state():
        popup = QApplication.activePopupWidget()
        return next(a.isChecked() for a in popup.actions()
                    if a.text() == text)
    checked = ui.run_on_main(state)
    ui.dismiss_modals()
    return checked


def test_text_studio(main, ui):
    with _studio(main, ui) as studio:
        with ui.feature(F):
            assert {'txt', 'py', 'json', 'md', 'yaml'} <= \
                set(TextStudio.associated_extensions)
            menus = ui.run_on_main(lambda: [
                a.text() for a in studio.menubar.inner_widget.actions()])
            assert menus == ['File', 'Edit', 'View', 'Search'], menus
            assert ui.run_on_main(lambda: (
                studio.editor.isVisible(),
                studio.editor.line_number_area.isVisible(),
                studio.status_bar.isVisible(),
                studio.position_label.text())) == \
                (True, True, True, 'Ln 1, Col 1')


# ---------- files ----------
def test_files(main, ui):
    with _studio(main, ui) as studio:
        _files(main, ui, studio, studio.tmp, studio.dialogs)


def _files(main, ui, studio, tmp, dialogs):
    script = _write(os.path.join(tmp, 'script.py'), 'print(1)\n')

    with ui.feature(f'{F}/File/open'):
        _open(ui, studio, script)
        assert _text(ui, studio) == 'print(1)\n'
        assert ui.run_on_main(lambda: (studio.editor.filepath,
                                       studio.editor.is_modified)) == \
            (script, False)
        assert studio.edits == [], "Opening a file marked it modified"

    with ui.feature(f'{F}/File/open/unreadable file'):
        binary = os.path.join(tmp, 'blob.txt')
        with open(binary, 'wb') as f:
            f.write(b'\xff\xfe\x00\x81bad')
        dialogs.answers = [binary]
        S.menu(ui, studio.menubar, 'File', 'Open')
        box = ui.wait_for_modal(QMessageBox)
        assert 'Failed to open file' in ui.run_on_main(box.text)
        ui.confirm(QMessageBox.Ok)
        assert ui.run_on_main(lambda: studio.filepath) == script, \
            "An unreadable file replaced the open one"
        assert _text(ui, studio) == 'print(1)\n'

    with ui.feature(f'{F}/File/autosave'):
        assert _checked(ui, studio, 'File', 'Autosave') is True, \
            "Autosave isn't on by default"
        _type_at_end(ui, studio, 'x = 2')
        ui.wait_until(lambda: _read(script) == 'print(1)\nx = 2',
                      message="Autosave didn't save the edit")
        S.menu(ui, studio.menubar, 'File', 'Autosave')
        assert ui.run_on_main(lambda: studio.autosave_enabled) is False
        assert _checked(ui, studio, 'File', 'Autosave') is False
        _type_at_end(ui, studio, '3')
        time.sleep(0.3)
        assert _read(script) == 'print(1)\nx = 2', \
            "An edit was saved with autosave off"

    with ui.feature(f'{F}/File/save as'):
        copy = os.path.join(tmp, 'copy.py')
        dialogs.answers = [copy]
        S.menu(ui, studio.menubar, 'File', 'Save As')
        ui.wait_until(lambda: os.path.isfile(copy),
                      message="Save As didn't write the file")
        assert _read(copy) == 'print(1)\nx = 23'
        assert ui.run_on_main(lambda: studio.filepath) == copy, \
            "The new file isn't the open one"
        asked = dialogs.asked
        S.menu(ui, studio.menubar, 'File', 'Save As')
        ui.wait_until(lambda: dialogs.asked == asked + 1)
        assert ui.run_on_main(lambda: studio.filepath) == copy, \
            "Cancelling Save As changed the file"

    with ui.feature(f'{F}/File/close()'):
        S.menu(ui, studio.menubar, 'File', 'Close')
        ui.wait_until(lambda: studio.closes == [1],
                      message="Close didn't ask for the tab to close")
        tool = TextStudio.close_file._ap_llm_tool
        assert (tool['name'], tool['description']) == \
            ('close', 'Close this file'), f"The agent tool is {tool}"
        ui.run_on_main(studio.close_file)
        assert studio.closes == [1, 1], "The close tool didn't ask either"


def test_save(main, ui):
    with _studio(main, ui) as studio:
        with ui.feature(f'{F}/File/save'):
            path = os.path.join(studio.tmp, 'new.txt')
            _type_at_end(ui, studio, 'hello')
            studio.dialogs.answers = [path]
            S.menu(ui, studio.menubar, 'File', 'Save')
            ui.wait_until(lambda: os.path.isfile(path),
                          message="Save without a file didn't ask for one")
            assert _read(path) == 'hello'
            assert ui.run_on_main(lambda: studio.filepath) == path
            S.menu(ui, studio.menubar, 'File', 'Autosave')
            _type_at_end(ui, studio, ' world')
            assert _read(path) == 'hello', "Autosave is still on"
            S.menu(ui, studio.menubar, 'File', 'Save')
            ui.wait_until(lambda: _read(path) == 'hello world',
                          message="Save didn't write the open file")
            assert ui.run_on_main(lambda: studio.editor.is_modified) is False
            os.utime(path, (1_000_000, 1_000_000))
            S.menu(ui, studio.menubar, 'File', 'Save')
            time.sleep(0.3)
            assert os.path.getmtime(path) == 1_000_000, \
                "Save rewrote a file that already matched"


def test_modified(main, ui):
    with _studio(main, ui) as studio:
        with ui.feature(f'{F}/modified'):
            path = _write(os.path.join(studio.tmp, 'notes.txt'), 'hi')
            ui.run_on_main(lambda: setattr(studio, 'autosave_enabled', False))
            _open(ui, studio, path)
            assert studio.edits == []
            _type_at_end(ui, studio, '!')
            ui.wait_until(lambda: studio.edits == [1],
                          message="The first edit didn't mark it modified")
            assert ui.run_on_main(lambda: studio.editor.is_modified)
            _type_at_end(ui, studio, '?')
            time.sleep(0.2)
            assert studio.edits == [1], "A second edit signalled again"


def test_syntax_highlighting(main, ui):
    with _studio(main, ui) as studio:
        with ui.feature(f'{F}/syntax highlighting'):
            text = _write(os.path.join(studio.tmp, 'plain.txt'), 'def x')
            _open(ui, studio, text)
            assert ui.run_on_main(lambda: studio.editor.highlighter) is None, \
                "A .txt file was highlighted"
            code = _write(os.path.join(studio.tmp, 'code.py'),
                          'def f():\n    return 1\n')
            _open(ui, studio, code)
            cls = ui.run_on_main(lambda: studio.highlighter_map.get('py'))
            assert cls is not None, "No highlighter is mapped to .py"
            assert isinstance(ui.run_on_main(
                lambda: studio.editor.highlighter), cls)

            def formatted():
                block = studio.editor.document().firstBlock()
                return bool(block.layout().formats())
            ui.wait_until(formatted, message="The Python wasn't highlighted")


def test_status_bar(main, ui):
    with _studio(main, ui) as studio:
        with ui.feature(f'{F}/status bar'):
            ui.run_on_main(lambda: studio.editor.setPlainText('abc\ndef\n'))
            ui.click_widget(studio.editor)
            ui.hotkey('ctrl', 'home')
            ui.press('down')
            ui.press('right')
            ui.press('right')
            ui.wait_until(lambda: studio.position_label.text()
                          == 'Ln 2, Col 3',
                          message="The cursor position isn't shown")
            assert ui.run_on_main(studio.selection_label.text) == ''
            ui.hotkey('ctrl', 'home')
            ui.hotkey('shift', 'down')
            ui.wait_until(lambda: studio.selection_label.text()
                          == 'Sel: 4 chars, 2 lines',
                          message="The selection isn't shown")
            ui.press('right')
            ui.wait_until(lambda: studio.selection_label.text() == '',
                          message="The selection info stayed")


def test_edit_and_view(main, ui):
    with _studio(main, ui) as studio:
        editor = studio.editor
        ui.run_on_main(lambda: editor.setPlainText('one two'))

        with ui.feature(f'{F}/Edit menu'):
            S.open_menubar(ui, studio.menubar, 'Edit')
            actions = S.popup_actions(ui)
            names = {a.split('\t')[0].replace('&', '') for a in actions}
            assert {'Undo', 'Redo', 'Cut', 'Copy', 'Paste',
                    'Select All'} <= names, f"The Edit menu has {actions}"
            S.choose(ui, next(a for a in actions
                              if a.replace('&', '').startswith('Select All')))
            ui.wait_until(lambda: editor.textCursor().selectedText()
                          == 'one two', message="Select All didn't select")

        def size():
            return ui.run_on_main(lambda: editor.font().pointSize())

        with ui.feature(f'{F}/View/zoom'):
            assert size() == 10
            S.menu(ui, studio.menubar, 'View', 'Zoom In')
            assert size() > 10, "Zoom In didn't enlarge the font"
            S.menu(ui, studio.menubar, 'View', 'Zoom Out')
            S.menu(ui, studio.menubar, 'View', 'Zoom Out')
            assert size() < 10, "Zoom Out didn't shrink the font"
            S.menu(ui, studio.menubar, 'View', 'Reset Zoom')
            assert size() == 10, "Reset Zoom didn't go back to 10pt"

        def wrap():
            return ui.run_on_main(editor.lineWrapMode)

        with ui.feature(f'{F}/View/word wrap'):
            assert wrap() == QPlainTextEdit.WidgetWidth
            assert _checked(ui, studio, 'View', 'Word Wrap') is True
            S.menu(ui, studio.menubar, 'View', 'Word Wrap')
            assert wrap() == QPlainTextEdit.NoWrap
            S.menu(ui, studio.menubar, 'View', 'Word Wrap')
            assert wrap() == QPlainTextEdit.WidgetWidth

        def numbers():
            return ui.run_on_main(lambda: (
                editor.line_number_area.isVisible(),
                editor.viewportMargins().left()))

        with ui.feature(f'{F}/View/line numbers'):
            shown, margin = numbers()
            assert shown and margin > 0, "Line numbers aren't shown"
            S.menu(ui, studio.menubar, 'View', 'Toggle Line Numbers')
            assert numbers() == (False, 0), "Line numbers weren't hidden"
            S.menu(ui, studio.menubar, 'View', 'Toggle Line Numbers')
            assert numbers() == (True, margin)


# ---------- search ----------
def _dialog(ui, studio):
    return ui.wait_until(lambda: studio.search_dialog
                         if studio.search_dialog
                         and studio.search_dialog.isVisible() else None,
                         message="The search dialog didn't open")


def _click(ui, dialog, text):
    ui.click_widget(ui.run_on_main(lambda: next(
        b for b in dialog.findChildren(QPushButton) if b.text() == text)))
    time.sleep(0.2)


def _search_for(ui, dialog, text):
    S.replace_text(ui, dialog.search_input, text)


def _set_text(ui, studio, text):
    def set_text():
        studio.editor.setPlainText(text)
        cursor = studio.editor.textCursor()
        cursor.setPosition(0)
        studio.editor.setTextCursor(cursor)
    ui.run_on_main(set_text)


def test_find(main, ui):
    with _studio(main, ui) as studio:
        _find(ui, studio)


def _find(ui, studio):
    with ui.feature(f'{F}/Find'):
        _set_text(ui, studio, 'cat dog cat bird cat')
        ui.click_widget(studio.editor)
        ui.hotkey('ctrl', 'home')
        for _ in range(3):
            ui.hotkey('shift', 'right')
        S.menu(ui, studio.menubar, 'Search', 'Find')
        dialog = _dialog(ui, studio)
        assert isinstance(dialog, SearchDialog)
        assert ui.run_on_main(lambda: (
            dialog.windowTitle(), dialog.search_input.text(),
            dialog.replace_group.isVisible())) == ('Find', 'cat', False)
        _click(ui, dialog, 'Find Next')
        assert _selection(ui, studio) == (8, 'cat')
        _click(ui, dialog, 'Find Next')
        assert _selection(ui, studio) == (17, 'cat')
        _click(ui, dialog, 'Find Next')
        assert _selection(ui, studio) == (0, 'cat'), "Find didn't wrap"
        _click(ui, dialog, 'Find Previous')
        assert _selection(ui, studio) == (17, 'cat'), \
            "Find Previous didn't wrap to the end"
        _click(ui, dialog, 'Find Previous')
        assert _selection(ui, studio) == (8, 'cat')

    with ui.feature(f'{F}/Find/options'):
        _set_text(ui, studio, 'Cat category cat c.t')
        _search_for(ui, dialog, 'cat')
        ui.click_widget(dialog.case_sensitive)
        _click(ui, dialog, 'Find Next')
        assert _selection(ui, studio) == (4, 'cat'), "Case was ignored"
        ui.click_widget(dialog.whole_words)
        _click(ui, dialog, 'Find Next')
        assert _selection(ui, studio) == (13, 'cat'), \
            "Whole words matched inside a word"
        ui.click_widget(dialog.case_sensitive)
        ui.click_widget(dialog.whole_words)
        _set_text(ui, studio, 'Cat category cat c.t')
        _search_for(ui, dialog, r'c\.t')
        _click(ui, dialog, 'Find Next')
        assert _selection(ui, studio) == (0, ''), \
            "A plain search matched a regular expression"
        ui.click_widget(dialog.regex)
        _set_text(ui, studio, 'Cat category cat c.t')
        _search_for(ui, dialog, 'c[a-z]t')
        _click(ui, dialog, 'Find Next')
        assert _selection(ui, studio) == (0, 'Cat'), \
            "The regular expression wasn't case insensitive"
        ui.click_widget(dialog.regex)

    with ui.feature(f'{F}/Find/empty search'):
        _set_text(ui, studio, 'cat dog')
        _search_for(ui, dialog, '')
        _click(ui, dialog, 'Find Next')
        _click(ui, dialog, 'Find Previous')
        assert _selection(ui, studio) == (0, ''), \
            "Finding nothing moved the cursor"

    with ui.feature(f'{F}/Replace'):
        _set_text(ui, studio, 'cat dog cat')
        S.menu(ui, studio.menubar, 'Search', 'Replace')
        dialog = _dialog(ui, studio)
        assert ui.run_on_main(lambda: (
            dialog.windowTitle(), dialog.replace_group.isVisible())) == \
            ('Replace', True)
        _search_for(ui, dialog, 'cat')
        S.replace_text(ui, dialog.replace_input, 'cow')
        _click(ui, dialog, 'Replace')
        assert _text(ui, studio) == 'cat dog cat', \
            "Replace changed text with nothing selected"
        _click(ui, dialog, 'Find Next')
        _click(ui, dialog, 'Replace')
        assert _text(ui, studio) == 'cow dog cat'
        assert _selection(ui, studio) == (8, 'cat'), \
            "Replace didn't find the next match"
        S.menu(ui, studio.menubar, 'Search', 'Find')
        ui.wait_until(lambda: not dialog.replace_group.isVisible()
                      and dialog.windowTitle() == 'Find',
                      message="Find didn't hide the replace field")
        replace_buttons = ui.run_on_main(lambda: [
            b.isVisible() for b in dialog.replace_buttons])
        assert replace_buttons == [False, False]

    with ui.feature(f'{F}/Replace/replace all'):
        _set_text(ui, studio, 'a-b a-b a-b x')
        S.menu(ui, studio.menubar, 'Search', 'Replace')
        _search_for(ui, dialog, 'a-b')
        S.replace_text(ui, dialog.replace_input, 'z')
        _click(ui, dialog, 'Replace All')
        box = ui.wait_for_modal(QMessageBox)
        assert ui.run_on_main(box.text) == 'Replaced 3 occurrences.'
        ui.confirm(QMessageBox.Ok)
        assert _text(ui, studio) == 'z z z x'
        _search_for(ui, dialog, '')
        _click(ui, dialog, 'Replace All')
        time.sleep(0.3)
        assert ui.run_on_main(lambda: isinstance(
            QApplication.activeModalWidget(), QMessageBox)) is False, \
            "Replace All with nothing to find showed a count"
        _click(ui, dialog, 'Close')
        ui.wait_until(lambda: not dialog.isVisible())
