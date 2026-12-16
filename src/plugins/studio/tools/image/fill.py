import numpy as np

from plugins.studio.gui_utils.image_document import rgba
from plugins.studio.tools.image.base import CanvasTool
from plugins.studio.tools.image.magic_wand import REGION_OPTIONS, colour_region
from utils.helpers import set_module_type

OPACITY_OPTION = {'key': 'opacity', 'text': 'Opacity', 'type': 'int', 'default': 100, 'min': 1, 'max': 100, 'suffix': '%'}


@set_module_type('Image_tools')
class Fill(CanvasTool):
    """Paint bucket: fills the area of colour similar to the pixel clicked
    with the foreground colour, within the selection."""
    display_name = 'Paint Bucket'
    icon = '🪣'
    shortcut = 'G'
    options = [OPACITY_OPTION] + REGION_OPTIONS

    def on_press(self, event):
        if self.editable_layer() is None:
            return
        region = colour_region(self, event.pos)
        if region is not None:
            alpha = region.astype(np.float32) * (self.option('opacity') / 100)
            self.studio.paint_document(alpha, rgba(self.doc.fg), self.display_name)
