from plugins.studio.utils.image_ops import erase
from plugins.studio.tools.image.brush import Brush
from utils.helpers import set_module_type


@set_module_type('Image_tools')
class Eraser(Brush):
    display_name = 'Eraser'
    icon = '⌫'
    shortcut = 'E'

    def alt_click(self, event) -> bool:
        return False

    def apply(self, base, alpha, rows, cols):
        return erase(base, alpha)
