from plugins.studio.utils.image_ops import unsharp_mask
from plugins.studio.tools.image.blur import Blur
from utils.helpers import set_module_type


@set_module_type('Image_tools')
class Sharpen(Blur):
    display_name = 'Sharpen'
    icon = '△'

    def filter(self, pixels):
        return unsharp_mask(pixels, amount=self.option('strength') * 3, radius=2, threshold=0)
