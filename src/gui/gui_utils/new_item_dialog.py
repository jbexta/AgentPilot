from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QLabel, QLineEdit, QPlainTextEdit, QProgressBar, QPushButton,
    QWidget,
)

from gui.gui_utils.layouts import CHBoxLayout, CVBoxLayout


class NewItemDialog(QDialog):
    """Base of the dialogs that create something: a heading, the fields
    added to `body`, an error line, a progress bar and status for slow
    work, and Cancel plus `create_btn`, which calls `on_create`."""

    def __init__(self, parent, title, heading, detail=None, action='Create'):
        super().__init__(parent)
        self.setObjectName('newItemDialog')
        self.setWindowTitle(title)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setFixedWidth(520)

        heading_lbl = QLabel(heading)
        heading_lbl.setObjectName('newItemTitle')

        self.body = CVBoxLayout()

        self.error_lbl = QLabel()
        self.error_lbl.setObjectName('dialogError')
        self.error_lbl.setWordWrap(True)

        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName('newItemProgress')
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(4)
        self.status_lbl = QLabel()
        self.status_lbl.setObjectName('newItemStatus')

        self.cancel_btn = QPushButton('Cancel')
        self.cancel_btn.setProperty('class', 'dialog-button')
        self.cancel_btn.setAutoDefault(False)
        self.cancel_btn.clicked.connect(self.reject)
        self.create_btn = QPushButton(action)
        self.create_btn.setProperty('class', 'dialog-button')
        self.create_btn.setProperty('primary', True)
        self.create_btn.setDefault(True)
        self.create_btn.clicked.connect(self.on_create)
        button_row = CHBoxLayout()
        button_row.setSpacing(8)
        button_row.addStretch(1)
        button_row.addWidget(self.cancel_btn)
        button_row.addWidget(self.create_btn)

        self.layout = CVBoxLayout(self)
        self.layout.setContentsMargins(24, 20, 24, 20)
        self.layout.addWidget(heading_lbl)
        if detail:
            detail_lbl = QLabel(detail)
            detail_lbl.setObjectName('dialogDetail')
            detail_lbl.setWordWrap(True)
            self.layout.addSpacing(4)
            self.layout.addWidget(detail_lbl)
        self.layout.addSpacing(16)
        self.layout.addLayout(self.body)
        self.layout.addSpacing(6)
        self.layout.addWidget(self.error_lbl)
        self.layout.addWidget(self.progress_bar)
        self.layout.addSpacing(4)
        self.layout.addWidget(self.status_lbl)
        self.layout.addSpacing(18)
        self.layout.addLayout(button_row)

        self.show_error('')
        self.progress_bar.hide()
        self.status_lbl.hide()

    def field(self, label_text, input_widget):
        label = QLabel(label_text)
        label.setProperty('class', 'new-item-label')
        widget = QWidget()
        layout = CVBoxLayout(widget)
        layout.setSpacing(6)
        layout.setContentsMargins(0, 0, 0, 14)
        layout.addWidget(label)
        layout.addWidget(input_widget)
        return widget

    def show_error(self, text):
        self.error_lbl.setText(text)
        self.error_lbl.setVisible(bool(text))

    def fit(self):
        self.layout.activate()
        self.adjustSize()

    def on_create(self):
        self.accept()


class NewNamedItemDialog(NewItemDialog):
    """Asks for a name and a description. With `name_required` off, either
    one will do. On accept, `name` and `description` hold them."""

    def __init__(
        self, parent, title, heading, description_placeholder,
        name_placeholder='', detail=None, name_required=True,
    ):
        super().__init__(parent, title, heading, detail=detail)
        self.name_required = name_required
        self.name = ''
        self.description = ''

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText(name_placeholder)
        self.name_edit.textChanged.connect(self.refresh)

        self.description_edit = QPlainTextEdit()
        self.description_edit.setPlaceholderText(description_placeholder)
        self.description_edit.setFixedHeight(120)
        self.description_edit.setTabChangesFocus(True)
        self.description_edit.textChanged.connect(self.refresh)

        self.body.addWidget(self.field('Name', self.name_edit))
        self.body.addWidget(self.field('Description', self.description_edit))

        self.refresh()
        self.name_edit.setFocus()

    def refresh(self):
        name = self.name_edit.text().strip()
        description = self.description_edit.toPlainText().strip()
        self.create_btn.setEnabled(
            bool(name) if self.name_required else bool(name or description))
        self.fit()

    def on_create(self):
        self.name = self.name_edit.text().strip()
        self.description = self.description_edit.toPlainText().strip()
        self.accept()
