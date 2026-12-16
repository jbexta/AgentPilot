import math

import numpy as np
from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QCursor, QPainter, QPen, QPixmap

from plugins.studio.gui_utils.image_document import region_slices
from plugins.studio.utils.image_ops import feather

SELECTION_MODES = ['New', 'Add', 'Subtract', 'Intersect']
MODE_KEYS = {'New': 'replace', 'Add': 'add', 'Subtract': 'subtract', 'Intersect': 'intersect'}


class ToolEvent:
    """A pointer event on the canvas. `pos` is in document coordinates,
    `view_pos` in viewport pixels."""

    def __init__(self, pos: QPointF, view_pos: QPointF, button, modifiers, pressure: float = 1.0):
        self.pos = pos
        self.view_pos = view_pos
        self.button = button
        self.modifiers = modifiers
        self.pressure = pressure

    @property
    def shift(self) -> bool:
        return bool(self.modifiers & Qt.ShiftModifier)

    @property
    def alt(self) -> bool:
        return bool(self.modifiers & Qt.AltModifier)

    @property
    def ctrl(self) -> bool:
        return bool(self.modifiers & Qt.ControlModifier)


class CanvasTool:
    """
    Base class of image studio canvas tools.

    The canvas forwards pointer and key events to the active tool, with
    positions converted to document coordinates. Tools edit the document
    (`self.doc`), check the layer with `editable_layer()`, and push one
    history step when an edit completes. `options` describes the fields of
    the options bar, read back with `self.option(key)`.
    """
    display_name = 'Tool'
    icon = ''
    shortcut = ''  # tools sharing a key are cycled with Shift+key
    cursor = Qt.CrossCursor
    options = []  # dicts of key, text, type ('int', 'bool', 'choice', 'font'), default, min, max, suffix, choices
    hides_selection = False

    def __init__(self, canvas):
        self.canvas = canvas
        self.studio = canvas.studio

    @property
    def doc(self):
        return self.studio.doc

    def option(self, key):
        return self.studio.tool_option(self, key)

    def on_activate(self):
        pass

    def on_deactivate(self):
        self.finish(commit=True)

    def on_press(self, event: ToolEvent):
        pass

    def on_move(self, event: ToolEvent):
        pass

    def on_release(self, event: ToolEvent):
        pass

    def on_hover(self, event: ToolEvent):
        pass

    def on_double_click(self, event: ToolEvent):
        pass

    def on_key(self, event) -> bool:
        """Handle a key press before the studio's shortcuts, returning True
        if it was used."""
        return False

    def on_option_changed(self, key: str):
        pass

    def on_colors_changed(self):
        pass

    @property
    def pending(self) -> bool:
        """Whether the tool holds work waiting to be committed or cancelled."""
        return False

    def finish(self, commit: bool = True):
        """Commit or cancel any pending work."""

    def option_buttons(self) -> list:
        """(text, tooltip, callback) buttons shown after the options."""
        return []

    def get_cursor(self):
        return self.cursor

    def draw_overlay(self, painter: QPainter, scale: float):
        """Draw tool feedback over the canvas, in document coordinates.
        `scale` is the zoom, to size things in screen pixels."""

    def passes_to_scene(self, event) -> bool:
        """Whether a mouse event goes to the scene's items instead."""
        return False

    def update_overlay(self):
        self.canvas.viewport().update()

    def editable_layer(self):
        """The active layer if it can be edited, else None with a message."""
        return self.studio.editable_layer()

    def inside_doc(self, pos: QPointF) -> bool:
        return 0 <= pos.x() < self.doc.width and 0 <= pos.y() < self.doc.height


def drag_rect(start: QPointF, end: QPointF, square=False, from_center=False, snap=True) -> QRectF:
    """The rect dragged from start to end, optionally square or centred on
    start, with corners rounded to whole pixels."""
    if snap:
        start = QPointF(round(start.x()), round(start.y()))
        end = QPointF(round(end.x()), round(end.y()))
    dx, dy = end.x() - start.x(), end.y() - start.y()
    if square:
        side = max(abs(dx), abs(dy))
        dx, dy = math.copysign(side, dx), math.copysign(side, dy)
    if from_center:
        return QRectF(start.x() - dx, start.y() - dy, 2 * dx, 2 * dy).normalized()
    return QRectF(start.x(), start.y(), dx, dy).normalized()


