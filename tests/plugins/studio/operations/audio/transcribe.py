import os
import shutil
import tempfile
import time
from datetime import timedelta

import srt
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QPushButton

from gui.tests import _load_mirror
from plugins.studio.operations.audio.transcribe import Transcribe
from plugins.studio.operations.video.transcribe import \
    Transcribe as VideoTranscribe

S = _load_mirror('plugins.studio.__init__')
V = _load_mirror('plugins.studio.studios.video_studio')
F = 'Plugins/studio/Operations/Transcribe'
Thread = Transcribe.TranscribeThread


class _Model:
    """Stands in for ``TranscribeThread._transcribe_file``: answers each
    chunk with the next of ``results`` (raising it if it's an exception)
    and records the chunk and the subtitles written so far."""

    def __init__(self, *results):
        self.results = list(results)
        self.calls = []

    def __call__(self, thread, filepath):
        model = self

        async def transcribe():
            with open(thread.srt_path, encoding='utf-8') as f:
                written = len(list(srt.parse(f.read())))
            model.calls.append(dict(chunk=filepath,
                                    exists=os.path.isfile(filepath),
                                    written=written))
            result = model.results.pop(0)
            if isinstance(result, Exception):
                raise result
            return result
        return transcribe()


def _open_dialog(ui, studio, cid, kind):
    V._select(ui, studio, cid, at=0.5)
    V._click_tool(ui, studio, f'{kind}_operations')
    S.choose(ui, 'Transcribe')
    return ui.wait_for_modal(Transcribe.TranscribeDialog)


def _button(ui, dialog, text):
    return ui.run_on_main(lambda: next(
        b for b in dialog.findChildren(QPushButton) if b.text() == text))


def _dialogs(filepath=None):
    """The open transcribe dialogs, for ``filepath`` if given. Call on the
    main thread."""
    return [w for w in QApplication.topLevelWidgets()
            if isinstance(w, Transcribe.TranscribeDialog) and w.isVisible()
            and filepath in (None, w.filepath)]


def _cancel(ui, dialog):
    ui.click_widget(_button(ui, dialog, 'Cancel'))
    ui.wait_until(lambda: not dialog.isVisible(),
                  message="Cancel didn't close the dialog")


def test_result_formats(main, ui):
    with ui.feature(f'{F}/result formats'):
        parse = Thread('in.wav', {}, 'out.srt')._parse_segments
        assert parse(' plain text ') == [
            {'start': 0, 'end': 0, 'text': ' plain text '}]
        assert parse({'chunks': [
            {'timestamp': [1.5, 2.0], 'text': 'a'},
            {'timestamp': [None, None], 'text': 'b'}, {}]}) == [
            {'start': 1.5, 'end': 2.0, 'text': 'a'},
            {'start': 0, 'end': 0, 'text': 'b'},
            {'start': 0, 'end': 0, 'text': ''}]
        assert parse({'segments': [{'start': 3, 'end': 4, 'text': 'c'},
                                   {}]}) == [
            {'start': 3, 'end': 4, 'text': 'c'},
            {'start': 0, 'end': 0, 'text': ''}]
        assert parse({'text': 'whole'}) == [
            {'start': 0, 'end': 0, 'text': 'whole'}]
        assert parse({'other': 1}) == [] and parse(None) == [] \
            and parse(['x']) == [], "Unknown results made subtitles"


