from PySide6.QtCore import Qt

from plugins.studio.tools.image.base import CanvasTool
from utils.helpers import set_module_type


@set_module_type('Image_tools')
class Hand(CanvasTool):
    """Drag to scroll the view. Holding Space gives this tool with any other."""
    display_name = 'Hand'
    icon = '✋'
    shortcut = 'H'
    cursor = Qt.OpenHandCursor

    def __init__(self, canvas):
        super().__init__(canvas)
        self.last = None

    def on_press(self, event):
        self.last = event.view_pos
        self.canvas.viewport().setCursor(Qt.ClosedHandCursor)

    def on_move(self, event):
        if self.last is not None:
            self.canvas.pan_by(event.view_pos - self.last)
            self.last = event.view_pos

    def on_release(self, event):
        self.last = None
        self.canvas.viewport().setCursor(self.cursor)

    def option_buttons(self):
        return [('100%', 'Actual pixels (Ctrl+1)', self.canvas.zoom_actual),
                ('Fit Screen', 'Fit on screen (Ctrl+0)', self.canvas.zoom_fit)]
