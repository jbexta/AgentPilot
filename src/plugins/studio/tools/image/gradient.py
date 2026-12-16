import math

import numpy as np
from PySide6.QtCore import QLineF, QRectF
from PySide6.QtGui import QColor, QPen

from plugins.studio.gui_utils.image_document import rgba
from plugins.studio.utils.image_ops import gradient
from plugins.studio.tools.image.base import CanvasTool, snap_angle
from plugins.studio.tools.image.fill import OPACITY_OPTION
from utils.helpers import set_module_type


@set_module_type('Image_tools')
class Gradient(CanvasTool):
    """Drag to fill with a linear or radial gradient from the foreground
    colour. Shift snaps the angle to 45 degrees."""
    display_name = 'Gradient'
    icon = '▤'
    shortcut = 'G'
    options = [
        {'key': 'style', 'text': 'Style', 'type': 'choice', 'choices': ['Linear', 'Radial'], 'default': 'Linear'},
        {'key': 'colors', 'text': 'Colors', 'type': 'choice', 'default': 'Foreground to Background',
         'choices': ['Foreground to Background', 'Foreground to Transparent']},
        OPACITY_OPTION,
    ]

    def __init__(self, canvas):
        super().__init__(canvas)
        self.start = None
        self.end = None

    def on_press(self, event):
        if self.editable_layer() is not None:
            self.start = self.end = event.pos

    def on_move(self, event):
        if self.start is not None:
            self.end = snap_angle(self.start, event.pos) if event.shift else event.pos
            self.update_overlay()

    def on_release(self, event):
        if self.start is None:
            return
        start, end, self.start = self.start, self.end, None
        self.update_overlay()
        if math.hypot(end.x() - start.x(), end.y() - start.y()) < 1:
            return
        doc = self.doc
        fg = rgba(doc.fg)
        bg = fg[:3] + (0,) if self.option('colors') == 'Foreground to Transparent' else rgba(doc.bg)
        source = gradient(doc.width, doc.height, (start.x(), start.y()), (end.x(), end.y()),
                          self.option('style') == 'Radial', (fg, bg))
        alpha = np.full((doc.height, doc.width), self.option('opacity') / 100, np.float32)
        self.studio.paint_document(alpha, source, self.display_name)

    def finish(self, commit=True):
        self.start = None

    def draw_overlay(self, painter, scale):
        if self.start is None:
            return
        line = QLineF(self.start, self.end)
        painter.setPen(QPen(QColor(255, 255, 255), 3 / scale))
        painter.drawLine(line)
        painter.setPen(QPen(QColor(0, 0, 0), 0))
        painter.drawLine(line)
        radius = 3 / scale
        for point in (self.start, self.end):
            painter.drawRect(QRectF(point.x() - radius, point.y() - radius, 2 * radius, 2 * radius))
