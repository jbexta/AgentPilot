import numpy as np

from plugins.studio.tools.image.base import SELECTION_MODES, SelectionTool
from plugins.studio.utils.image_ops import flood_region, similar_mask
from utils.helpers import set_module_type

REGION_OPTIONS = [
    {'key': 'tolerance', 'text': 'Tolerance', 'type': 'int', 'default': 32, 'min': 0, 'max': 255},
    {'key': 'contiguous', 'text': 'Contiguous', 'type': 'bool', 'default': True},
    {'key': 'sample_all', 'text': 'Sample all layers', 'type': 'bool', 'default': False},
]


def colour_region(tool, pos):
    """The document mask of pixels similar to the one at `pos`, by the
    tool's tolerance, contiguous and sample options. None outside."""
    doc = tool.doc
    if not tool.inside_doc(pos):
        return None
    if tool.option('sample_all'):
        pixels = doc.composite_array()
    elif doc.active is not None:
        pixels = doc.layer_on_canvas(doc.active)
    else:
        return None
    x, y = int(pos.x()), int(pos.y())
    similar = similar_mask(pixels, pixels[y, x], tool.option('tolerance'))
    return flood_region(similar, x, y) if tool.option('contiguous') else similar


@set_module_type('Image_tools')
class MagicWand(SelectionTool):
    """Selects the area of colour similar to the pixel clicked."""
    display_name = 'Magic Wand'
    icon = '✨'
    shortcut = 'W'
    options = [
        {'key': 'mode', 'text': 'Mode', 'type': 'choice', 'choices': SELECTION_MODES, 'default': 'New'},
    ] + REGION_OPTIONS

    def on_press(self, event):
        region = colour_region(self, event.pos)
        if region is None:
            return
        self.studio.set_selection(region.astype(np.uint8) * 255, self.selection_mode(event), self.display_name)
