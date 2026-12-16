import numpy as np
from PySide6.QtCore import Qt

from plugins.studio.gui_utils.image_document import region_slices
from plugins.studio.utils.image_ops import erase, paint
from plugins.studio.tools.image.base import CanvasTool, shift_mask
from utils.helpers import set_module_type

NUDGE_KEYS = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0), Qt.Key_Up: (0, -1), Qt.Key_Down: (0, 1)}


@set_module_type('Image_tools')
class Move(CanvasTool):
    """Drags the active layer, or the selected pixels of it with the
    selection, and nudges them with the arrow keys (Shift for 10 px)."""
    display_name = 'Move'
    icon = '✥'
    shortcut = 'V'
    cursor = Qt.SizeAllCursor

    def __init__(self, canvas):
        super().__init__(canvas)
        self.layer = None
        self.start = None
        self.offset = (0, 0)
        self.origin = (0, 0)
        self.floating = None  # selected pixels lifted off the layer
        self.remainder = None  # the layer without them
        self.mask = None
        self.bounds = None

    def on_press(self, event):
        if self.begin():
            self.start = event.pos

    def begin(self) -> bool:
        layer = self.editable_layer()
        if not layer:
            return False
        self.layer = layer
        self.offset = (0, 0)
        self.origin = (layer.x, layer.y)
        self.floating = None
        if self.doc.selection is not None:
            # Lift the selected pixels off the layer, to float above the rest
            layer.ensure_rect(self.doc.rect)
            alpha = self.doc.layer_selection_alpha(layer)
            self.remainder = erase(layer.pixels, alpha)
            self.floating = layer.pixels.copy()
            self.floating[..., 3] = (self.floating[..., 3] * alpha + 0.5).astype(np.uint8)
            self.mask = self.doc.selection
            self.bounds = self.doc.selection_bounds()
            layer.detach()
        return True

    def on_move(self, event):
        if self.layer is None or self.start is None:
            return
        self.move_to(round(event.pos.x() - self.start.x()), round(event.pos.y() - self.start.y()))

    def move_to(self, dx: int, dy: int):
        if (dx, dy) == self.offset:
            return
        previous, self.offset = self.offset, (dx, dy)
        layer = self.layer
        if self.floating is None:
            old = layer.rect
            layer.x, layer.y = self.origin[0] + dx, self.origin[1] + dy
            self.doc.changed(old.united(layer.rect))
            return

        # Recomposite the floating pixels over the area they covered and now cover
        area = self.bounds.translated(*previous).united(self.bounds.translated(dx, dy)).intersected(layer.rect)
        self.doc.selection = shift_mask(self.mask, dx, dy)
        self.doc.selection_changed.emit()
        if area.isEmpty():
            return
        region = region_slices(area, layer.x, layer.y)
        shifted = np.zeros((area.height(), area.width(), 4), np.uint8)
        source = area.translated(-dx, -dy).intersected(layer.rect)
        if not source.isEmpty():
            shifted[region_slices(source.translated(dx, dy), area.x(), area.y())] = \
                self.floating[region_slices(source, layer.x, layer.y)]
        layer.pixels[region] = paint(self.remainder[region], np.ones((area.height(), area.width()), np.float32), shifted)
        self.doc.changed(area)

    def on_release(self, event):
        if self.layer is None:
            return
        moved = self.offset != (0, 0)
        self.layer = self.start = self.floating = self.remainder = self.mask = None
        if moved:
            self.doc.history.push(self.display_name)

    def finish(self, commit=True):
        self.on_release(None)

    def on_key(self, event) -> bool:
        step = NUDGE_KEYS.get(event.key())
        if not step or self.layer is not None:
            return False
        if self.begin():
            distance = 10 if event.modifiers() & Qt.ShiftModifier else 1
            self.move_to(step[0] * distance, step[1] * distance)
            self.on_release(None)
        return True
