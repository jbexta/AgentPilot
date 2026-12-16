import os
import shutil
import subprocess
import tempfile
import wave

import numpy as np
from PIL import Image

from plugins.workflows.utils import media_export
from utils.media import get_ffmpeg_exe

P = 'Plugins/workflows/Utils/media_export'
RED, BLUE, GREEN = (255, 0, 0), (0, 0, 255), (0, 255, 0)


def _ffmpeg(*args):
    subprocess.run([get_ffmpeg_exe(), '-y', '-loglevel', 'error', *args],
                   capture_output=True, check=True)


def _probe(path):
    return subprocess.run([get_ffmpeg_exe(), '-hide_banner', '-i', path],
                          capture_output=True, text=True).stderr


def _wav(path):
    """``(sample rate, channels, samples as an int16 array)`` of a WAV."""
    with wave.open(path, 'rb') as wf:
        rate, channels = wf.getframerate(), wf.getnchannels()
        data = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
    return rate, channels, data.reshape(-1, channels)


def _peak(samples, start, end, rate=44100):
    return int(np.abs(samples[int(start * rate):int(end * rate)]).max())


def _image(path, color, size):
    Image.new('RGB', size, color).save(path)
    return path


def _clip(filepath, media_type='image', **kwargs):
    return {'filepath': filepath, 'media_type': media_type, 'start_frame': 0,
            'in_frame': 0, 'frame_count': 24, 'track_index': 0, **kwargs}


def _fixtures(tmp):
    paths = {name: os.path.join(tmp, name) for name in (
        'tone.wav', 'noise.wav', 'late.wav', 'blip.wav', 'av.mp4',
        'silent.mp4')}
    _ffmpeg('-f', 'lavfi', '-i', 'sine=frequency=440:duration=2',
            '-ac', '2', '-ar', '44100', paths['tone.wav'])
    _ffmpeg('-f', 'lavfi', '-i', 'anoisesrc=d=1.5:c=white:seed=7',
            '-ar', '16000', paths['noise.wav'])
    _ffmpeg('-i', paths['noise.wav'], '-af', 'adelay=250', paths['late.wav'])
    _ffmpeg('-f', 'lavfi', '-i', 'sine=duration=0.05', paths['blip.wav'])
    video = ['-f', 'lavfi', '-i', 'testsrc=duration=1:size=32x24:rate=24']
    _ffmpeg(*video, '-f', 'lavfi', '-i', 'sine=duration=1', '-shortest',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac',
            paths['av.mp4'])
    _ffmpeg(*video, '-c:v', 'libx264', '-pix_fmt', 'yuv420p',
            paths['silent.mp4'])
    paths['red.png'] = _image(os.path.join(tmp, 'red.png'), RED, (16, 8))
    paths['blue.png'] = _image(os.path.join(tmp, 'blue.png'), BLUE, (4, 4))
    paths['green.png'] = _image(os.path.join(tmp, 'green.png'), GREEN,
                                (32, 24))
    return paths


def _pixels(path):
    return np.array(Image.open(path).convert('RGB'))


