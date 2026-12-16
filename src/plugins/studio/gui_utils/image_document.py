"""
Document model of the image studio: layers, selection, colours and history,
and the compositor that renders the layers.

Pixels are RGBA uint8 numpy arrays with straight alpha. A pixel array held by
a history state is never edited in place: edits replace `layer.pixels` (or
call `layer.detach()` first), so history snapshots can share arrays.
"""
import itertools
import os
from enum import Enum

import numpy as np
from PIL import Image, ImageOps
from PySide6.QtCore import QLineF, QObject, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter

MAX_PIXELS = 40_000_000
HISTORY_LIMIT = 50
HISTORY_BYTES = 1_500_000_000


class BlendMode(Enum):
    NORMAL = 'Normal'
    DARKEN = 'Darken'
    MULTIPLY = 'Multiply'
    COLOR_BURN = 'Color Burn'
    LIGHTEN = 'Lighten'
    SCREEN = 'Screen'
    COLOR_DODGE = 'Color Dodge'
    ADD = 'Linear Dodge (Add)'
    OVERLAY = 'Overlay'
    SOFT_LIGHT = 'Soft Light'
    HARD_LIGHT = 'Hard Light'
    DIFFERENCE = 'Difference'
    EXCLUSION = 'Exclusion'


COMPOSITION_MODES = {
    BlendMode.NORMAL: QPainter.CompositionMode_SourceOver,
    BlendMode.DARKEN: QPainter.CompositionMode_Darken,
    BlendMode.MULTIPLY: QPainter.CompositionMode_Multiply,
    BlendMode.COLOR_BURN: QPainter.CompositionMode_ColorBurn,
    BlendMode.LIGHTEN: QPainter.CompositionMode_Lighten,
    BlendMode.SCREEN: QPainter.CompositionMode_Screen,
    BlendMode.COLOR_DODGE: QPainter.CompositionMode_ColorDodge,
    BlendMode.ADD: QPainter.CompositionMode_Plus,
    BlendMode.OVERLAY: QPainter.CompositionMode_Overlay,
    BlendMode.SOFT_LIGHT: QPainter.CompositionMode_SoftLight,
    BlendMode.HARD_LIGHT: QPainter.CompositionMode_HardLight,
    BlendMode.DIFFERENCE: QPainter.CompositionMode_Difference,
    BlendMode.EXCLUSION: QPainter.CompositionMode_Exclusion,
}


def blend_mode_named(name: str) -> BlendMode:
    """The blend mode with this name, Normal for unknown names."""
    return next((m for m in BlendMode if m.value == name), BlendMode.NORMAL)


# ---------- conversions ----------
def array_to_qimage(pixels: np.ndarray) -> QImage:
    """Wrap an RGBA array as a QImage without copying. Keep `pixels` alive
    while the image is used."""
    height, width = pixels.shape[:2]
    return QImage(pixels.data, width, height, width * 4, QImage.Format_RGBA8888)


def qimage_to_array(image: QImage) -> np.ndarray:
    """Copy a QImage into an RGBA array."""
    image = image.convertToFormat(QImage.Format_RGBA8888)
    width, height = image.width(), image.height()
    rows = np.frombuffer(image.constBits(), np.uint8).reshape(height, image.bytesPerLine())
    return rows[:, :width * 4].reshape(height, width, 4).copy()


def paint_mask(width: int, height: int, draw) -> np.ndarray:
    """A uint8 mask of the given size, white where `draw(painter)` paints."""
    image = QImage(width, height, QImage.Format_Grayscale8)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(255, 255, 255))
    draw(painter)
    painter.end()
    rows = np.frombuffer(image.constBits(), np.uint8).reshape(height, image.bytesPerLine())
    return rows[:, :width].copy()


def rgba(color: QColor) -> tuple:
    return color.red(), color.green(), color.blue(), color.alpha()


def region_slices(rect: QRect, x: int = 0, y: int = 0):
    """Array slices of `rect`, in an array whose top-left is at (x, y)."""
    return (slice(rect.y() - y, rect.y() + rect.height() - y),
            slice(rect.x() - x, rect.x() + rect.width() - x))


def mask_bounds(mask: np.ndarray):
    """QRect bounding the non-zero values of a 2D array, or None if empty."""
    rows = np.flatnonzero(mask.any(axis=1))
    if not len(rows):
        return None
    cols = np.flatnonzero(mask.any(axis=0))
    return QRect(int(cols[0]), int(rows[0]),
                 int(cols[-1] - cols[0] + 1), int(rows[-1] - rows[0] + 1))


