from PySide6.QtCore import QRectF, Qt

from plugins.studio.tools.image.base import draw_ants
from plugins.studio.tools.image.hand import Hand
from utils.helpers import set_module_type

DRAG_DISTANCE = 4  # screen pixels


@set_module_type('Image_tools')
class Zoom(Hand):
    """Click to zoom in on a point, Alt-click to zoom out, or drag around an
    area to zoom to it."""
    display_name = 'Zoom'
    icon = '🔍'
    shortcut = 'Z'
    cursor = Qt.CrossCursor

    def __init__(self, canvas):
        super().__init__(canvas)
        self.start = None
        self.end = None

    def on_press(self, event):
        self.start = self.end = event

    def on_move(self, event):
        if self.start is not None:
            self.end = event
            self.update_overlay()

    def on_release(self, event):
        start, end, self.start = self.start, self.end, None
        if start is None:
            return
        self.update_overlay()
        dragged = (end.view_pos - start.view_pos).manhattanLength() > DRAG_DISTANCE
        if dragged and not start.alt:
            self.canvas.zoom_to_rect(QRectF(start.pos, end.pos).normalized())
        else:
            self.canvas.zoom_step(-1 if start.alt else 1, start.view_pos)

    def draw_overlay(self, painter, scale):
        if self.start is not None and self.end is not self.start:
            draw_ants(painter, QRectF(self.start.pos, self.end.pos).normalized())
