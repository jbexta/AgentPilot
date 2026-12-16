import os

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QLineEdit

from gui import system
from utils.helpers import set_module_type


@set_module_type('Fields')
class Secret(QLineEdit):
    """A masked input for a secret. Its value is the secret's name, the
    input reads and writes the secret itself in the keyring."""

    option_schema = []

    def __init__(self, parent, **kwargs):
        super().__init__(parent)
        self.name = ''
        self.setEchoMode(QLineEdit.Password)
        self.reveal_action = self.addAction(
            QIcon(':/resources/icon-eye.png'), QLineEdit.TrailingPosition)
        self.reveal_action.triggered.connect(self.toggle_reveal)
        self.editingFinished.connect(self.save)

    def toggle_reveal(self):
        hidden = self.echoMode() == QLineEdit.Password
        self.setEchoMode(QLineEdit.Normal if hidden else QLineEdit.Password)
        self.reveal_action.setIcon(QIcon(
            ':/resources/icon-eye-cross.png' if hidden
            else ':/resources/icon-eye.png'))

    def get_value(self):
        return self.name

    def set_value(self, value):
        secrets = system.manager.secrets
        self.name = value
        self.setText(secrets.stored(value))
        self.setReadOnly(not secrets.has_keyring)
        if not secrets.has_keyring:
            self.setPlaceholderText(
                f'No keyring found, set the {value} environment variable')
        elif os.environ.get(value):
            self.setPlaceholderText(f'From the {value} environment variable')
        else:
            self.setPlaceholderText('Not set')

    def save(self):
        if not self.isModified():
            return
        system.manager.secrets.set(self.name, self.text())
        self.setModified(False)
