from plugins.studio.utils.image_ops import exposure
from plugins.studio.tools.image.blur import Blur
from utils.helpers import set_module_type


@set_module_type('Image_tools')
class Dodge(Blur):
    """Lightens the midtones brushed over."""
    display_name = 'Dodge'
    icon = '◐'
    shortcut = 'O'

    def filter(self, pixels):
        return exposure(pixels, self.option('strength') / 100)
