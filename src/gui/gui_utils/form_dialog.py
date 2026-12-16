from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QLabel, QLineEdit,
    QPlainTextEdit, QPushButton, QWidget,
)

from gui.gui_utils.layouts import CHBoxLayout, CVBoxLayout


class FormDialog(QDialog):
    """A dialog with a heading, fields built from `schema`, a status and an
    error line, and Cancel plus an `action` button that calls `submit`.

    Schema items take `text`, `key`, `type`, `default`, `placeholder`,
    `required`, `password` and `num_lines`. `type` is str, bool, or a tuple
    of options for a combo, each a value or a (text, value) pair.
    `inline_labels` puts labels beside fields instead of above them.
    `extra_buttons` are (text, slot) pairs shown left of the buttons, enabled
    with the action button. Widgets added to `self.body` show between the
    fields and the status.
    """

    def __init__(
        self, parent, title, schema=(), heading=None, message=None,
        action='Save', width=440, inline_labels=False, extra_buttons=(),
    ):
        super().__init__(parent)
        self.setObjectName('formDialog')
        self.setWindowTitle(title)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setFixedWidth(width)
        self.schema = schema
        self.busy = False

        heading_lbl = QLabel(heading or title)
        heading_lbl.setObjectName('dialogTitle')

        self.fields = {}
        self.rows = {}
        self.form = QFormLayout() if inline_labels else None
        if self.form:
            self.form.setSpacing(8)
        fields_layout = self.form or CVBoxLayout()
        for item in schema:
            self.add_field(item, fields_layout)

        self.body = CVBoxLayout()
        self.status_lbl = QLabel()
        self.status_lbl.setObjectName('dialogDetail')
        self.status_lbl.setWordWrap(True)
        self.status_lbl.hide()
        self.error_lbl = QLabel()
        self.error_lbl.setObjectName('dialogError')
        self.error_lbl.setWordWrap(True)
        self.error_lbl.hide()

        self.cancel_btn = self.dialog_button('Cancel')
        self.cancel_btn.clicked.connect(self.reject)
        self.action_btn = self.dialog_button(action, primary=True)
        self.action_btn.clicked.connect(self.on_action)
        self.button_row = CHBoxLayout()
        self.button_row.setSpacing(8)
        self.extra_buttons = []
        for text, slot in extra_buttons:
            button = self.dialog_button(text)
            button.clicked.connect(
                lambda _=False, slot=slot: (self.show_error(''), slot()))
            self.button_row.addWidget(button)
            self.extra_buttons.append(button)
        self.button_row.addStretch(1)
        self.button_row.addWidget(self.cancel_btn)
        self.button_row.addWidget(self.action_btn)

        self.layout = CVBoxLayout(self)
        self.layout.setContentsMargins(24, 20, 24, 20)
        self.layout.addWidget(heading_lbl)
        if message:
            message_lbl = QLabel(message)
            message_lbl.setWordWrap(True)
            self.layout.addSpacing(12)
            self.layout.addWidget(message_lbl)
        self.layout.addSpacing(16)
        self.layout.addLayout(fields_layout)
        if self.form:
            self.layout.addSpacing(12)
        self.layout.addLayout(self.body)
        self.layout.addWidget(self.status_lbl)
        self.layout.addWidget(self.error_lbl)
        self.layout.addSpacing(18)
        self.layout.addLayout(self.button_row)

        self.refresh()

    @staticmethod
    def dialog_button(text, primary=False):
        button = QPushButton(text)
        button.setProperty('class', 'dialog-button')
        button.setProperty('primary', primary)
        button.setAutoDefault(primary)
        button.setDefault(primary)
        return button

    def add_field(self, item, layout):
        _type = item.get('type', str)
        default = item.get('default')
        if _type is bool:
            widget = QCheckBox(item['text'])
            widget.setChecked(bool(default))
            widget.toggled.connect(self.refresh)
        elif isinstance(_type, tuple):
            widget = QComboBox()
            for option in _type:
                text, value = option if isinstance(option, tuple) else (option, option)
                widget.addItem(text, value)
            widget.setCurrentIndex(max(widget.findData(default), 0))
            widget.currentIndexChanged.connect(self.refresh)
        elif item.get('num_lines', 1) > 1:
            widget = QPlainTextEdit(default or '')
            widget.setFixedHeight(
                widget.fontMetrics().lineSpacing() * item['num_lines'] + 16)
            widget.textChanged.connect(self.refresh)
        else:
            widget = QLineEdit(default or '')
            if item.get('password'):
                widget.setEchoMode(QLineEdit.Password)
            widget.textChanged.connect(self.refresh)
        if 'placeholder' in item:
            widget.setPlaceholderText(item['placeholder'])
        self.fields[item['key']] = widget

        label = QLabel(item['text'])
        label.setProperty('class', 'dialog-label')
        if self.form:
            self.form.addRow(label, widget)
            return
        row = QWidget()
        row_layout = CVBoxLayout(row)
        if _type is not bool:
            row_layout.addWidget(label)
            row_layout.addSpacing(4)
        row_layout.addWidget(widget)
        row_layout.addSpacing(12)
        layout.addWidget(row)
        self.rows[item['key']] = row

    def value(self, key):
        widget = self.fields[key]
        if isinstance(widget, QCheckBox):
            return widget.isChecked()
        if isinstance(widget, QComboBox):
            return widget.currentData()
        if isinstance(widget, QPlainTextEdit):
            return widget.toPlainText().strip()
        if widget.echoMode() == QLineEdit.Password:
            return widget.text()
        return widget.text().strip()

    def set_value(self, key, value):
        self.fields[key].setText(value)

    def set_field_visible(self, key, visible):
        if self.form:
            self.form.setRowVisible(self.fields[key], visible)
        else:
            self.rows[key].setVisible(visible)

    def refresh(self):
        ready = all(
            self.value(item['key']) for item in self.schema
            if item.get('required'))
        for button in (self.action_btn, *self.extra_buttons):
            button.setEnabled(ready and not self.busy)

    def set_status(self, text):
        self.status_lbl.setText(text)
        self.status_lbl.setVisible(bool(text))

    def set_busy(self, busy, status=''):
        self.busy = busy
        for widget in (*self.fields.values(), self.cancel_btn):
            widget.setEnabled(not busy)
        self.set_status(status)
        self.refresh()

    def show_error(self, text):
        self.error_lbl.setText(text)
        self.error_lbl.setVisible(bool(text))

    def reject(self):
        if not self.busy:
            super().reject()

    def on_action(self):
        self.show_error('')
        self.submit()

    def submit(self):
        self.accept()
