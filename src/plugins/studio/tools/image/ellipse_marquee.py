from plugins.studio.tools.image.rect_marquee import RectMarquee
from utils.helpers import set_module_type


@set_module_type('Image_tools')
class EllipseMarquee(RectMarquee):
    display_name = 'Elliptical Marquee'
    icon = '◯'
    ellipse = True
