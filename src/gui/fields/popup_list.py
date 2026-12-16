from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QFrame, QPushButton

from gui.fields.list import List
from gui.gui_utils.layouts import CVBoxLayout
from utils.helpers import set_module_type


@set_module_type('Fields')
class PopupList(QPushButton):
    """A button showing a list of text, click it to add, remove and reorder
    the items in a popup."""

    option_schema = []

    def __init__(self, parent, **kwargs):
        super().__init__(parent)
        self.parent = parent
        self.placeholder_text = kwargs.get('placeholder', '')
        self.popup = QFrame(self, Qt.Popup)
        self.list = List(self, of_type='text')
        CVBoxLayout(self.popup).addWidget(self.list)
        self.clicked.connect(self.show_popup)
        self.refresh_text()

    def show_popup(self):
        self.popup.setMinimumWidth(max(self.width(), 200))
        self.popup.adjustSize()
        self.popup.move(self.mapToGlobal(self.rect().topLeft()) - QPoint(0, self.popup.height()))
        self.popup.show()

    def update_config(self):
        if self.popup.isVisible():
            self.show_popup()
        self.refresh_text()
        self.parent.update_config()

    def refresh_text(self):
        self.setText(', '.join(self.get_value()) or self.placeholder_text)

    def get_value(self):
        return [v for v in self.list.get_value() if v]

    def set_value(self, value):
        self.list.set_value(value)
        self.refresh_text()