def test_chunks(main, ui):
    S.ffmpeg()
    tmp = tempfile.mkdtemp(prefix='ap_transcribe_test_')
    try:
        with ui.feature(f'{F}/long media in chunks'):
            wav = S.make_wav(tmp, 'long.wav', seconds=2.5)
            srt_path = os.path.join(tmp, 'long.srt')
            model = _Model(*({'chunks': [{'timestamp': [0.1, 0.4],
                                          'text': f'part {i}'}]}
                             for i in range(3)))
            thread = Thread(wav, {}, srt_path)
            done, errors, progress = [], [], []
            thread.finished_transcription.connect(done.append)
            thread.error.connect(errors.append)
            thread.progress.connect(progress.append)
            with S.patched(Thread, 'CHUNK_DURATION', 1), \
                    S.patched(Thread, '_transcribe_file', model):
                thread.run()
            assert not errors, f"The transcription failed: {errors}"
            assert done == [srt_path]
            assert [c['written'] for c in model.calls] == [0, 1, 2], \
                "The file wasn't rewritten after each chunk"
            assert all(c['exists'] for c in model.calls), \
                "A chunk's audio wasn't extracted"
            assert not [n for n in os.listdir(tmp) if '.chunk_' in n], \
                "The chunks' audio was left behind"
            assert 'Chunk 3/3: transcribing...' in progress, progress
            with open(srt_path, encoding='utf-8') as f:
                subs = list(srt.parse(f.read()))
            assert [(s.index, s.start, s.content) for s in subs] == [
                (i + 1, timedelta(seconds=i + 0.1), f'part {i}')
                for i in range(3)], "The chunks' times weren't offset"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_transcribe(main, ui):
    S.ffmpeg()
    with V._studio(main, ui) as (studio, tmp):
        model = _Model()
        with S.patched(Thread, '_transcribe_file', model):
            _transcribe(ui, studio, tmp, model)


def _transcribe(ui, studio, tmp, model):
    tone = S.make_wav(tmp, 'tone.wav')
    srt_path = os.path.join(tmp, 'tone.srt')
    cid = V._add(ui, studio, tone)

    with ui.feature(F):
        dialog = _open_dialog(ui, studio, cid, 'audio')
        assert ui.run_on_main(lambda: (
            dialog.windowTitle(), dialog.filepath)) == ('Transcribe', tone)
        assert ui.run_on_main(
            lambda: dialog.config_fields.model_wgt.isVisible()), \
            "There's no model to choose"
        _cancel(ui, dialog)

        video = S.make_video(tmp, 'talk.mp4', seconds=1, audio=True)
        vid = V._add(ui, studio, video, start=0, track=1)
        dialog = _open_dialog(ui, studio, vid, 'video')
        assert ui.run_on_main(lambda: dialog.filepath) == video
        _cancel(ui, dialog)

        other = S.make_wav(tmp, 'other.wav')
        missing = S.make_wav(tmp, 'missing.wav')
        ids = [cid, V._add(ui, studio, other, start=100),
               V._add(ui, studio, missing, start=200)]
        os.remove(missing)
        clips = ui.run_on_main(
            lambda: [studio.timeline.clips[i] for i in ids])
        ui.run_on_main(lambda: QTimer.singleShot(0, lambda: VideoTranscribe(
            studio=studio, clips_to_modify=clips).run()))
        for path in (tone, other):
            dialog = ui.wait_until(
                lambda p=path: next(iter(_dialogs(p)), None),
                message=f"No dialog opened for {path}")
            _cancel(ui, dialog)
        time.sleep(0.5)
        assert ui.run_on_main(_dialogs) == [], \
            "A clip whose file is gone opened a dialog"

    with ui.feature(f'{F}/cancel'):
        dialog = _open_dialog(ui, studio, cid, 'audio')
        _cancel(ui, dialog)
        time.sleep(0.3)
        assert model.calls == [], "Cancelling transcribed something"
        assert not os.path.exists(srt_path), "Cancelling wrote subtitles"

    with ui.feature(f'{F}/writes subtitles'):
        model.results = [{'segments': [
            {'start': 0.2, 'end': 0.8, 'text': ' Hello there '}]}]
        dialog = _open_dialog(ui, studio, cid, 'audio')
        button = _button(ui, dialog, 'Transcribe')
        ui.click_widget(button)
        ui.wait_until(lambda: dialog.status_label.text()
                      == f'Done: {srt_path}', timeout=30,
                      message="The transcription didn't finish")
        assert ui.run_on_main(button.isEnabled)
        with open(srt_path, encoding='utf-8') as f:
            subs = list(srt.parse(f.read()))
        assert [(s.start, s.end, s.content) for s in subs] == [
            (timedelta(seconds=0.2), timedelta(seconds=0.8), 'Hello there')]

    with ui.feature(f'{F}/error'):
        model.results = [RuntimeError('quota exceeded')]
        ui.click_widget(button)
        ui.wait_until(lambda: dialog.status_label.text()
                      == 'Error: quota exceeded', timeout=30,
                      message="The error wasn't shown")
        assert ui.run_on_main(button.isEnabled), \
            "The button stayed disabled after the error"
        _cancel(ui, dialog)