def mask_outline(mask: np.ndarray) -> list:
    """Lines tracing the edges of a mask (selected where >= 128), merged
    into runs, for drawing marching ants."""
    selected = mask >= 128
    lines = []
    for edges, horizontal in ((np.diff(np.pad(selected, ((1, 1), (0, 0))).view(np.int8), axis=0) != 0, True),
                              (np.diff(np.pad(selected, ((0, 0), (1, 1))).view(np.int8), axis=1) != 0, False)):
        runs = edges if horizontal else edges.T
        padded = np.pad(runs, ((0, 0), (1, 1))).view(np.int8)
        steps = np.diff(padded, axis=1)
        starts = np.argwhere(steps == 1)
        ends = np.argwhere(steps == -1)
        for (line, start), (_, end) in zip(starts.tolist(), ends.tolist()):
            if horizontal:
                lines.append(QLineF(start, line, end, line))
            else:
                lines.append(QLineF(line, start, line, end))
    return lines


def combine_masks(old, new, mode: str):
    """Combine selection masks: 'replace', 'add', 'subtract' or 'intersect'."""
    if mode == 'add' and old is not None:
        return np.maximum(old, new)
    if mode == 'subtract':
        return None if old is None else np.minimum(old, 255 - new)
    if mode == 'intersect':
        return None if old is None else np.minimum(old, new)
    return new


def load_image(path: str):
    """Read an image file as RGBA, rendering SVGs at their own size.
    Returns (image, downscaled) where images over MAX_PIXELS are downscaled."""
    if path.lower().endswith('.svg'):
        qimage = QImage(path)
        if qimage.isNull():
            raise ValueError('Unreadable SVG')
        image = Image.fromarray(qimage_to_array(qimage), 'RGBA')
    else:
        with Image.open(path) as opened:
            image = ImageOps.exif_transpose(opened).convert('RGBA')
    pixels = image.width * image.height
    if pixels <= MAX_PIXELS:
        return image, False
    scale = (MAX_PIXELS / pixels) ** 0.5
    size = (max(1, int(image.width * scale)), max(1, int(image.height * scale)))
    return image.resize(size, Image.LANCZOS), True


# ---------- layers ----------
class Layer:
    """An RGBA image positioned in document space, with opacity, visibility,
    lock and blend mode."""
    PROPS = ('name', 'visible', 'opacity', 'blend_mode', 'locked', 'x', 'y')
    _ids = itertools.count(1)

    def __init__(self, name: str, pixels: np.ndarray, x: int = 0, y: int = 0):
        self.id = next(Layer._ids)
        self.name = name
        self.pixels = pixels
        self.x = x
        self.y = y
        self.visible = True
        self.opacity = 1.0
        self.blend_mode = BlendMode.NORMAL
        self.locked = False

    @classmethod
    def blank(cls, name: str, width: int, height: int, color=(0, 0, 0, 0)) -> 'Layer':
        pixels = np.empty((height, width, 4), np.uint8)
        pixels[:] = color
        return cls(name, pixels)

    @classmethod
    def from_image(cls, name: str, image: Image.Image) -> 'Layer':
        return cls(name, np.array(image.convert('RGBA')))

    @property
    def pixels(self) -> np.ndarray:
        return self._pixels

    @pixels.setter
    def pixels(self, value: np.ndarray):
        self._pixels = np.ascontiguousarray(value, np.uint8)

    @property
    def width(self) -> int:
        return self._pixels.shape[1]

    @property
    def height(self) -> int:
        return self._pixels.shape[0]

    @property
    def rect(self) -> QRect:
        return QRect(self.x, self.y, self.width, self.height)

    @property
    def image(self) -> Image.Image:
        """A PIL copy of the pixels."""
        return Image.fromarray(self._pixels.copy(), 'RGBA')

    @image.setter
    def image(self, image: Image.Image):
        self.pixels = np.array(image.convert('RGBA'))

    def qimage(self) -> QImage:
        return array_to_qimage(self._pixels)

    def detach(self):
        """Give the layer its own copy of its pixels, to edit in place."""
        self.pixels = self._pixels.copy()

    def copy(self, name: str = None) -> 'Layer':
        layer = Layer(name or f'{self.name} copy', self._pixels.copy(), self.x, self.y)
        for prop in ('visible', 'opacity', 'blend_mode'):
            setattr(layer, prop, getattr(self, prop))
        return layer

    def ensure_rect(self, rect: QRect):
        """Grow the layer, with transparent pixels, to cover a document rect."""
        united = self.rect.united(rect)
        if united == self.rect:
            return
        grown = np.zeros((united.height(), united.width(), 4), np.uint8)
        grown[region_slices(self.rect, united.x(), united.y())] = self._pixels
        self.pixels = grown
        self.x, self.y = united.x(), united.y()

    def content_bounds(self):
        """Document rect of the layer's non-transparent pixels, or None."""
        bounds = mask_bounds(self._pixels[..., 3])
        return bounds.translated(self.x, self.y) if bounds else None