def snap_angle(start: QPointF, end: QPointF, step_degrees: float = 45) -> QPointF:
    """`end` moved to the nearest angle from `start` in steps."""
    dx, dy = end.x() - start.x(), end.y() - start.y()
    angle = round(math.atan2(dy, dx) / math.radians(step_degrees)) * math.radians(step_degrees)
    length = math.hypot(dx, dy)
    return QPointF(start.x() + length * math.cos(angle), start.y() + length * math.sin(angle))


def sample_color(doc, pos: QPointF, size: int = 1, all_layers: bool = True):
    """The colour at a document point, averaged over a size x size square,
    from all layers or the active one. None outside the document."""
    x, y = int(pos.x()), int(pos.y())
    if not (0 <= x < doc.width and 0 <= y < doc.height):
        return None
    half = size // 2
    rect = doc.rect.intersected(QRect(x - half, y - half, size, size))
    if all_layers:
        pixels = doc.composite_array(rect, background=QColor(255, 255, 255))
    elif doc.active is not None:
        pixels = doc.layer_on_canvas(doc.active)[region_slices(rect)]
    else:
        return None
    r, g, b, a = pixels.reshape(-1, 4).mean(axis=0)
    return QColor(int(r + 0.5), int(g + 0.5), int(b + 0.5), int(a + 0.5))


def circle_cursor(diameter: float) -> QCursor:
    """A circle outline cursor of a brush's on-screen size, or a crosshair
    when too small or large to draw."""
    if not 6 <= diameter <= 250:
        return QCursor(Qt.CrossCursor)
    size = int(diameter) + 4
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    for color, width in ((QColor(255, 255, 255, 200), 3), (QColor(0, 0, 0), 1)):
        painter.setPen(QPen(color, width))
        painter.drawEllipse(QRectF(2, 2, diameter, diameter))
    painter.end()
    return QCursor(pixmap, size // 2, size // 2)


def shift_mask(mask: np.ndarray, dx: int, dy: int) -> np.ndarray:
    """A mask moved by (dx, dy), clearing what moves in."""
    out = np.zeros_like(mask)
    height, width = mask.shape
    if abs(dx) < width and abs(dy) < height:
        out[max(dy, 0):height + min(dy, 0), max(dx, 0):width + min(dx, 0)] = \
            mask[max(-dy, 0):height + min(-dy, 0), max(-dx, 0):width + min(-dx, 0)]
    return out


def draw_ants(painter: QPainter, shape, offset: float = 0):
    """Draw a path, rect or lines as marching ants with cosmetic pens."""
    white = QPen(QColor(255, 255, 255), 0)
    black = QPen(QColor(0, 0, 0), 0, Qt.CustomDashLine)
    black.setDashPattern([4, 4])
    black.setDashOffset(offset)
    painter.setBrush(Qt.NoBrush)
    for pen in (white, black):
        painter.setPen(pen)
        if isinstance(shape, list):
            painter.drawLines(shape)
        elif isinstance(shape, QRectF):
            painter.drawRect(shape)
        else:
            painter.drawPath(shape)


class SelectionTool(CanvasTool):
    """Base of the selection tools: works out how a new selection combines
    with the current one, and commits it as a history step."""
    options = [
        {'key': 'mode', 'text': 'Mode', 'type': 'choice', 'choices': SELECTION_MODES, 'default': 'New'},
        {'key': 'feather', 'text': 'Feather', 'type': 'int', 'default': 0, 'min': 0, 'max': 250, 'suffix': ' px'},
    ]

    def selection_mode(self, event: ToolEvent) -> str:
        """Shift adds, Alt subtracts and both intersect, as in Photoshop."""
        if event.shift and event.alt:
            return 'intersect'
        if event.shift:
            return 'add'
        if event.alt:
            return 'subtract'
        return MODE_KEYS[self.option('mode')]

    def commit_selection(self, mask, mode: str):
        self.studio.set_selection(feather(mask, self.option('feather') or 0), mode, self.display_name)

    def deselect_on_click(self, mode: str):
        """A click without a drag deselects, in New mode."""
        if mode == 'replace':
            self.studio.deselect()
