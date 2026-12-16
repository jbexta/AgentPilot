import numpy as np
from moviepy import ImageClip

from plugins.studio.effects.image.greyscale import Greyscale


def test_greyscale(main, ui):
    with ui.feature('Plugins/studio/Effects/Greyscale'):
        frame = np.zeros((4, 6, 3), dtype='uint8')
        frame[:, :3] = (255, 0, 0)
        frame[:, 3:] = (30, 60, 90)
        result = Greyscale.apply(ImageClip(frame, duration=1))
        out = result.get_frame(0)
        assert out.shape == (4, 6, 3) and out.dtype == np.uint8
        assert (out[:, :3] == 85).all(), "Red isn't its grey average"
        assert (out[:, 3:] == 60).all(), "The colour isn't its grey average"
