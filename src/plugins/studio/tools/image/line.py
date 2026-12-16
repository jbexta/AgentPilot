from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter, QPainterPath, QPen

from plugins.studio.tools.image.base import snap_angle
from plugins.studio.tools.image.rectangle import Rectangle
from utils.helpers import set_module_type


@set_module_type('Image_tools')
class Line(Rectangle):
    """Drag to draw a line on a new layer. Shift snaps it to 45 degrees."""
    display_name = 'Line'
    icon = '╱'
    options = [
        {'key': 'width', 'text': 'Weight', 'type': 'int', 'default': 4, 'min': 1, 'max': 500, 'suffix': ' px'},
    ]

    def end_point(self):
        return snap_angle(self.start, self.end) if self.square else self.end

    def shape(self) -> QPainterPath:
        path = QPainterPath(self.start)
        path.lineTo(self.end_point())
        return path

    def draw_shape(self, painter: QPainter):
        painter.setPen(QPen(self.doc.fg, self.option('width'), Qt.SolidLine, Qt.RoundCap))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(self.shape())
