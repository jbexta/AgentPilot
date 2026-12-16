from plugins.studio.utils.image_ops import exposure
from plugins.studio.tools.image.dodge import Dodge
from utils.helpers import set_module_type


@set_module_type('Image_tools')
class Burn(Dodge):
    """Darkens the midtones brushed over."""
    display_name = 'Burn'
    icon = '◑'

    def filter(self, pixels):
        return exposure(pixels, -self.option('strength') / 100)
