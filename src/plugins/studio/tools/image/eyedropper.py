from PySide6.QtCore import Qt

from plugins.studio.tools.image.base import CanvasTool, sample_color
from utils.helpers import set_module_type

SAMPLE_SIZES = {'Point Sample': 1, '3 by 3 Average': 3, '5 by 5 Average': 5}


@set_module_type('Image_tools')
class Eyedropper(CanvasTool):
    """Click or drag to pick the foreground colour, with Alt for the
    background colour. Clicks outside the document are ignored."""
    display_name = 'Eyedropper'
    icon = '💉'
    shortcut = 'I'
    cursor = Qt.PointingHandCursor
    options = [
        {'key': 'sample_size', 'text': 'Sample Size', 'type': 'choice',
         'choices': list(SAMPLE_SIZES), 'default': 'Point Sample'},
        {'key': 'sample', 'text': 'Sample', 'type': 'choice',
         'choices': ['All Layers', 'Current Layer'], 'default': 'All Layers'},
    ]

    def __init__(self, canvas):
        super().__init__(canvas)
        self.picking = False

    def on_press(self, event):
        self.picking = True
        self.pick(event)

    def on_move(self, event):
        if self.picking:
            self.pick(event)

    def on_release(self, event):
        self.picking = False

    def pick(self, event):
        color = sample_color(self.doc, event.pos, SAMPLE_SIZES[self.option('sample_size')],
                             self.option('sample') == 'All Layers')
        if color is None:
            return
        color.setAlpha(255)
        if event.alt:
            self.doc.set_bg(color)
        else:
            self.doc.set_fg(color)
