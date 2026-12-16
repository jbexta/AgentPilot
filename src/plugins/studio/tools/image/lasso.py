from PySide6.QtGui import QPainterPath, QPolygonF

from plugins.studio.gui_utils.image_document import paint_mask
from plugins.studio.tools.image.base import SelectionTool, draw_ants
from utils.helpers import set_module_type


@set_module_type('Image_tools')
class Lasso(SelectionTool):
    """Selects the freehand shape dragged, closed back to its start."""
    display_name = 'Lasso'
    icon = '➰'
    shortcut = 'L'

    def __init__(self, canvas):
        super().__init__(canvas)
        self.points = []
        self.mode = 'replace'

    def on_press(self, event):
        self.mode = self.selection_mode(event)
        self.points = [event.pos]

    def on_move(self, event):
        if self.points:
            self.points.append(event.pos)
            self.update_overlay()

    def on_release(self, event):
        if self.points:
            self.close()

    def close(self):
        points, self.points = self.points, []
        self.update_overlay()
        polygon = QPolygonF(points)
        bounds = polygon.boundingRect()
        if len(points) < 3 or bounds.width() < 1 or bounds.height() < 1:
            self.deselect_on_click(self.mode)
            return
        self.commit_selection(paint_mask(self.doc.width, self.doc.height, lambda p: p.drawPolygon(polygon)), self.mode)

    def finish(self, commit=True):
        if commit and self.points:
            self.close()
        self.points = []
        self.update_overlay()

    def draw_overlay(self, painter, scale):
        if len(self.points) > 1:
            path = QPainterPath(self.points[0])
            for point in self.points[1:]:
                path.lineTo(point)
            draw_ants(painter, path)
