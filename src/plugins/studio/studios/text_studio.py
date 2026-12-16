import os
import re

from PySide6.QtWidgets import (
    QWidget, QLabel, QGroupBox, QStatusBar,
    QPushButton, QTextEdit, QPlainTextEdit,
    QFileDialog, QMessageBox, QDialog, QLineEdit,
    QCheckBox
)
from PySide6.QtCore import (
    Qt, QRegularExpression, QRect, QSize, QPoint, QPointF, Signal
)
from PySide6.QtGui import (
    QTextCursor, QColor, QFont, QTextDocument, QPainter,
    QTextFormat, QKeySequence
)

from gui.gui_utils.custom_menu import CustomMenu
from gui.gui_utils.layouts import CVBoxLayout, CHBoxLayout
from utils import module_mirror
from utils.helpers import apply_alpha_to_hex, block_signals, llm_tool, set_module_type
from gui import system
from gui.gui_utils.style import SECONDARY_COLOR

FILE_FILTER = "All Files (*);;Python Files (*.py);;Text Files (*.txt);;JavaScript Files (*.js)"


@set_module_type('Studios')
class TextStudio(QWidget):
    """Single-file text editor studio with syntax highlighting and search/replace."""
    associated_extensions = ['txt', 'py', 'js', 'html', 'css', 'json', 'xml', 'md', 'rs', 'sql', 'yaml', 'yml', 'ini', 'toml', 'cfg', 'conf', 'log', 'csv', 'tsv']
    modified = Signal()
    close_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.filepath = None
        self.search_dialog = None
        self.autosave_enabled = True

        # Build highlighter mapping from available modules
        self.highlighter_map = {}  # {extension: highlighter_class}
        self._load_highlighters()

        self.editor = CodeEditor()
        self.editor.cursorPositionChanged.connect(self.update_cursor_position)
        self.editor.selectionChanged.connect(self.update_selection_info)
        self.editor.textChanged.connect(self.mark_modified)
        self.editor.modificationChanged.connect(
            lambda changed: changed and self.modified.emit())

        self.menubar = self.MenuBar(self)

        self.status_bar = QStatusBar()
        self.position_label = QLabel("Ln 1, Col 1")
        self.selection_label = QLabel("")
        self.status_bar.addWidget(self.position_label)
        self.status_bar.addWidget(self.selection_label)
        self.status_bar.addPermanentWidget(QLabel("UTF-8"))
        self.status_bar.addPermanentWidget(QLabel("LF"))

        self.layout = CVBoxLayout(self)
        self.layout.addWidget(self.menubar)
        self.layout.addWidget(self.editor)
        self.layout.addWidget(self.status_bar)

    def _load_highlighters(self):
        """Load all available highlighters and build extension mapping."""
        highlighters = system.manager.modules.get_modules_in_folder(
            'Highlighters',
            fetch_keys=('name', 'class',)
        )
        for _, highlighter_class in highlighters:
            for ext in getattr(highlighter_class, 'associated_extensions', ()):
                self.highlighter_map[ext.lower().lstrip('.')] = highlighter_class

    class MenuBar(CustomMenu):
        def __init__(self, parent):
            super().__init__(parent)
            self.schema = [
                {
                    'text': 'File',
                    'submenu': [
                        {'text': 'Open', 'shortcut': QKeySequence.Open, 'target': parent.open_file},
                        {'text': 'Save', 'shortcut': QKeySequence.Save, 'target': parent.save_file},
                        {'text': 'Save As', 'shortcut': QKeySequence.SaveAs, 'target': parent.save_file_as},
                        {'text': 'Close', 'shortcut': QKeySequence.Close, 'target': parent.close_file},
                        {'type': 'separator'},
                        {
                            'text': 'Autosave',
                            'checkable': True,
                            'checked_state': lambda: parent.autosave_enabled,
                            'target': parent.toggle_autosave,
                        },
                    ],
                },
                {
                    'text': 'Edit',
                    'submenu': [
                        {
                            'type': 'create_standard',
                            'widget': lambda: parent.editor,
                        }
                    ],
                },
                {
                    'text': 'View',
                    'submenu': [
                        {'text': 'Zoom In', 'shortcut': QKeySequence.ZoomIn, 'target': parent.zoom_in},
                        {'text': 'Zoom Out', 'shortcut': QKeySequence.ZoomOut, 'target': parent.zoom_out},
                        {'text': 'Reset Zoom', 'shortcut': 'Ctrl+0', 'target': parent.reset_zoom},
                        {'type': 'separator'},
                        {
                            'text': 'Word Wrap',
                            'checkable': True,
                            'checked_state': lambda: parent.editor.lineWrapMode() == QPlainTextEdit.WidgetWidth,
                            'target': parent.toggle_word_wrap,
                        },
                        {
                            'text': 'Toggle Line Numbers',
                            'checkable': True,
                            'checked_state': lambda: parent.editor.line_number_area.isVisible(),
                            'target': parent.toggle_line_numbers,
                        },
                        {
                            'text': 'Sticky Scroll',
                            'checkable': True,
                            'checked_state': lambda: parent.editor.sticky_scroll,
                            'target': parent.toggle_sticky_scroll,
                        },
                    ],
                },
                {
                    'text': 'Search',
                    'submenu': [
                        {'text': 'Find', 'shortcut': QKeySequence.Find, 'target': parent.show_find_dialog},
                        {'text': 'Replace', 'shortcut': QKeySequence.Replace, 'target': parent.show_replace_dialog},
                    ],
                },
            ]
            self.create_menubar(parent)

    def open_file(self, filepath=None):
        """Open a file in the editor."""
        if not filepath:
            filepath, _ = QFileDialog.getOpenFileName(self, "Open File", "", FILE_FILTER)
        if not filepath:
            return

        try:
            with open(filepath, 'r', encoding='utf-8') as file:
                content = file.read()

            with block_signals(self.editor):
                self.editor.setPlainText(content)
                self._set_filepath(filepath)

        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to open file: {str(e)}")

    @llm_tool(name='close', description='Close this file')
    def close_file(self):
        self.close_requested.emit()

    def save_file(self):
        """Save the current file, skipping the write if it is unchanged on disk."""
        if not self.filepath:
            self.save_file_as()
            return

        content = self.editor.toPlainText()
        try:
            with open(self.filepath, 'r', encoding='utf-8') as f:
                unchanged = f.read() == content
        except (OSError, UnicodeDecodeError):
            unchanged = False

        if unchanged or self._write(self.filepath, content):
            self.editor.is_modified = False

    def save_file_as(self):
        """Save the current file with a new name."""
        filepath, _ = QFileDialog.getSaveFileName(self, "Save File As", "", FILE_FILTER)
        if filepath and self._write(filepath, self.editor.toPlainText()):
            self._set_filepath(filepath)

    def _write(self, filepath, content):
        """Write content to filepath, returning whether it succeeded."""
        try:
            with open(filepath, 'w', encoding='utf-8') as file:
                file.write(content)
            module_mirror.trust(filepath)
            return True
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to save file: {str(e)}")
            return False

    def _set_filepath(self, filepath):
        self.filepath = filepath
        self.editor.filepath = filepath
        self.apply_syntax_highlighting(self.editor, filepath)
        self.editor.sticky_scope_area.refresh()
        self.editor.is_modified = False

    def toggle_autosave(self, checked):
        """Toggle autosave mode."""
        self.autosave_enabled = checked

    def mark_modified(self):
        """Mark the file as modified, saving it if autosave is on."""
        self.editor.is_modified = True
        if self.autosave_enabled and self.filepath:
            self.save_file()

    def apply_syntax_highlighting(self, editor, filepath):
        """Apply syntax highlighting based on file type."""
        ext = os.path.splitext(filepath)[1].lower().lstrip('.')

        highlighter_class = self.highlighter_map.get(
            ext or os.path.basename(filepath).lower())

        if highlighter_class:
            highlighter = highlighter_class(editor.document())
            editor.highlighter = highlighter

            # # Update language combo to match
            # class_name = highlighter_class.__name__
            # if class_name.endswith('Highlighter'):
            #     display_name = class_name[:-11]  # Remove "Highlighter"
            # else:
            #     display_name = class_name

        #     index = self.language_combo.findText(display_name)
        #     if index >= 0:
        #         self.language_combo.setCurrentIndex(index)
        # else:
        #     # No highlighter for this extension
        #     editor.highlighter = None
        #     self.language_combo.setCurrentIndex(0)  # Set to "Plain Text"

    def update_cursor_position(self):
        """Update cursor position in status bar."""
        cursor = self.editor.textCursor()
        self.position_label.setText(f"Ln {cursor.blockNumber() + 1}, Col {cursor.columnNumber() + 1}")

    def update_selection_info(self):
        """Update selection info in status bar."""
        cursor = self.editor.textCursor()
        if cursor.hasSelection():
            sel_text = cursor.selectedText()
            # Qt separates selected lines with the paragraph separator, not '\n'
            sel_lines = sel_text.count(' ') + 1
            self.selection_label.setText(f"Sel: {len(sel_text)} chars, {sel_lines} lines")
        else:
            self.selection_label.setText("")

    def show_find_dialog(self):
        self._show_search_dialog(replace_mode=False)

    def show_replace_dialog(self):
        self._show_search_dialog(replace_mode=True)

    def _show_search_dialog(self, replace_mode):
        if not self.search_dialog:
            self.search_dialog = SearchDialog(self)
        self.search_dialog.set_mode(replace_mode)

        cursor = self.editor.textCursor()
        if cursor.hasSelection():
            self.search_dialog.search_input.setText(cursor.selectedText())

        self.search_dialog.show()
        self.search_dialog.raise_()
        self.search_dialog.activateWindow()

    def zoom_in(self):
        self.editor.zoomIn(2)

    def zoom_out(self):
        self.editor.zoomOut(2)

    def reset_zoom(self):
        font = self.editor.font()
        font.setPointSize(10)
        self.editor.setFont(font)

    def toggle_line_numbers(self, checked):
        self.editor.line_number_area.setVisible(checked)
        self.editor.update_line_number_area_width()

    def toggle_sticky_scroll(self, checked):
        self.editor.sticky_scroll = checked
        self.editor.sticky_scope_area.refresh()

    def toggle_word_wrap(self, checked):
        self.editor.setLineWrapMode(QPlainTextEdit.WidgetWidth if checked else QPlainTextEdit.NoWrap)


