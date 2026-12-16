from plugins.studio.utils.image_ops import gaussian_blur, mix
from plugins.studio.tools.image.brush import Brush, PRESSURE_OPTIONS, SIZE_OPTIONS
from utils.helpers import set_module_type


@set_module_type('Image_tools')
class Blur(Brush):
    """Brushes a filtered copy of the layer onto it. The filter is worked
    out once per stroke, at the strength set."""
    display_name = 'Blur'
    icon = '💧'
    shortcut = 'R'
    options = SIZE_OPTIONS + [
        {'key': 'strength', 'text': 'Strength', 'type': 'int', 'default': 50, 'min': 1, 'max': 100, 'suffix': '%'},
    ] + PRESSURE_OPTIONS

    def __init__(self, canvas):
        super().__init__(canvas)
        self.filtered = None

    def alt_click(self, event) -> bool:
        return False

    def filter(self, pixels):
        return gaussian_blur(pixels, self.option('strength') / 100 * 6)

    def begin(self, layer, event) -> bool:
        self.filtered = None
        return True

    def flow(self) -> float:
        return 1.0

    def stroke_opacity(self) -> int:
        return 100

    def apply(self, base, alpha, rows, cols):
        if self.filtered is None:
            self.filtered = self.filter(self.base)
        return mix(base, self.filtered[rows, cols], alpha)

    def on_release(self, event):
        self.filtered = None
        super().on_release(event)
