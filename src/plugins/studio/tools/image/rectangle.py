from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter, QPainterPath, QPen

from plugins.studio.gui_utils.image_document import Layer, qimage_to_array
from plugins.studio.tools.image.base import CanvasTool, drag_rect
from utils.helpers import set_module_type


@set_module_type('Image_tools')
class Rectangle(CanvasTool):
    """Drag to draw a shape in the foreground colour on a new layer. Shift
    keeps it square and Alt draws it from the centre."""
    display_name = 'Rectangle'
    icon = '▭'
    shortcut = 'U'
    options = [
        {'key': 'style', 'text': 'Style', 'type': 'choice', 'choices': ['Fill', 'Stroke'], 'default': 'Fill'},
        {'key': 'width', 'text': 'Stroke', 'type': 'int', 'default': 4, 'min': 1, 'max': 500, 'suffix': ' px'},
    ]

    def __init__(self, canvas):
        super().__init__(canvas)
        self.start = None
        self.end = None
        self.square = False
        self.centred = False

    def on_press(self, event):
        self.start = self.end = event.pos
        self.square = self.centred = False

    def on_move(self, event):
        if self.start is not None:
            self.end = event.pos
            self.square, self.centred = event.shift, event.alt
            self.update_overlay()

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        path.addRect(drag_rect(self.start, self.end, self.square, self.centred, snap=False))
        return path

    def draw_shape(self, painter: QPainter):
        color = self.doc.fg
        if self.option('style') == 'Stroke':
            painter.setPen(QPen(color, self.option('width'), Qt.SolidLine, Qt.SquareCap, Qt.MiterJoin))
            painter.setBrush(Qt.NoBrush)
        else:
            painter.setPen(Qt.NoPen)
            painter.setBrush(color)
        painter.drawPath(self.shape())

    def on_release(self, event):
        if self.start is None:
            return
        bounds = self.shape().boundingRect()
        if bounds.width() < 1 and bounds.height() < 1:
            self.start = None
            return
        doc = self.doc
        image = QImage(doc.width, doc.height, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing)
        self.draw_shape(painter)
        painter.end()
        self.start = None
        self.update_overlay()
        doc.add_layer(Layer(self.studio.unique_layer_name(self.display_name), qimage_to_array(image)))
        doc.history.push(f'{self.display_name} Tool')

    def finish(self, commit=True):
        if self.start is not None:
            self.start = None
            self.update_overlay()

    def draw_overlay(self, painter, scale):
        if self.start is not None:
            painter.setRenderHint(QPainter.Antialiasing)
            self.draw_shape(painter)
