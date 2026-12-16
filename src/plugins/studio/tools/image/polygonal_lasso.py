import math

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainterPath

from plugins.studio.tools.image.base import draw_ants, snap_angle
from plugins.studio.tools.image.lasso import Lasso
from utils.helpers import set_module_type

CLOSE_DISTANCE = 8  # screen pixels


@set_module_type('Image_tools')
class PolygonalLasso(Lasso):
    """Clicks add corners. Clicking the first corner, double-clicking or
    Enter closes the shape, Backspace removes the last corner and Escape
    cancels. Shift snaps edges to 45 degrees."""
    display_name = 'Polygonal Lasso'
    icon = '⬠'

    def __init__(self, canvas):
        super().__init__(canvas)
        self.pointer = None

    @property
    def pending(self) -> bool:
        return bool(self.points)

    def corner(self, event):
        if self.points and event.shift:
            return snap_angle(self.points[-1], event.pos)
        return event.pos

    def on_press(self, event):
        if not self.points:
            self.mode = self.selection_mode(event)
            self.points = [event.pos]
            return
        first = self.points[0]
        if len(self.points) > 2 and math.hypot(event.pos.x() - first.x(),
                                               event.pos.y() - first.y()) * self.canvas.zoom < CLOSE_DISTANCE:
            self.close()
            return
        self.points.append(self.corner(event))
        self.update_overlay()

    def on_move(self, event):
        self.on_hover(event)

    def on_hover(self, event):
        if self.points:
            self.pointer = self.corner(event)
            self.update_overlay()

    def on_release(self, event):
        pass

    def on_double_click(self, event):
        if not self.points:
            return
        last = self.points[-1]
        if math.hypot(event.pos.x() - last.x(), event.pos.y() - last.y()) * self.canvas.zoom > 2:
            self.points.append(self.corner(event))
        self.close()

    def on_key(self, event) -> bool:
        if not self.points:
            return False
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.close()
        elif event.key() == Qt.Key_Escape:
            self.finish(commit=False)
        elif event.key() in (Qt.Key_Backspace, Qt.Key_Delete):
            self.points.pop()
            self.update_overlay()
        else:
            return False
        return True

    def draw_overlay(self, painter, scale):
        if not self.points:
            return
        path = QPainterPath(self.points[0])
        for point in self.points[1:] + ([self.pointer] if self.pointer else []):
            path.lineTo(point)
        draw_ants(painter, path)