# ---------- document ----------
class Document(QObject):
    """An image being edited: its size, layers (bottom first), active layer,
    selection mask, colours and history."""
    pixels_changed = Signal(QRect)  # document rect, a null rect for everything
    layers_changed = Signal()  # layer list, order, properties or active layer
    selection_changed = Signal()
    colors_changed = Signal()
    size_changed = Signal()

    def __init__(self, width: int = 1920, height: int = 1080):
        super().__init__()
        self.width = width
        self.height = height
        self.layers = []
        self.active = None
        self.selection = None  # uint8 mask of the document's size, None for none
        self.last_selection = None
        self.fg = QColor(0, 0, 0)
        self.bg = QColor(255, 255, 255)
        self.path = None  # project file
        self.history = History(self)

    @property
    def rect(self) -> QRect:
        return QRect(0, 0, self.width, self.height)

    def reset(self, width: int, height: int, layers: list, label: str):
        """Replace the whole document, starting a new history."""
        self.width, self.height = width, height
        self.layers = list(layers)
        self.active = self.layers[-1] if self.layers else None
        self.selection = self.last_selection = None
        self.size_changed.emit()
        self.layers_changed.emit()
        self.selection_changed.emit()
        self.pixels_changed.emit(QRect())
        self.history.reset(label)

    def changed(self, rect: QRect = None):
        """Announce that pixels changed, in a document rect or everywhere."""
        self.pixels_changed.emit(rect or QRect())

    # layers
    def set_active(self, layer):
        if layer is not self.active:
            self.active = layer
            self.layers_changed.emit()

    def add_layer(self, layer: Layer, index: int = None):
        """Insert a layer above the active one (or at `index`) and select it."""
        if index is None:
            index = self.layers.index(self.active) + 1 if self.active in self.layers else len(self.layers)
        self.layers.insert(index, layer)
        self.active = layer
        self.layers_changed.emit()
        self.changed(layer.rect)

    def remove_layer(self, layer: Layer):
        index = self.layers.index(layer)
        self.layers.remove(layer)
        if self.active is layer:
            self.active = self.layers[max(0, index - 1)] if self.layers else None
        self.layers_changed.emit()
        self.changed(layer.rect)

    # selection
    def set_selection(self, mask, mode: str = 'replace'):
        """Set the selection from a document-sized mask, combined with the
        current one by mode. An empty result deselects."""
        mask = combine_masks(self.selection, mask, mode) if mask is not None else None
        if mask is not None and not mask.any():
            mask = None
        if mask is None and self.selection is not None:
            self.last_selection = self.selection
        self.selection = mask
        self.selection_changed.emit()

    def selection_bounds(self):
        return mask_bounds(self.selection) if self.selection is not None else None

    def selection_alpha(self, rect: QRect):
        """Selection coverage (0-1 floats) over a document rect, or None when
        nothing is selected. Outside the document counts as unselected."""
        if self.selection is None:
            return None
        alpha = np.zeros((rect.height(), rect.width()), np.float32)
        inside = rect.intersected(self.rect)
        if not inside.isEmpty():
            alpha[region_slices(inside, rect.x(), rect.y())] = \
                self.selection[region_slices(inside)] / np.float32(255)
        return alpha

    def layer_selection_alpha(self, layer: Layer):
        return self.selection_alpha(layer.rect)

    # colours
    def set_fg(self, color: QColor):
        self.fg = QColor(color)
        self.colors_changed.emit()

    def set_bg(self, color: QColor):
        self.bg = QColor(color)
        self.colors_changed.emit()

    def swap_colors(self):
        self.fg, self.bg = self.bg, self.fg
        self.colors_changed.emit()

    def reset_colors(self):
        self.fg, self.bg = QColor(0, 0, 0), QColor(255, 255, 255)
        self.colors_changed.emit()

    # rendering
    def paint_layers(self, painter: QPainter, layers=None):
        """Draw the visible layers with their opacity and blend mode."""
        for layer in self.layers if layers is None else layers:
            if not layer.visible or layer.opacity <= 0:
                continue
            painter.setOpacity(layer.opacity)
            painter.setCompositionMode(COMPOSITION_MODES[layer.blend_mode])
            pixels = layer.pixels
            painter.drawImage(QPoint(layer.x, layer.y), array_to_qimage(pixels))
        painter.setOpacity(1.0)
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)

    def composite(self, rect: QRect = None, background=Qt.transparent, layers=None) -> QImage:
        """Render the layers (all by default) over a background, cropped to a
        document rect."""
        rect = rect or self.rect
        image = QImage(rect.width(), rect.height(), QImage.Format_ARGB32_Premultiplied)
        image.fill(background)
        painter = QPainter(image)
        painter.translate(-rect.x(), -rect.y())
        self.paint_layers(painter, layers)
        painter.end()
        return image

    def composite_array(self, rect: QRect = None, background=Qt.transparent) -> np.ndarray:
        return qimage_to_array(self.composite(rect, background))

    def layer_on_canvas(self, layer: Layer) -> np.ndarray:
        """The layer's pixels placed on a transparent document-sized array."""
        out = np.zeros((self.height, self.width, 4), np.uint8)
        inside = layer.rect.intersected(self.rect)
        if not inside.isEmpty():
            out[region_slices(inside)] = layer.pixels[region_slices(inside, layer.x, layer.y)]
        return out

    # snapshots
    def snapshot(self) -> tuple:
        return (
            self.width, self.height, self.active, self.selection,
            tuple((layer, tuple(getattr(layer, p) for p in Layer.PROPS), layer.pixels)
                  for layer in self.layers),
        )

    def restore(self, snapshot: tuple):
        size = (self.width, self.height)
        self.width, self.height, self.active, self.selection, states = snapshot
        self.layers = []
        for layer, props, pixels in states:
            for prop, value in zip(Layer.PROPS, props):
                setattr(layer, prop, value)
            layer.pixels = pixels
            self.layers.append(layer)
        if size != (self.width, self.height):
            self.size_changed.emit()
        self.layers_changed.emit()
        self.selection_changed.emit()
        self.changed()


