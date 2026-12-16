import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF, QTransform

from plugins.studio.gui_utils.image_document import (
    array_to_qimage, mask_bounds, qimage_to_array, region_slices)
from plugins.studio.utils.image_ops import erase
from plugins.studio.tools.image.base import CanvasTool
from plugins.studio.tools.image.crop import CURSORS, HANDLE_SIZE, HANDLES
from utils.helpers import set_module_type

ROTATE_REACH = 30  # screen pixels outside the box that rotate


def rotated(x: float, y: float, degrees: float) -> QPointF:
    a = math.radians(degrees)
    return QPointF(x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a))


@set_module_type('Image_tools')
class Transform(CanvasTool):
    """
    Free Transform of the active layer, or of the selected pixels of it.
    Handles scale (Shift keeps the proportions at corners), dragging inside
    moves and dragging outside rotates (Shift snaps to 15 degrees). Enter or
    the tick applies it, Escape or the cross cancels it. Started from the
    Edit menu, it hands back to the previous tool when done.
    """
    display_name = 'Free Transform'
    hides_selection = True

    def __init__(self, canvas):
        super().__init__(canvas)
        self.layer = None
        self.drag = None
        self.render_timer = QTimer(canvas, singleShot=True, interval=0)
        self.render_timer.timeout.connect(self.render)

    @property
    def pending(self) -> bool:
        return self.layer is not None

    def on_activate(self):
        if not self.begin():
            self.studio.end_transform()

    def begin(self) -> bool:
        layer = self.editable_layer()
        if layer is None:
            return False
        doc = self.doc
        layer.ensure_rect(doc.rect)
        alpha = doc.layer_selection_alpha(layer)
        content = layer.pixels.copy()
        if alpha is None:
            self.remainder = np.zeros_like(content)
        else:
            content[..., 3] = (content[..., 3] * alpha + 0.5).astype(np.uint8)
            self.remainder = erase(layer.pixels, alpha)
        bounds = mask_bounds(content[..., 3])
        if bounds is None:
            self.studio.show_status('Nothing to transform')
            return False
        self.source = np.ascontiguousarray(content[region_slices(bounds)])
        self.source_rect = QRectF(bounds.translated(layer.x, layer.y))
        self.mask = doc.selection
        self.layer = layer
        self.scale_x = self.scale_y = 1.0
        self.angle = 0.0
        self.center = self.source_rect.center()
        self.render()
        return True

    def transform(self) -> QTransform:
        """Maps the content's original position to its transformed one."""
        origin = self.source_rect.center()
        t = QTransform()
        t.translate(self.center.x(), self.center.y())
        t.rotate(self.angle)
        t.scale(self.scale_x, self.scale_y)
        t.translate(-origin.x(), -origin.y())
        return t

    def handle_point(self, handle) -> QPointF:
        rect = self.source_rect
        local = QPointF(rect.center().x() + handle[0] * rect.width() / 2,
                        rect.center().y() + handle[1] * rect.height() / 2)
        return self.transform().map(local)

    def polygon(self) -> QPolygonF:
        return self.transform().map(QPolygonF(self.source_rect))

    def hit(self, pos: QPointF):
        reach = HANDLE_SIZE / self.canvas.zoom
        for handle in HANDLES:
            point = self.handle_point(handle)
            if abs(point.x() - pos.x()) <= reach and abs(point.y() - pos.y()) <= reach:
                return 'scale', handle
        if self.polygon().containsPoint(pos, Qt.OddEvenFill):
            return 'move', None
        return 'rotate', None

    def on_hover(self, event):
        if self.layer is None:
            return
        kind, handle = self.hit(event.pos)
        cursor = {'move': Qt.SizeAllCursor, 'rotate': Qt.CrossCursor}.get(kind) or CURSORS[handle]
        self.canvas.viewport().setCursor(cursor)

    def on_press(self, event):
        if self.layer is None:
            return
        kind, handle = self.hit(event.pos)
        anchor = self.handle_point((-handle[0], -handle[1])) if handle else None
        start_angle = math.degrees(math.atan2(event.pos.y() - self.center.y(), event.pos.x() - self.center.x()))
        self.drag = (kind, handle, anchor, event.pos, QPointF(self.center), self.angle, start_angle,
                     (self.scale_x, self.scale_y))

    def on_move(self, event):
        if self.drag is None:
            return
        kind, handle, anchor, start, center, angle, start_angle, scales = self.drag
        pos = event.pos
        if kind == 'move':
            self.center = center + (pos - start)
        elif kind == 'rotate':
            pointer = math.degrees(math.atan2(pos.y() - self.center.y(), pos.x() - self.center.x()))
            self.angle = angle + pointer - start_angle
            if event.shift:
                self.angle = round(self.angle / 15) * 15
        else:
            self.scale(handle, anchor, pos, scales, event.shift)
        self.render_timer.start()
        self.update_overlay()

    def scale(self, handle, anchor: QPointF, pos: QPointF, scales, proportional: bool):
        hx, hy = handle
        width, height = self.source_rect.width(), self.source_rect.height()
        local = rotated(pos.x() - anchor.x(), pos.y() - anchor.y(), -self.angle)
        scale_x = local.x() / (hx * width) if hx else self.scale_x
        scale_y = local.y() / (hy * height) if hy else self.scale_y
        if proportional and hx and hy:
            ratio = scales[1] / scales[0]
            if abs(scale_x * ratio) > abs(scale_y):
                scale_y = math.copysign(abs(scale_x * ratio), scale_y)
            else:
                scale_x = math.copysign(abs(scale_y / ratio), scale_x)
        self.scale_x = scale_x if abs(scale_x) > 1e-3 else 1e-3
        self.scale_y = scale_y if abs(scale_y) > 1e-3 else 1e-3
        offset = rotated(hx * width * self.scale_x / 2, hy * height * self.scale_y / 2, self.angle)
        self.center = anchor + offset

    def on_release(self, event):
        self.drag = None

    def render(self):
        layer = self.layer
        if layer is None:
            return
        image = QImage(layer.width, layer.height, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        painter.drawImage(0, 0, array_to_qimage(self.remainder))
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.translate(-layer.x, -layer.y)
        painter.setTransform(self.transform(), True)
        painter.drawImage(self.source_rect.topLeft(), array_to_qimage(self.source))
        painter.end()
        layer.pixels = qimage_to_array(image)
        self.doc.changed(layer.rect)

    def transformed_mask(self):
        doc = self.doc
        white = np.full((doc.height, doc.width, 4), 255, np.uint8)
        white[..., 3] = self.mask
        image = QImage(doc.width, doc.height, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.setTransform(self.transform())
        painter.drawImage(0, 0, array_to_qimage(white))
        painter.end()
        return qimage_to_array(image)[..., 3].copy()

    def on_key(self, event) -> bool:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.finish(commit=True)
        elif event.key() == Qt.Key_Escape:
            self.finish(commit=False)
        else:
            return False
        return True

    def finish(self, commit=True):
        if self.layer is None:
            return
        self.render_timer.stop()
        doc = self.doc
        changed = (self.scale_x, self.scale_y, self.angle) != (1.0, 1.0, 0.0) \
            or self.center != self.source_rect.center()
        if commit and changed:
            self.render()
            if self.mask is not None:
                doc.set_selection(self.transformed_mask())
            self.layer = None
            doc.history.push(self.display_name)
        else:
            self.layer = None
            doc.restore(doc.history.states[doc.history.index][1])
        self.drag = self.source = self.remainder = self.mask = None
        self.update_overlay()
        self.studio.end_transform()

    def option_buttons(self):
        return [('✓', 'Apply transform (Enter)', lambda: self.finish(commit=True)),
                ('✗', 'Cancel transform (Esc)', lambda: self.finish(commit=False))]

    def draw_overlay(self, painter, scale):
        if self.layer is None:
            return
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255), 0))
        painter.drawPolygon(self.polygon())
        pen = QPen(QColor(0, 0, 0), 0, Qt.DashLine)
        painter.setPen(pen)
        painter.drawPolygon(self.polygon())
        size = HANDLE_SIZE / scale
        painter.setPen(QPen(QColor(0, 0, 0), 0))
        painter.setBrush(QColor(255, 255, 255))
        for handle in HANDLES:
            point = self.handle_point(handle)
            painter.drawRect(QRectF(point.x() - size / 2, point.y() - size / 2, size, size))
        painter.drawEllipse(self.center, size / 2, size / 2)