class CodeEditor(QPlainTextEdit):
    """Enhanced text editor with line numbers and code features."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.line_number_area = LineNumberArea(self)
        self.sticky_scope_area = StickyScopeArea(self)
        self.sticky_scroll = True
        self.filepath = None
        self.is_modified = False
        self.highlighter = None
        # self._line_number_area_visible = True  # Track line number visibility

        font = QFont("Consolas", 10)
        font.setStyleHint(QFont.Monospace)
        self.setFont(font)

        self.blockCountChanged.connect(self.update_line_number_area_width)
        self.updateRequest.connect(self.update_line_number_area)
        self.updateRequest.connect(self.sticky_scope_area.refresh)
        self.cursorPositionChanged.connect(self.highlight_current_line)

        self.update_line_number_area_width()
        self.highlight_current_line()

        self.setTabStopDistance(4 * self.fontMetrics().horizontalAdvance(' '))

    def line_number_area_width(self):
        """Width needed for the line number area, or 0 when hidden."""
        if self.line_number_area.isHidden():
            return 0
        digits = len(str(max(1, self.blockCount())))
        return 3 + self.fontMetrics().horizontalAdvance('9') * digits

    def update_line_number_area_width(self, _=None):
        self.setViewportMargins(self.line_number_area_width(), 0, 0, 0)

    def update_line_number_area(self, rect, dy):
        """Update the line number area when scrolling."""
        if dy:
            self.line_number_area.scroll(0, dy)
        else:
            self.line_number_area.update(0, rect.y(), self.line_number_area.width(), rect.height())

        if rect.contains(self.viewport().rect()):
            self.update_line_number_area_width()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        cr = self.contentsRect()
        self.line_number_area.setGeometry(QRect(cr.left(), cr.top(), self.line_number_area_width(), cr.height()))
        self.sticky_scope_area.refresh()

    def line_number_area_paint_event(self, event):
        """Paint the line numbers."""
        painter = QPainter()
        if not painter.begin(self.line_number_area):
            return

        try:
            painter.fillRect(event.rect(), QColor(SECONDARY_COLOR))
            painter.setPen(QColor(120, 120, 120))

            block = self.firstVisibleBlock()
            top = self.blockBoundingGeometry(block).translated(self.contentOffset()).top()
            bottom = top + self.blockBoundingRect(block).height()

            while block.isValid() and top <= event.rect().bottom():
                if block.isVisible() and bottom >= event.rect().top():
                    painter.drawText(0, top, self.line_number_area.width() - 3,
                                     self.fontMetrics().height(),
                                     Qt.AlignRight, str(block.blockNumber() + 1))

                block = block.next()
                top = bottom
                bottom = top + self.blockBoundingRect(block).height()
        finally:
            painter.end()

    def highlight_current_line(self):
        """Highlight the current line."""
        extra_selections = []

        if not self.isReadOnly():
            selection = QTextEdit.ExtraSelection()
            text_color = system.manager.config.get('display.text_color', '#c4c4c4')
            selection.format.setBackground(QColor(apply_alpha_to_hex(text_color, 0.1)))
            selection.format.setProperty(QTextFormat.FullWidthSelection, True)
            selection.cursor = self.textCursor()
            selection.cursor.clearSelection()
            extra_selections.append(selection)

        self.setExtraSelections(extra_selections)

    def contextMenuEvent(self, event):
        if self.isReadOnly():
            super().contextMenuEvent(event)
            return

        from plugins.workflows.widgets.text_generate_popup import TextGeneratePopup
        CustomMenu(schema=[
            {
                'type': 'create_standard',
                'widget': self,
            },
            {
                'text': 'Modify text' if self.textCursor().hasSelection() else 'Generate text',
                'target': lambda: TextGeneratePopup(
                    self, f'The file `{self.filepath}`' if self.filepath else 'An unsaved file',
                ).show(),
            },
        ]).show_popup_menu(parent=self)


class LineNumberArea(QWidget):
    """Widget for displaying line numbers."""

    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self):
        return QSize(self.editor.line_number_area_width(), 0)

    def paintEvent(self, event):
        self.editor.line_number_area_paint_event(event)


class StickyScopeArea(QWidget):
    """Lines of the scopes enclosing the top line, frozen over the top of the
    editor. Scopes are matched by the highlighter's `sticky_scope` pattern."""
    max_lines = 5

    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.scopes = []
        self.setCursor(Qt.PointingHandCursor)
        self.hide()

    def find_scopes(self, pattern, block):
        """Nesting is by indentation, or by the length of the pattern's first
        group if it has one, like a markdown heading level."""
        def depth(block):
            text = block.text()
            if block.previous().userState() > 0:  # in a multiline string, comment or code fence
                return None
            if pattern.groups:
                match = pattern.match(text)
                return len(match.group(1)) if match else None
            text = text.expandtabs(4)
            return len(text) - len(text.lstrip()) if text.strip() else None

        while not pattern.groups and block.next().isValid() and depth(block) is None:
            block = block.next()
        limit = depth(block)
        if limit is None:
            limit = float('inf')
        floor = 1 if pattern.groups else 0
        scopes = []
        block = block.previous()
        while block.isValid() and limit > floor:
            text = block.text()
            level = depth(block)
            if level is not None and level < limit and text.lstrip()[:1] not in ')]}':
                limit = level
                if pattern.groups or pattern.search(text):
                    scopes.insert(0, block)
            block = block.previous()
        return scopes[:self.max_lines]

    def refresh(self, rect=None, dy=0):
        if rect is not None and not dy and not rect.contains(self.editor.viewport().rect()):
            return  # a cursor blink or an edit, not a scroll
        pattern = getattr(self.editor.highlighter, 'sticky_scope', None)
        line_height = self.editor.fontMetrics().height()
        self.scopes = []
        if self.editor.sticky_scroll and pattern:
            pattern = re.compile(pattern)
            for _ in range(2):  # again for the line under the scopes found
                block = self.editor.cursorForPosition(QPoint(0, len(self.scopes) * line_height)).block()
                self.scopes = self.find_scopes(pattern, block)
        if not self.scopes:
            self.hide()
            return
        cr = self.editor.contentsRect()
        width = self.editor.line_number_area_width() + self.editor.viewport().width()
        self.setGeometry(cr.left(), cr.top(), width, len(self.scopes) * line_height)
        self.show()
        self.raise_()
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(event.rect(), QColor(SECONDARY_COLOR))
        line_height = self.editor.fontMetrics().height()
        gutter = self.editor.line_number_area_width()
        x = gutter + self.editor.contentOffset().x()
        for row, block in enumerate(self.scopes):
            y = row * line_height
            if gutter:
                painter.setPen(QColor(120, 120, 120))
                painter.drawText(0, y, gutter - 3, line_height, Qt.AlignRight, str(block.blockNumber() + 1))
            painter.save()
            painter.setClipRect(gutter, y, self.width() - gutter, line_height)
            painter.setPen(self.editor.palette().text().color())
            block.layout().draw(painter, QPointF(x, y))
            painter.restore()
        text_color = system.manager.config.get('display.text_color', '#c4c4c4')
        painter.setPen(QColor(apply_alpha_to_hex(text_color, 0.2)))
        painter.drawLine(0, self.height() - 1, self.width(), self.height() - 1)

    def mousePressEvent(self, event):
        row = int(event.position().y()) // self.editor.fontMetrics().height()
        if row >= len(self.scopes):
            return
        block = self.scopes[row]
        self.editor.setTextCursor(QTextCursor(block))
        self.editor.verticalScrollBar().setValue(block.firstLineNumber() - row)
        self.editor.setFocus()


