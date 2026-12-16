from PySide6.QtCore import Qt
from PySide6.QtGui import QCursor, QTextCursor
from PySide6.QtWidgets import QLayout, QWidget

from gui import system
from gui.gui_utils.layouts import CVBoxLayout
from utils import sql
from plugins.workflows.widgets.chat_widget import ChattableWorkflowWidget


class TextGeneratePopup(QWidget):
    """A chat running the `enhance_text` block on a text edit. Each output
    replaces the selection, or is inserted at the caret, of when it opened.
    `context` tells the agent what the text is, e.g. a text field or a file."""

    def __init__(self, editor, context):
        super().__init__(editor, Qt.Popup)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.editor = editor
        self.cursor = editor.textCursor()
        self.selected = self.cursor.selection().toPlainText()
        text = editor.toPlainText()
        start, end = self.cursor.selectionStart(), self.cursor.selectionEnd()

        self.move(QCursor.pos())
        self.chat = self.GenerateChat(self)
        self.chat.setFixedWidth(400)
        self.layout = CVBoxLayout(self)
        self.layout.setSizeConstraint(QLayout.SetFixedSize)
        self.layout.addWidget(self.chat)

        block_uuid = sql.get_scalar("SELECT uuid FROM blocks WHERE name = 'enhance_text'")
        self.chat.new_context(entity_id=block_uuid, entity_table='blocks')
        self.chat.workflow.params = {
            'context': context,
            'content': text,
            'before': text[:start],
            'selected': self.selected,
            'after': text[end:],
        }
        self.chat.input_widget.message_text.setFocus()

    def apply(self, output):
        """Put `output` in place of the tracked range, then select it."""
        if self.cursor.selection().toPlainText() == output:
            return
        start = self.cursor.selectionStart()
        self.cursor.insertText(output)
        self.cursor.setPosition(start, QTextCursor.KeepAnchor)
        self.editor.setTextCursor(self.cursor)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.apply(self.selected)
        super().keyPressEvent(event)

    def closeEvent(self, event):
        system.manager.runs.stop(self.chat.workflow.context_id)
        super().closeEvent(event)

    class GenerateChat(ChattableWorkflowWidget):
        def __init__(self, parent):
            super().__init__(parent=parent, kind='BLOCK', show_workflow=False)
            self.chat_panel.hide()
            self.attachment_bar.hide()
            self.workflow_settings.hide()

        def end_turn(self):
            super().end_turn()
            message = self.workflow.message_history.last(incl_roles=('assistant',))
            if message:
                self.parent.apply(message['content'])

        class ChatInputWidget(ChattableWorkflowWidget.ChatInputWidget):
            def set_user_mode(self):
                super().set_user_mode()
                self.mic_button.hide()

            class WorkflowParamsInput(ChattableWorkflowWidget.ChatInputWidget.WorkflowParamsInput):
                def load(self):
                    self.hide()
