import math

import numpy as np
from PySide6.QtCore import QPointF, QRect

from plugins.studio.gui_utils.image_document import rgba
from plugins.studio.utils.image_ops import dab, paint
from plugins.studio.tools.image.base import CanvasTool, circle_cursor, sample_color
from utils.helpers import set_module_type

SIZE_OPTIONS = [
    {'key': 'size', 'text': 'Size', 'type': 'int', 'default': 20, 'min': 1, 'max': 1000, 'suffix': ' px'},
    {'key': 'hardness', 'text': 'Hardness', 'type': 'int', 'default': 100, 'min': 0, 'max': 100, 'suffix': '%'},
]
PRESSURE_OPTIONS = [
    {'key': 'pressure_size', 'text': 'Pressure size', 'type': 'bool', 'default': True},
    {'key': 'pressure_opacity', 'text': 'Pressure opacity', 'type': 'bool', 'default': False},
]


@set_module_type('Image_tools')
class Brush(CanvasTool):
    """
    Paints round dabs along the stroke, spaced evenly between pointer
    events. Dabs build up coverage by the flow, and the stroke is capped at
    the opacity, so overlapping dabs within one stroke don't darken past it.
    Subclasses change what the coverage applies with `apply`.
    """
    display_name = 'Brush'
    icon = '🖌'
    shortcut = 'B'
    options = SIZE_OPTIONS + [
        {'key': 'opacity', 'text': 'Opacity', 'type': 'int', 'default': 100, 'min': 1, 'max': 100, 'suffix': '%'},
        {'key': 'flow', 'text': 'Flow', 'type': 'int', 'default': 100, 'min': 1, 'max': 100, 'suffix': '%'},
    ] + PRESSURE_OPTIONS

    def __init__(self, canvas):
        super().__init__(canvas)
        self.layer = None
        self.base = None
        self.coverage = None
        self.selection = None
        self.last = None
        self.carry = 0.0

    def get_cursor(self):
        return circle_cursor(self.option('size') * self.canvas.zoom)

    def alt_click(self, event) -> bool:
        """Alt-click samples the foreground colour, as in Photoshop."""
        color = sample_color(self.doc, event.pos)
        if color:
            self.doc.set_fg(color)
        return True

    def begin(self, layer, event) -> bool:
        """Prepare a stroke, returning False to refuse it."""
        return True

    def on_press(self, event):
        if event.alt and self.alt_click(event):
            return
        layer = self.editable_layer()
        if not layer or not self.begin(layer, event):
            return
        layer.ensure_rect(self.doc.rect)
        self.base = layer.pixels
        layer.detach()
        self.layer = layer
        self.coverage = np.zeros(self.base.shape[:2], np.float32)
        self.selection = self.doc.layer_selection_alpha(layer)
        self.last = (event.pos, event.pressure)
        self.carry = 0.0
        self.stamp([(event.pos, event.pressure)])

    def on_move(self, event):
        if self.layer is None:
            return
        (last_pos, last_pressure), pos = self.last, event.pos
        dx, dy = pos.x() - last_pos.x(), pos.y() - last_pos.y()
        distance = math.hypot(dx, dy)
        spacing = max(1.0, self.option('size') * 0.1)
        dabs = []
        along = spacing - self.carry
        while along <= distance:
            f = along / distance
            dabs.append((QPointF(last_pos.x() + dx * f, last_pos.y() + dy * f),
                         last_pressure + (event.pressure - last_pressure) * f))
            along += spacing
        self.carry = distance - (along - spacing)
        self.last = (pos, event.pressure)
        self.stamp(dabs)

    def on_release(self, event):
        if self.layer is None:
            return
        self.layer = self.base = self.coverage = self.selection = None
        self.doc.history.push(self.display_name)

    def finish(self, commit=True):
        if self.layer is not None:
            self.on_release(None)

    def stamp(self, dabs):
        """Add dabs to the stroke's coverage and repaint the area they cover."""
        layer, coverage = self.layer, self.coverage
        height, width = coverage.shape
        hardness = self.option('hardness') / 100
        flow = self.flow()
        bounds = None
        for pos, pressure in dabs:
            size = self.option('size') * (pressure if self.option('pressure_size') else 1)
            radius = max(size / 2, 0.5)
            amount = flow * (pressure if self.option('pressure_opacity') else 1)
            cx, cy = pos.x() - layer.x, pos.y() - layer.y
            x0, y0 = max(int(cx - radius - 1), 0), max(int(cy - radius - 1), 0)
            x1, y1 = min(int(cx + radius + 2), width), min(int(cy + radius + 2), height)
            if x0 >= x1 or y0 >= y1:
                continue
            region = coverage[y0:y1, x0:x1]
            region += dab(radius, hardness, cx, cy, x0, y0, x1 - x0, y1 - y0) * amount * (1 - region)
            dab_rect = QRect(x0, y0, x1 - x0, y1 - y0)
            bounds = dab_rect if bounds is None else bounds.united(dab_rect)
        if bounds is not None:
            self.render(bounds)

    def render(self, rect: QRect):
        rows, cols = slice(rect.y(), rect.y() + rect.height()), slice(rect.x(), rect.x() + rect.width())
        alpha = np.minimum(self.coverage[rows, cols], 1) * (self.stroke_opacity() / 100)
        if self.selection is not None:
            alpha = alpha * self.selection[rows, cols]
        self.layer.pixels[rows, cols] = self.apply(self.base[rows, cols], alpha, rows, cols)
        self.doc.changed(rect.translated(self.layer.x, self.layer.y))

    def flow(self) -> float:
        return self.option('flow') / 100

    def stroke_opacity(self) -> int:
        return self.option('opacity')

    def apply(self, base, alpha, rows, cols):
        """The stroke's result over a region of the layer, from its pixels
        before the stroke and the stroke's coverage there."""
        return paint(base, alpha, rgba(self.doc.fg))