class SearchDialog(QDialog):
    """Search and replace dialog, switched between modes with `set_mode`."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.Window
            | Qt.WindowTitleHint
            | Qt.WindowSystemMenuHint
            | Qt.WindowCloseButtonHint
            | Qt.WindowStaysOnTopHint
        )
        self.editor = parent.editor

        layout = CVBoxLayout(self)

        search_group = QGroupBox("Find what:")
        self.search_input = QLineEdit()
        CHBoxLayout(search_group).addWidget(self.search_input)
        layout.addWidget(search_group)

        self.replace_group = QGroupBox("Replace with:")
        self.replace_input = QLineEdit()
        CHBoxLayout(self.replace_group).addWidget(self.replace_input)
        layout.addWidget(self.replace_group)

        options_group = QGroupBox("Options")
        options_layout = CVBoxLayout(options_group)
        self.case_sensitive = QCheckBox("Case sensitive")
        self.whole_words = QCheckBox("Whole words only")
        self.regex = QCheckBox("Regular expression")
        options_layout.addWidget(self.case_sensitive)
        options_layout.addWidget(self.whole_words)
        options_layout.addWidget(self.regex)
        layout.addWidget(options_group)

        button_layout = CHBoxLayout()
        self.replace_buttons = []
        for text, target, is_replace in (
            ("Find Next", self.find_next, False),
            ("Find Previous", self.find_previous, False),
            ("Replace", self.replace, True),
            ("Replace All", self.replace_all, True),
            ("Close", self.close, False),
        ):
            btn = QPushButton(text)
            btn.clicked.connect(target)
            button_layout.addWidget(btn)
            if is_replace:
                self.replace_buttons.append(btn)
        layout.addLayout(button_layout)

    def set_mode(self, replace_mode):
        """Set dialog mode (find or replace)."""
        self.setWindowTitle("Replace" if replace_mode else "Find")
        self.replace_group.setVisible(replace_mode)
        for btn in self.replace_buttons:
            btn.setVisible(replace_mode)
        self.setFixedSize(450, 250 if replace_mode else 200)

    def _find(self, backward=False):
        """Find the next match from the cursor, returning whether one was found."""
        flags = QTextDocument.FindFlags()
        if self.case_sensitive.isChecked():
            flags |= QTextDocument.FindCaseSensitively
        if self.whole_words.isChecked():
            flags |= QTextDocument.FindWholeWords
        if backward:
            flags |= QTextDocument.FindBackward

        pattern = self.search_input.text()
        if self.regex.isChecked():
            pattern = QRegularExpression(pattern)
            if not self.case_sensitive.isChecked():
                pattern.setPatternOptions(QRegularExpression.CaseInsensitiveOption)
        return self.editor.find(pattern, flags)

    def _find_wrapping(self, backward=False):
        """Find the next match, wrapping around the document."""
        if not self.search_input.text() or self._find(backward):
            return
        cursor = self.editor.textCursor()
        cursor.movePosition(QTextCursor.End if backward else QTextCursor.Start)
        self.editor.setTextCursor(cursor)
        self._find(backward)

    def find_next(self):
        self._find_wrapping()

    def find_previous(self):
        self._find_wrapping(backward=True)

    def replace(self):
        """Replace current selection."""
        cursor = self.editor.textCursor()
        if cursor.hasSelection():
            cursor.insertText(self.replace_input.text())
            self.find_next()

    def replace_all(self):
        """Replace all occurrences."""
        if not self.search_input.text():
            return

        cursor = self.editor.textCursor()
        cursor.movePosition(QTextCursor.Start)
        self.editor.setTextCursor(cursor)

        count = 0
        while self._find():
            self.editor.textCursor().insertText(self.replace_input.text())
            count += 1

        QMessageBox.information(self, "Replace All", f"Replaced {count} occurrences.")
