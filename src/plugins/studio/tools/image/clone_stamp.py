import numpy as np
from PySide6.QtCore import QLineF, QPointF
from PySide6.QtGui import QColor, QPen

from plugins.studio.utils.image_ops import paint
from plugins.studio.tools.image.brush import Brush, PRESSURE_OPTIONS, SIZE_OPTIONS
from utils.helpers import set_module_type


@set_module_type('Image_tools')
class CloneStamp(Brush):
    """Alt-click sets the source point, then strokes paint the layer's
    pixels from the source, at the same offset for every stroke when
    aligned."""
    display_name = 'Clone Stamp'
    icon = '⎙'
    shortcut = 'S'
    options = SIZE_OPTIONS + [
        {'key': 'opacity', 'text': 'Opacity', 'type': 'int', 'default': 100, 'min': 1, 'max': 100, 'suffix': '%'},
        {'key': 'flow', 'text': 'Flow', 'type': 'int', 'default': 100, 'min': 1, 'max': 100, 'suffix': '%'},
        {'key': 'aligned', 'text': 'Aligned', 'type': 'bool', 'default': True},
    ] + PRESSURE_OPTIONS

    def __init__(self, canvas):
        super().__init__(canvas)
        self.source = None
        self.offset = None
        self.pointer = None

    def alt_click(self, event) -> bool:
        self.source = QPointF(int(event.pos.x()), int(event.pos.y()))
        self.offset = None
        self.studio.show_status('Clone source set')
        self.update_overlay()
        return True

    def begin(self, layer, event) -> bool:
        if self.source is None:
            self.studio.show_status('Alt-click to set the clone source')
            return False
        if self.offset is None or not self.option('aligned'):
            self.offset = QPointF(int(self.source.x() - event.pos.x()), int(self.source.y() - event.pos.y()))
        return True

    def on_hover(self, event):
        self.pointer = event.pos
        if self.offset is not None:
            self.update_overlay()

    def on_move(self, event):
        self.pointer = event.pos
        super().on_move(event)
        self.update_overlay()

    def apply(self, base, alpha, rows, cols):
        dx, dy = int(self.offset.x()), int(self.offset.y())
        height, width = self.base.shape[:2]
        source = np.zeros_like(base)
        src_y0, src_x0 = rows.start + dy, cols.start + dx
        y0, x0 = max(src_y0, 0), max(src_x0, 0)
        y1, x1 = min(src_y0 + base.shape[0], height), min(src_x0 + base.shape[1], width)
        if y0 < y1 and x0 < x1:
            source[y0 - src_y0:y1 - src_y0, x0 - src_x0:x1 - src_x0] = self.base[y0:y1, x0:x1]
        return paint(base, alpha, source)

    def draw_overlay(self, painter, scale):
        if self.source is None:
            return
        point = self.source
        if self.offset is not None and self.pointer is not None:
            point = self.pointer + self.offset
        arm = 6 / scale
        painter.setPen(QPen(QColor(0, 0, 0), 0))
        painter.drawLines([QLineF(point.x() - arm, point.y(), point.x() + arm, point.y()),
                           QLineF(point.x(), point.y() - arm, point.x(), point.y() + arm)])