class History(QObject):
    """Document states, one per undoable step, as in Photoshop's History
    panel. Each state is a cheap snapshot sharing unchanged pixel arrays.
    Keeps the last HISTORY_LIMIT states within HISTORY_BYTES of pixels."""
    changed = Signal()

    def __init__(self, document: Document):
        super().__init__()
        self.document = document
        self.states = []  # [label, snapshot] pairs
        self.index = -1
        self.saved = None

    def reset(self, label: str):
        self.states = [[label, self.document.snapshot()]]
        self.index = 0
        self.saved = self.states[0]
        self.changed.emit()

    def push(self, label: str):
        """Record the document's current state as a new step."""
        del self.states[self.index + 1:]
        self.states.append([label, self.document.snapshot()])
        while len(self.states) > 1 and (len(self.states) > HISTORY_LIMIT or self._bytes() > HISTORY_BYTES):
            self.states.pop(0)
        self.index = len(self.states) - 1
        self.changed.emit()

    def _bytes(self) -> int:
        arrays = {}
        for _, (_, _, _, selection, states) in self.states:
            if selection is not None:
                arrays[id(selection)] = selection.nbytes
            for _, _, pixels in states:
                arrays[id(pixels)] = pixels.nbytes
        return sum(arrays.values())

    def jump(self, index: int):
        if 0 <= index < len(self.states) and index != self.index:
            self.index = index
            self.document.restore(self.states[index][1])
            self.changed.emit()

    def undo(self):
        self.jump(self.index - 1)

    def redo(self):
        self.jump(self.index + 1)

    @property
    def undo_label(self):
        return self.states[self.index][0] if self.index > 0 else None

    @property
    def redo_label(self):
        return self.states[self.index + 1][0] if self.index + 1 < len(self.states) else None

    def mark_saved(self):
        self.saved = self.states[self.index] if self.states else None

    @property
    def dirty(self) -> bool:
        return bool(self.states) and self.states[self.index] is not self.saved


def project_layer_dir(path: str) -> str:
    return f"{os.path.splitext(path)[0]}_layers"
