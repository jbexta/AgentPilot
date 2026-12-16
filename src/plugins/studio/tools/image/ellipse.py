from PySide6.QtGui import QPainterPath

from plugins.studio.tools.image.base import drag_rect
from plugins.studio.tools.image.rectangle import Rectangle
from utils.helpers import set_module_type


@set_module_type('Image_tools')
class Ellipse(Rectangle):
    display_name = 'Ellipse'
    icon = '⬭'

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        path.addEllipse(drag_rect(self.start, self.end, self.square, self.centred, snap=False))
        return path
