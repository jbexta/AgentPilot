import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPen

from plugins.studio.tools.image.base import CanvasTool, drag_rect
from utils.helpers import set_module_type

RATIOS = {'Free': None, 'Original': 0, '1:1': 1, '4:3': 4 / 3, '3:2': 3 / 2, '16:9': 16 / 9,
          '3:4': 3 / 4, '2:3': 2 / 3, '9:16': 9 / 16}
HANDLES = [(hx, hy) for hy in (-1, 0, 1) for hx in (-1, 0, 1) if hx or hy]
HANDLE_SIZE = 8  # screen pixels
CURSORS = {(-1, -1): Qt.SizeFDiagCursor, (1, 1): Qt.SizeFDiagCursor, (1, -1): Qt.SizeBDiagCursor,
           (-1, 1): Qt.SizeBDiagCursor, (-1, 0): Qt.SizeHorCursor, (1, 0): Qt.SizeHorCursor,
           (0, -1): Qt.SizeVerCursor, (0, 1): Qt.SizeVerCursor}


def handle_point(rect: QRectF, handle) -> QPointF:
    center = rect.center()
    return QPointF(center.x() + handle[0] * rect.width() / 2, center.y() + handle[1] * rect.height() / 2)


@set_module_type('Image_tools')
class Crop(CanvasTool):
    """A crop box around the document, resized by its handles, moved by
    dragging inside it or redrawn by dragging outside it. Enter or the tick
    crops, Escape or the cross cancels."""
    display_name = 'Crop'
    icon = '⛶'
    shortcut = 'C'
    options = [
        {'key': 'ratio', 'text': 'Ratio', 'type': 'choice', 'choices': list(RATIOS), 'default': 'Free'},
        {'key': 'delete_cropped', 'text': 'Delete cropped pixels', 'type': 'bool', 'default': True},
    ]

    def __init__(self, canvas):
        super().__init__(canvas)
        self.rect = None  # None while the box is the whole document
        self.drag = None

    @property
    def box(self) -> QRectF:
        return QRectF(self.rect) if self.rect is not None else QRectF(self.doc.rect)

    @property
    def pending(self) -> bool:
        return self.rect is not None and self.rect != QRectF(self.doc.rect)

    def ratio(self):
        ratio = RATIOS[self.option('ratio')]
        return self.doc.width / self.doc.height if ratio == 0 else ratio

    def on_activate(self):
        self.update_overlay()

    def on_deactivate(self):
        self.finish(commit=False)

    def on_option_changed(self, key):
        if key == 'ratio' and self.ratio():
            box, ratio = self.box, self.ratio()
            width = min(box.width(), box.height() * ratio)
            self.set_rect(QRectF(0, 0, width, width / ratio), center=box.center())

    def set_rect(self, rect: QRectF, center: QPointF = None):
        if center is not None:
            rect.moveCenter(center)
        self.rect = QRectF(round(rect.x()), round(rect.y()), round(rect.width()), round(rect.height()))
        self.update_overlay()

    def handle_at(self, pos: QPointF):
        reach = HANDLE_SIZE / self.canvas.zoom
        for handle in HANDLES:
            point = handle_point(self.box, handle)
            if abs(point.x() - pos.x()) <= reach and abs(point.y() - pos.y()) <= reach:
                return handle
        return None

    def on_hover(self, event):
        handle = self.handle_at(event.pos)
        cursor = CURSORS[handle] if handle else Qt.SizeAllCursor if self.box.contains(event.pos) else Qt.CrossCursor
        self.canvas.viewport().setCursor(cursor)

    def on_press(self, event):
        handle = self.handle_at(event.pos)
        if handle:
            self.drag = ('handle', handle, event.pos, self.box)
        elif self.box.contains(event.pos):
            self.drag = ('move', None, event.pos, self.box)
        else:
            self.drag = ('new', None, event.pos, self.box)

    def on_move(self, event):
        if self.drag is None:
            return
        kind, handle, start, rect = self.drag
        if kind == 'move':
            self.set_rect(rect.translated(event.pos - start))
        elif kind == 'new':
            self.set_rect(self.fit_ratio(drag_rect(start, event.pos), start))
        else:
            self.set_rect(self.resize(rect, handle, event.pos))

    def fit_ratio(self, rect: QRectF, anchor: QPointF) -> QRectF:
        ratio = self.ratio()
        if not ratio or rect.isEmpty():
            return rect
        height = rect.width() / ratio
        top = anchor.y() if rect.top() >= anchor.y() else anchor.y() - height
        return QRectF(rect.left(), top, rect.width(), height)

    def resize(self, rect: QRectF, handle, pos: QPointF) -> QRectF:
        hx, hy = handle
        left, top, right, bottom = rect.left(), rect.top(), rect.right(), rect.bottom()
        if hx < 0:
            left = pos.x()
        elif hx > 0:
            right = pos.x()
        if hy < 0:
            top = pos.y()
        elif hy > 0:
            bottom = pos.y()
        ratio = self.ratio()
        if ratio:
            width, height = right - left, bottom - top
            if hx and hy:
                height = math.copysign(abs(width) / ratio, height)
                if hy < 0:
                    top = bottom - height
                else:
                    bottom = top + height
            elif hx:
                middle, half = (top + bottom) / 2, abs(width) / ratio / 2
                top, bottom = middle - half, middle + half
            else:
                middle, half = (left + right) / 2, abs(height) * ratio / 2
                left, right = middle - half, middle + half
        return QRectF(QPointF(left, top), QPointF(right, bottom)).normalized()

    def on_release(self, event):
        if self.drag is not None and self.rect is not None and (self.rect.width() < 1 or self.rect.height() < 1):
            self.rect = self.drag[3]
        self.drag = None
        self.update_overlay()

    def on_key(self, event) -> bool:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.finish(commit=True)
        elif event.key() == Qt.Key_Escape and self.rect is not None:
            self.finish(commit=False)
        else:
            return False
        return True

    def finish(self, commit=True):
        rect, self.rect, self.drag = self.rect, None, None
        if commit and rect is not None and rect != QRectF(self.doc.rect):
            self.studio.crop(rect.toRect(), self.option('delete_cropped'))
        self.update_overlay()

    def option_buttons(self):
        return [('✓', 'Commit crop (Enter)', lambda: self.finish(commit=True)),
                ('✗', 'Cancel crop (Esc)', lambda: self.finish(commit=False))]

    def draw_overlay(self, painter, scale):
        box = self.box
        outside = QPainterPath()
        outside.addRect(box.adjusted(-1e5, -1e5, 1e5, 1e5))
        inside = QPainterPath()
        inside.addRect(box)
        painter.fillPath(outside.subtracted(inside), QColor(0, 0, 0, 110))

        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 140), 0))
        for third in (1, 2):
            x = box.left() + box.width() * third / 3
            y = box.top() + box.height() * third / 3
            painter.drawLine(QPointF(x, box.top()), QPointF(x, box.bottom()))
            painter.drawLine(QPointF(box.left(), y), QPointF(box.right(), y))
        painter.setPen(QPen(QColor(255, 255, 255), 0))
        painter.drawRect(box)

        size = HANDLE_SIZE / scale
        painter.setPen(QPen(QColor(0, 0, 0), 0))
        painter.setBrush(QColor(255, 255, 255))
        for handle in HANDLES:
            point = handle_point(box, handle)
            painter.drawRect(QRectF(point.x() - size / 2, point.y() - size / 2, size, size))