def test_media_export(main, ui):
    tmp = tempfile.mkdtemp()
    out = os.path.join(tmp, 'out')
    os.mkdir(out)
    try:
        f = _fixtures(tmp)

        with ui.feature(f'{P}/build_audio_clip_infos()'):
            clips = [
                _clip(f['tone.wav'], 'audio', start_frame=24, in_frame=12,
                      frame_count=48, track_index=1, volume=50),
                _clip(f['av.mp4'], 'video'),
                _clip(f['tone.wav'], 'audio', track_index=5, volume=70),
                _clip(f['silent.mp4'], 'video'),
                _clip(f['tone.wav'], 'audio', is_disabled=True),
                _clip(f['red.png'], 'image'),
                _clip(os.path.join(tmp, 'gone.wav'), 'audio'),
                _clip(None, 'audio'),
            ]
            infos = media_export.build_audio_clip_infos(
                clips, [{'volume': 200}, {'volume': 80}], 24)
            assert infos == [
                {'filepath': f['tone.wav'], 'start_time': 1.0,
                 'in_point': 0.5, 'duration': 2.0, 'volume': 40.0},
                {'filepath': f['av.mp4'], 'start_time': 0.0, 'in_point': 0.0,
                 'duration': 1.0, 'volume': 200.0},
                {'filepath': f['tone.wav'], 'start_time': 0.0,
                 'in_point': 0.0, 'duration': 1.0, 'volume': 70.0},
            ], infos
            assert media_export.build_audio_clip_infos([], [], 24) == []

        with ui.feature(f'{P}/render_timeline_audio()'):
            path = os.path.join(out, 'mix.wav')
            tone = {'filepath': f['tone.wav'], 'start_time': 0.25,
                    'in_point': 0.0, 'duration': 1.0, 'volume': 100}
            media_export.render_timeline_audio([tone], 0, 1, 24, path)
            rate, channels, samples = _wav(path)
            assert (rate, channels) == (44100, 2), (rate, channels)
            assert abs(len(samples) / rate - 1.0) < 0.05, len(samples)
            assert _peak(samples, 0, 0.2) < 50, "The clip wasn't delayed"
            loud = _peak(samples, 0.3, 0.9)
            assert loud > 1000, loud

            media_export.render_timeline_audio(
                [{**tone, 'volume': 50}], 0, 1, 24, path)
            ratio = _peak(_wav(path)[2], 0.3, 0.9) / loud
            assert 0.4 < ratio < 0.6, f"Half volume gave {ratio:.2f}x"

            for clips in ([{**tone, 'start_time': 5}],
                          [{**tone, 'filepath': os.path.join(tmp, 'x.wav')}],
                          []):
                media_export.render_timeline_audio(clips, 0, 0.5, 24, path)
                rate, channels, samples = _wav(path)
                assert (rate, channels) == (44100, 2), (rate, channels)
                assert abs(len(samples) / rate - 0.5) < 0.05, len(samples)
                assert not samples.any(), "Silence wasn't silent"

        with ui.feature(f'{P}/extract_clip_media()'):
            copy = os.path.join(out, 'copy.png')
            media_export.extract_clip_media(f['red.png'], 3, 1, 'image', copy)
            with open(copy, 'rb') as a, open(f['red.png'], 'rb') as b:
                assert a.read() == b.read(), "The image wasn't copied"
            part = os.path.join(out, 'part.wav')
            media_export.extract_clip_media(f['tone.wav'], 0.5, 0.5, 'audio',
                                            part)
            rate, channels, samples = _wav(part)
            assert (rate, channels) == (44100, 2)
            assert abs(len(samples) / rate - 0.5) < 0.02, len(samples)
            cut = os.path.join(out, 'cut.mp4')
            media_export.extract_clip_media(f['av.mp4'], 0, 0.5, 'video', cut)
            probe = _probe(cut)
            assert 'Video:' in probe and 'Audio:' in probe, probe

        with ui.feature(f'{P}/compute_audio_offset()'):
            offset = media_export.compute_audio_offset(
                f['noise.wav'], f['late.wav'])
            assert abs(offset - 0.25) < 0.01, (
                f"A generated audio 0.25s late gave an offset of {offset}")
            assert media_export.compute_audio_offset(
                f['noise.wav'], f['noise.wav']) == 0.0
            assert media_export.compute_audio_offset(
                f['noise.wav'], f['blip.wav']) == 0.0, "A too short clip"
            assert media_export.compute_audio_offset(
                f['noise.wav'], os.path.join(tmp, 'gone.wav')) == 0.0

        with ui.feature(f'{P}/render_timeline_frame()'):
            path = os.path.join(out, 'frame.png')
            clips = [
                _clip(f['blue.png'], track_index=1, pos_x=6, pos_y=3),
                _clip(f['red.png'], pos_x=4, pos_y=2),
                _clip(f['green.png'], is_disabled=True),
                _clip(f['green.png'], start_frame=30),
                _clip(f['tone.wav'], 'audio'),
                _clip(os.path.join(tmp, 'gone.png')),
            ]
            media_export.render_timeline_frame(clips, 5, 24, 32, 24, path)
            px = _pixels(path)
            assert px.shape == (24, 32, 3), px.shape
            assert tuple(px[3, 5]) == RED, px[3, 5]
            assert tuple(px[4, 7]) == BLUE, "The higher track isn't on top"
            assert tuple(px[0, 0]) == (0, 0, 0), px[0, 0]
            assert not (px == GREEN).all(axis=2).any(), (
                "A disabled or inactive clip was drawn")

            media_export.render_timeline_frame(
                [_clip(f['red.png'], scale=0.5)], 0, 24, 32, 24, path)
            px = _pixels(path)
            assert tuple(px[3, 7]) == RED and tuple(px[3, 9]) == (0, 0, 0), (
                "The clip wasn't scaled")
            media_export.render_timeline_frame(
                [_clip(f['red.png'], rotation=90)], 0, 24, 32, 24, path)
            px = _pixels(path)
            assert tuple(px[15, 7]) == RED and tuple(px[1, 9]) == (0, 0, 0), (
                "The clip wasn't rotated")
            media_export.render_timeline_frame(
                [_clip(f['silent.mp4'], 'video', start_frame=2, in_frame=6)],
                12, 24, 32, 24, path)
            assert _pixels(path).any(), "No video frame was drawn"

        with ui.feature(f'{P}/render_timeline_video()'):
            path = os.path.join(out, 'render.mp4')
            clips = [_clip(f['red.png'], pos_x=4, pos_y=2)]
            progress = []

            def on_progress(done, total):
                progress.append((done, total))
                return True

            media_export.render_timeline_video(
                clips, 0, 6, 24, 32, 24, path, audio_path=f['tone.wav'],
                progress_callback=on_progress)
            probe = _probe(path)
            assert 'Video:' in probe and '32x24' in probe, probe
            assert 'Audio:' in probe, "The audio wasn't muxed in"
            assert progress == [(i, 6) for i in range(1, 7)], progress

            media_export.render_timeline_video(clips, 0, 6, 24, 32, 24, path)
            assert 'Audio:' not in _probe(path), "Audio was added"

            progress.clear()
            media_export.render_timeline_video(
                clips, 0, 6, 24, 32, 24, path,
                progress_callback=lambda done, total: (
                    progress.append(done) or done < 2))
            assert progress == [1, 2], "Cancelling didn't stop the render"
            assert os.path.getsize(path) > 0

            try:
                media_export.render_timeline_video(
                    clips, 0, 2, 24, 32, 24, path, vcodec='zz-no-codec')
            except RuntimeError as e:
                assert 'ffmpeg exited with code' in str(e), str(e)
            else:
                raise AssertionError("An ffmpeg error didn't raise")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
