from PySide6.QtGui import QFontDatabase

from gui.fields.combo import BaseCombo
from utils.helpers import block_signals


class FontComboBox(BaseCombo):
    def __init__(self, parent, **kwargs):
        self.first_item = kwargs.pop('first_item', None)
        super().__init__(parent, **kwargs)

        with block_signals(self):
            self.addItem('')
            available_fonts = QFontDatabase.families()
            self.addItems(available_fonts)
