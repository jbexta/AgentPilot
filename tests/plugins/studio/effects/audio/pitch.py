import numpy as np
from moviepy.audio.AudioClip import AudioArrayClip

from plugins.studio.effects.audio.pitch import Pitch


def test_pitch(main, ui):
    with ui.feature('Plugins/studio/Effects/Pitch'):
        clip = AudioArrayClip(np.zeros((44100, 2)), fps=44100)
        assert Pitch.apply(clip).fps == int(44100 * 2 ** (2 / 12)), \
            "The default shift isn't 2 semitones"
        assert Pitch.apply(clip, semitones=12).fps == 88200, \
            "An octave up didn't double the rate"
        assert Pitch.apply(clip, semitones=-12).fps == 22050
