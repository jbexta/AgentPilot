import contextlib
import importlib.util
import io
import math
import os
import shutil
import tempfile
from types import SimpleNamespace

from plugins.voice_training.managers import voice_training as vt

P = 'Plugins/voice_training/Worker'


def _worker():
    """A fresh copy of the worker script, which runs outside the app."""
    spec = importlib.util.spec_from_file_location(
        '_ap_voice_worker', os.path.join(vt.WORKER_DIR, 'worker.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _seg(start, end, text='Hi', logprob=-0.1):
    return SimpleNamespace(start=start, end=end, text=text,
                           avg_logprob=logprob)


def test_build_clips(main, ui):
    w = _worker()

    with ui.feature(f'{P}/build clips'):
        clips = w.build_clips([_seg(0, 2, ' One '), _seg(3, 5, 'Two')], [],
                              15)
        assert [(c['speaker'], c['text'], c['start'], c['end'])
                for c in clips] == [('SPEAKER_00', 'One', 0, 2),
                                    ('SPEAKER_00', 'Two', 3, 5)], clips
        assert math.isclose(clips[0]['confidence'], math.exp(-0.1))

        dropped = w.build_clips([_seg(0, 1, '   '), _seg(1, 20, 'Too long')],
                                [], 15)
        assert dropped == [], "Empty or too long segments were kept"

        turns = [(0, 10, 'A'), (10, 20, 'B'), (30, 40, 'C')]
        clips = w.build_clips([
            _seg(0, 2, 'a1', -0.1),
            _seg(2.3, 4, 'a2', -0.5),    # close, same speaker: merged
            _seg(5, 6, 'a3'),            # gap of 1 second: new clip
            _seg(9, 11, 'crosstalk'),    # half A, half B: dropped
            _seg(12, 13, 'b1'),
            _seg(13.2, 14, 'b2'),        # merged with b1
            _seg(22, 24, 'nobody'),      # no speaker turn: dropped
            _seg(31, 32, 'c1'),
        ], turns, 15)
        assert [(c['speaker'], c['text']) for c in clips] == [
            ('A', 'a1 a2'), ('A', 'a3'), ('B', 'b1 b2'), ('C', 'c1')], clips
        assert (clips[0]['start'], clips[0]['end']) == (0, 4)
        assert math.isclose(clips[0]['confidence'], math.exp(-0.5)), (
            "A merged clip doesn't keep its lowest confidence")

        clips = w.build_clips([_seg(0, 6, 'x'), _seg(6.1, 11, 'y')],
                              [(0, 20, 'A')], 10)
        assert [c['text'] for c in clips] == ['x', 'y'], (
            "Segments were merged past the max clip length")
        clips = w.build_clips([_seg(0, 10, 'mostly A')],
                              [(0, 9, 'A'), (9, 10, 'B')], 15)
        assert [c['speaker'] for c in clips] == ['A'], (
            "A little crosstalk dropped the segment")


def test_cached_steps(main, ui):
    w = _worker()
    tmp = tempfile.mkdtemp(prefix='ap_vt_worker_')
    try:
        with ui.feature(f'{P}/cached steps'):
            path = os.path.join(tmp, 'result.json')
            made = []

            def make(tmp_path):
                made.append(tmp_path)
                assert not os.path.exists(path), "Written in place"
                with open(tmp_path, 'w') as f:
                    f.write('done')
            w.cached(path, make)
            assert made == [os.path.join(tmp, 'result.tmp.json')], made
            assert open(path).read() == 'done'
            assert not os.path.exists(made[0]), "The temp file was kept"
            w.cached(path, make)
            assert len(made) == 1, "An existing result was made again"

            broken = os.path.join(tmp, 'broken.wav')

            def fail(tmp_path):
                open(tmp_path, 'w').close()
                raise RuntimeError('interrupted')
            try:
                w.cached(broken, fail)
            except RuntimeError:
                pass
            assert not os.path.exists(broken), (
                "An interrupted step left a result")

            turns = os.path.join(tmp, 'turns.json')
            w.write_json(turns, [[0, 1, 'A']])
            w.write_json(turns, [[5, 6, 'B']])
            assert w.read_json(turns) == [[0, 1, 'A']], (
                "write_json replaced a cached result")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_progress_lines(main, ui):
    w = _worker()
    now = [100.0]
    w.time = SimpleNamespace(monotonic=lambda: now[0])

    def printed(*calls):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            for args in calls:
                w.progress(*args)
        return out.getvalue().splitlines()

    with ui.feature(P):
        heavy = {'torch', 'yt_dlp', 'soundfile', 'demucs', 'faster_whisper'}
        assert not heavy & set(vars(w)), (
            "The worker imports its environment's packages on load")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            w.log('Done: 3 clips')
        assert out.getvalue() == 'Done: 3 clips\n', out.getvalue()

    with ui.feature(f'{P}/progress lines'):
        assert printed(('Transcribing 1/2', 12.7, 60.2)) == [
            'PROGRESS Transcribing 1/2|12|60']
        assert printed(('Transcribing 1/2', 20, 60)) == [], (
            "Progress was printed twice within a second")
        assert printed(('Loading whisper model',)) == [
            'PROGRESS Loading whisper model|0|0'], (
            "A new label wasn't printed at once")
        now[0] += 1.5
        assert printed(('Loading whisper model', 1, 2)) == [
            'PROGRESS Loading whisper model|1|2']


def test_prepare_dataset(main, ui):
    w = _worker()
    tmp = tempfile.mkdtemp(prefix='ap_vt_worker_')
    ran = []
    w.subprocess = SimpleNamespace(
        run=lambda args, check: ran.append((args, check)))
    try:
        with ui.feature(f'{P}/prepare dataset'):
            job = os.path.join(tmp, 'jobs', 'abc')
            os.makedirs(job)
            with open(os.path.join(job, 'metadata.csv'), 'w') as f:
                f.write('clips/a.wav|Hello | there\nclips/b.wav|Bye\n')
            w.prepare(job, 'ap_abc')
            with open(os.path.join(job, 'metadata_abs.csv')) as f:
                lines = f.read().splitlines()
            assert lines == [
                'audio_file|text',
                f'{job}/clips/a.wav|Hello | there',
                f'{job}/clips/b.wav|Bye'], lines
            (args, check), = ran
            assert check and args[2] == os.path.join(job, 'metadata_abs.csv')
            assert args[1].endswith(
                'F5-TTS/src/f5_tts/train/datasets/prepare_csv_wavs.py'), args
            assert args[3].endswith('F5-TTS/data/ap_abc_pinyin'), args
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
