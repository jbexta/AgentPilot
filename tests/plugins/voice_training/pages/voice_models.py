import asyncio
import json
import os
import shutil
import tempfile
import time
from contextlib import contextmanager
from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QInputDialog,
                               QMessageBox, QPushButton)

from gui import system
from gui.demo import open_dialog
from plugins.voice_training.managers import voice_training as vt
from plugins.voice_training.pages import voice_models as vm
from utils import sql

P = 'Plugins/voice_training'
VOICE = 'ZZ_test_voice'


def test_voice_models_page(main, ui):
    page = _page(main, ui)
    with patched(ui) as fx:
        try:
            with ui.feature(f'{P}/Voice models page/add voice'):
                item_id = _add_voice(ui, page)
                ui.wait_until(lambda: _status_cell(page) == 'new',
                              message="The new voice isn't shown as new")

            with ui.feature(f'{P}/Voice models page/delete voice'):
                ui.run_on_main(lambda: fx.manager.register_model(item_id))
                item_uuid = _uuid(item_id)
                assert _model_count(item_uuid) == 1
                ui.click_widget(page.tree_buttons.inner_widget.btn_delete)
                ui.confirm(QMessageBox.Yes)
                ui.wait_until(lambda: _voice_id() is None,
                              message="Delete didn't delete the voice")
                assert _model_count(item_uuid) == 0, "Its model was kept"
        finally:
            _clean_up(ui, fx, page)


def test_sources(main, ui):
    page = _page(main, ui)
    with patched(ui) as fx:
        try:
            item_id = _add_voice(ui, page)
            widgets = _widgets(ui, page)
            files = widgets.source_files.files
            a, b, c = (fx.media(name) for name in ('a.wav', 'b.mp3', 'c.mp4'))

            with ui.feature(f'{P}/Sources/add files'):
                fx.picked[:] = [a, b]
                _click_button(ui, widgets.source_files, 'Add files')
                ui.wait_until(lambda: _source_paths(item_id) == [a, b],
                              message="Add files didn't add them")
                fx.picked[:] = [a, c]
                _click_button(ui, widgets.source_files, 'Add files')
                ui.wait_until(lambda: _source_paths(item_id) == [a, b, c],
                              message="A listed file was added twice")

            with ui.feature(f'{P}/Sources/remove'):
                ui.wait_until(lambda: len(_rows(files)) == 3)
                ui.click_tree_item_cell(files, 'b.mp3', 0)
                _click_button(ui, widgets.source_files, 'Remove')
                ui.wait_until(lambda: _source_paths(item_id) == [a, c]
                              and len(_rows(files)) == 2,
                              message="Remove didn't remove the file")

            with ui.feature(f'{P}/Sources/options'):
                fields = widgets.fields
                ui.click_widget(fields.isolate_vocals_wgt)
                _pick(ui, fields.whisper_model_wgt, 'small')
                expected = {'isolate_vocals': False, 'whisper_model': 'small'}
                ui.wait_until(lambda: _subset(_config(item_id), expected),
                              message="The options weren't saved")
        finally:
            _clean_up(ui, fx, page)


def test_add_urls(main, ui):
    page = _page(main, ui)
    with patched(ui) as fx:
        try:
            item_id = _add_voice(ui, page)
            widgets = _widgets(ui, page)
            files = widgets.source_files.files
            one, two = 'https://example.com/one', 'https://example.com/two'
            clip = fx.media('clip1.m4a')

            with ui.feature(f'{P}/Sources/downloads'):
                fx.runner.holding.add('worker.py download')
                fx.runner.outputs['worker.py download'] = [
                    'PROGRESS Clip one|50|100',
                    'SOURCE ' + json.dumps({'id': 'vid1', 'title': 'Clip one',
                                            'path': clip}),
                ]
                _add_urls(ui, widgets, [one, two])
                ui.wait_until(lambda: _bars(files) == {
                    one: 'Clip one  %p%', two: 'Waiting'}, timeout=5,
                    message="The links don't show their progress")
                ui.wait_until(lambda: _source_paths(item_id) == [clip],
                              message="A downloaded file wasn't added")
                _add_urls(ui, widgets, [one])
                time.sleep(0.3)
                assert list(fx.manager.downloads[item_id]) == [one, two], (
                    "A link that's downloading was added again")
                fx.runner.holding.clear()
                ui.wait_until(lambda: not fx.manager.downloads[item_id]
                              and _rows(files) == [('Clip one', clip)],
                              timeout=5,
                              message="Finished downloads kept their rows")

            with ui.feature(f'{P}/Sources/download failure'):
                bad = 'https://example.com/bad'
                fx.runner.failing.add(bad)
                _add_urls(ui, widgets, [bad])
                ui.wait_until(lambda: 'Download failed' in fx.log(item_id),
                              message="The failure wasn't logged")
                ui.wait_until(lambda: not fx.manager.downloads[item_id]
                              and len(_rows(files)) == 1,
                              message="The failed link kept its row")
        finally:
            _clean_up(ui, fx, page)


def test_processing(main, ui):
    page = _page(main, ui)
    with patched(ui) as fx:
        try:
            item_id = _add_voice(ui, page)
            widgets = _widgets(ui, page)
            rel = f'jobs/{_uuid(item_id)}'
            status = widgets.status

            audio = fx.media('voice.wav')
            fx.picked[:] = [audio]
            _click_button(ui, widgets.source_files, 'Add files')
            ui.wait_until(lambda: _source_paths(item_id) == [audio])

            with ui.feature(f'{P}/Processing/install environment'):
                fx.runner.holding.add('sh setup.sh')
                _click_button(ui, widgets.actions, 'Process')
                ui.wait_until(lambda: _meta(item_id).get('status')
                              == 'installing',
                              message="Process didn't install first")
                for name in vt.WORKER_FILES:
                    assert os.path.isfile(os.path.join(fx.work, name)), (
                        f"{name} wasn't copied to the work folder")

            with ui.feature(f'{P}/Processing/process'):
                fx.runner.holding.clear()
                ui.wait_until(lambda: _meta(item_id).get('status')
                              == 'processing', timeout=5,
                              message="Process didn't start the job")
                options = json.loads(fx.read(item_id, 'options.json'))
                assert [s['file'] for s in options['sources']] == [audio], (
                    options)
                assert fx.read(item_id, 'hf_token') == 'hf_test'

            with ui.feature(f'{P}/Processing/progress log'):
                fx.write(item_id, 'process.log', 'Loading model\n'
                         'PROGRESS Transcribing 1/1|30|60\n'
                         'step 10%\rstep 100%\n')
                ui.wait_until(lambda: (status.label.text(), status.bar.value())
                              == ('Transcribing 1/1', 50), timeout=5,
                              message="Progress lines aren't shown")
                ui.wait_until(lambda: 'step 100%' in status.text.toPlainText(),
                              timeout=5, message="The log isn't shown")

            with ui.feature(f'{P}/Processing/results'):
                fx.write(item_id, 'manifest.json',
                         json.dumps(_manifest()))
                fx.write(item_id, 'process.exit', '0\n')
                transcripts = widgets.transcripts
                ui.wait_until(lambda: (
                    transcripts.speakers.tree.topLevelItemCount(),
                    transcripts.clips.tree.topLevelItemCount()) == (3, 5),
                    timeout=10, message="The finished job wasn't fetched")

            with ui.feature(f'{P}/Processing/stop'):
                _relaunch(ui, fx, widgets, item_id, 'process')
                _click_button(ui, widgets.actions, 'Stop')
                ui.wait_until(lambda: _meta(item_id).get('status')
                              == 'stopped', message="Stop didn't stop it")
                kills = fx.runner.ran('kill -TERM')
                assert f'-$(cat {rel}/process.pid)' in kills[-1], kills

            with ui.feature(f'{P}/Processing/job failure'):
                _relaunch(ui, fx, widgets, item_id, 'process')
                fx.write(item_id, 'process.exit', '1\n')
                ui.wait_until(lambda: _meta(item_id).get('status')
                              == 'failed', timeout=10,
                              message="A failed job wasn't marked failed")

            with ui.feature(f'{P}/Processing/restart'):
                ui.run_on_main(lambda: fx.manager.set_meta(
                    item_id, status='processing', job='process',
                    job_on='Local'))
                ui.run_on_main(fx.manager.load)
                fx.write(item_id, 'manifest.json', json.dumps(_manifest()))
                fx.write(item_id, 'process.exit', '0\n')
                ui.wait_until(lambda: _meta(item_id)['status']
                              == 'processed', timeout=10,
                              message="The watched job wasn't fetched")
        finally:
            _clean_up(ui, fx, page)


def test_transcripts(main, ui):
    page = _page(main, ui)
    with patched(ui) as fx:
        try:
            item_id = _add_voice(ui, page)
            widgets = _widgets(ui, page)
            ui.run_on_main(lambda: fx.manager.apply_manifest(
                item_id, _manifest()))
            transcripts = widgets.transcripts
            speakers, clips = transcripts.speakers, transcripts.clips
            ui.click_tab(widgets.tabs.content, 'Transcripts')
            ui.wait_until(lambda: clips.tree.topLevelItemCount() == 5,
                          message="The transcript lists didn't load")

            with ui.feature(f'{P}/Transcripts/speakers'):
                assert _hidden_clips(ui, clips) == ['Low conf']
                ui.click_widget(ui.run_on_main(
                    lambda: speakers.tree.itemWidget(
                        speakers.tree.topLevelItem(1), 0)))
                ui.wait_until(lambda: _hidden_clips(ui, clips)
                              == ['Low conf', 'Other source'],
                              message="Unticking a speaker didn't hide "
                                      "their clips")
                ui.wait_until(lambda: [s['include'] for s in _config(
                    item_id)['speakers.data']] == [True, False, False],
                    message="Unticking a speaker wasn't saved")

            with ui.feature(f'{P}/Transcripts/sample clip'):
                samples = [s['sample'] for s in _config(item_id)[
                    'speakers.data']]
                assert samples == ['clips/s1_0000.wav', 'clips/s2_0000.wav',
                                   'clips/s1_0003.wav'], samples

            with ui.feature(f'{P}/Transcripts/apply filters'):
                filters = transcripts.widgets[1]
                _type_into(ui, filters.min_clip_length_wgt.inner_widget, '5')
                ui.click_widget(filters.apply_filters_wgt)
                ui.wait_until(lambda: [c['include'] for c in _config(
                    item_id)['clips.data']] == [False, True, False, False,
                                                True],
                    message="Apply filters didn't tick the right clips")

            with ui.feature(f'{P}/Transcripts/play'):
                ui.click_tree_item_cell(clips.tree, 'A long one', 1)
                ui.click_widget(clips.tree_buttons.inner_widget.btn_play)
                ui.wait_until(lambda: fx.played == [os.path.join(
                    fx.job_dir(item_id), 'clips/s1_0001.wav')],
                    message=f"Play didn't play it: {fx.played}")

            with ui.feature(f'{P}/Transcripts/remove rows'):
                ui.click_tree_item_cell(clips.tree, 'Short', 1)
                ui.click_widget(clips.tree_buttons.inner_widget.btn_delete)
                ui.wait_until(lambda: 'Short' not in [
                    c['text'] for c in _config(item_id)['clips.data']],
                    message="Removing a clip wasn't saved")
        finally:
            _clean_up(ui, fx, page)


def test_training(main, ui):
    page = _page(main, ui)
    with patched(ui) as fx:
        try:
            item_id = _add_voice(ui, page)
            widgets = _widgets(ui, page)
            settings, status = widgets.training.widgets
            uuid = _uuid(item_id)
            rel = f'jobs/{uuid}'
            ui.click_tab(widgets.tabs.content, 'Training')

            with ui.feature(f'{P}/Training/settings'):
                _type_into(ui, settings.epochs_wgt.inner_widget, '5')
                _type_into(ui, settings.learning_rate_wgt.widget, '2e-5')
                expected = {'epochs': 5, 'learning_rate': '2e-5'}
                ui.wait_until(lambda: _subset(_config(item_id), expected),
                              message="The training settings weren't saved")

            with ui.feature(f'{P}/Training/train'):
                ui.run_on_main(lambda: fx.manager.apply_manifest(
                    item_id, _training_manifest(12)))
                ui.click_widget(settings.train_wgt)
                ui.wait_until(lambda: _meta(item_id).get('status')
                              == 'training', timeout=5,
                              message="Train didn't start training")
                lines = fx.read(item_id, 'metadata.csv').splitlines()
                assert len(lines) == 12, lines
                assert 'clips/c_0001.wav|Clip 1 has a pipe' in lines, lines
                assert _meta(item_id)['ref_clip'] == 'clips/c_0007.wav'
                command = fx.runner.ran('finetune_cli.py')[-1]
                assert 'rm -rf' in command and '--epochs 5' in command, command

            with ui.feature(f'{P}/Training/progress'):
                fx.write(item_id, 'train.log',
                         'Epoch 1/4: 100%|###|\rEpoch 2/4:  50%|##  |\n')
                ui.wait_until(lambda: (status.label.text(), status.bar.value())
                              == ('Training epoch 2/4', 37), timeout=5,
                              message="Training doesn't show its epoch")

            with ui.feature(f'{P}/Training/stop'):
                ui.click_widget(settings.stop_wgt)
                ui.wait_until(lambda: _meta(item_id).get('status')
                              == 'stopped', message="Stop didn't stop it")
                assert f'-$(cat {rel}/train.pid)' in fx.runner.ran(
                    'kill -TERM')[-1]

            with ui.feature(f'{P}/Training/resume'):
                ui.click_widget(settings.resume_wgt)
                ui.wait_until(lambda: _meta(item_id).get('status')
                              == 'training', timeout=5,
                              message="Resume didn't start training")
                command = fx.runner.ran('finetune_cli.py')[-1]
                assert 'rm -rf' not in command, command

            with ui.feature(f'{P}/Training/trained'):
                fx.write(item_id, 'outputs/old.wav', 'x')
                fx.write(item_id, 'train.exit', '0\n')
                ui.wait_until(lambda: _meta(item_id).get('status')
                              == 'trained', timeout=10,
                              message="Finished training wasn't registered")
                assert not os.path.exists(os.path.join(
                    fx.job_dir(item_id), 'outputs')), "Old outputs kept"
                assert _model_count(uuid) == 1, "The model wasn't registered"
                ui.run_on_main(lambda: fx.manager.register_model(item_id))
                assert _model_count(uuid) == 1, "Registering again added one"
        finally:
            _clean_up(ui, fx, page)


class FakeRunner(vt.LocalRunner):
    """Runs nothing: records each command and prints the canned lines of
    ``outputs``. Commands containing text in ``failing`` raise, and ones
    with text in ``holding`` wait until it's removed."""

    def __init__(self, work_dir):
        super().__init__(work_dir)
        self.commands = []
        self.outputs = {}
        self.failing = set()
        self.holding = set()

    async def run(self, command, on_output=None):
        self.commands.append(command)
        if any(text in command for text in list(self.failing)):
            raise RuntimeError(f'Failed: {command}')
        for text, lines in list(self.outputs.items()):
            if text in command and on_output:
                for line in lines:
                    on_output(line)
        while any(text in command for text in list(self.holding)):
            await asyncio.sleep(0.05)
        return ''

    def ran(self, text):
        return [command for command in self.commands if text in command]


@contextmanager
def patched(ui):
    """Point the voice training manager at a temp work folder and a
    FakeRunner, so nothing is installed, downloaded, processed or trained,
    and swap the file picker and audio player for fakes."""
    manager = system.manager.voice_training
    work = tempfile.mkdtemp(prefix='ap_voice_')
    runner = FakeRunner(work)
    fx = SimpleNamespace(manager=manager, runner=runner, work=work,
                         played=[], picked=[])
    fx.job_dir = lambda item_id: os.path.join(work, 'jobs', _uuid(item_id))
    fx.media = lambda name: _touch(os.path.join(work, 'media', name))
    fx.read = lambda item_id, name: _read(os.path.join(fx.job_dir(item_id),
                                                       name))
    fx.write = lambda item_id, name, text: _write(
        os.path.join(fx.job_dir(item_id), name), text)
    fx.log = lambda item_id: fx.read(item_id, 'log.txt') or ''

    class Picker:
        @staticmethod
        def getOpenFileNames(*args, **kwargs):
            return list(fx.picked), ''

    originals = (vm.play_file, vm.QFileDialog, dict(vt.POLL_SECONDS))
    had_api = _api_id() is not None

    def patch():
        manager.local_work_dir = lambda: work
        manager.runner = lambda where: runner
        manager.hf_token = lambda: 'hf_test'
        vt.POLL_SECONDS.update(Local=0.2, Remote=0.2)
        vm.play_file = fx.played.append
        vm.QFileDialog = Picker

    def unpatch():
        for name in ('local_work_dir', 'runner', 'hf_token'):
            vars(manager).pop(name, None)
        vm.play_file, vm.QFileDialog = originals[:2]
        vt.POLL_SECONDS.update(originals[2])
        if not had_api and _api_id() is not None:
            sql.execute("DELETE FROM apis WHERE name = ?", (vt.API_NAME,))
            system.manager.apis.load()

    ui.run_on_main(patch)
    try:
        yield fx
    finally:
        runner.holding.clear()
        ui.run_on_main(unpatch)
        shutil.rmtree(work, ignore_errors=True)


def _clean_up(ui, fx, page=None):
    """Delete the test voices, stopping their jobs first."""
    ui.dismiss_modals()
    fx.runner.holding.clear()
    ids = sql.get_results("SELECT id FROM voice_models WHERE name LIKE ?",
                          (f'{VOICE}%',), return_type='list')

    def delete():
        for item_id in ids:
            for running in (fx.manager.watchers, fx.manager.tasks):
                task = running.pop(item_id, None)
                if task is not None:
                    task.cancel()
            fx.manager.downloads.pop(item_id, None)
            fx.manager.delete(item_id)
        if page is not None:
            page.load()
    ui.run_on_main(delete)


def _page(main, ui, name='voice_models'):
    """Open the page ``name`` by clicking its sidebar button, from the main
    sidebar or the settings page's."""
    pages = main.main_pages
    container = pages
    if name not in pages.pages:
        container = pages.pages['settings']
        if ui.run_on_main(lambda: pages.content.currentWidget()
                          is not container):
            ui.click_widget(pages.settings_sidebar.page_buttons['settings'])
            ui.wait_until(lambda: pages.content.currentWidget() is container,
                          message="Settings didn't open")
    page = container.pages[name]
    if ui.run_on_main(lambda: container.content.currentWidget() is not page):
        ui.click_widget(container.settings_sidebar.page_buttons[name])
    ui.wait_until(page.isVisible, message=f"The {name} page didn't open")
    return page


def _add_voice(ui, page, name=VOICE):
    ui.click_widget(page.tree_buttons.inner_widget.btn_add)
    ui.wait_for_modal(QInputDialog)
    ui.type_text(name)
    ui.press('enter')
    item_id = ui.wait_until(lambda: _voice_id(name),
                            message="Add didn't add the voice")
    ui.wait_until(lambda: page.get_selected_item_id() == item_id
                  and page.config_widget.isVisible(),
                  message="The new voice wasn't selected")
    return item_id


def _widgets(ui, page):
    def find():
        tabs = page.config_widget
        sources = tabs.pages['Sources']
        return SimpleNamespace(
            tabs=tabs,
            source_files=sources.widgets[0],
            fields=sources.widgets[1],
            actions=sources.widgets[2],
            status=sources.widgets[3],
            transcripts=tabs.pages['Transcripts'],
            training=tabs.pages['Training'],
        )
    return ui.run_on_main(find)


def _relaunch(ui, fx, widgets, item_id, job):
    """Start ``job`` again, once its last exit code is gone."""
    exit_file = os.path.join(fx.job_dir(item_id), f'{job}.exit')
    if os.path.exists(exit_file):
        os.remove(exit_file)
    ui.click_tab(widgets.tabs.content, 'Sources')
    _click_button(ui, widgets.actions, 'Process')
    ui.wait_until(lambda: _meta(item_id).get('status') == 'processing',
                  timeout=5, message="Process didn't start the job")


def _click_button(ui, parent, text):
    ui.click_widget(ui.run_on_main(lambda: next(
        b for b in parent.findChildren(QPushButton) if b.text() == text)))


def _add_urls(ui, widgets, urls):
    _click_button(ui, widgets.source_files, 'Add URLs')
    add = ui.wait_for_modal(QDialog).findChild(QDialogButtonBox).button(
        QDialogButtonBox.Ok)
    for i, url in enumerate(urls):
        if i:
            ui.press('enter')
        ui.type_text(url)
    ui.wait_until(add.isEnabled, message="Add isn't enabled")
    ui.click_widget(add)
    ui.wait_until(lambda: open_dialog() is None,
                  message="The Add URLs dialog didn't close")


def _pick(ui, combo, text):
    """Choose ``text`` from a combo field's popup."""
    ui.click_widget(combo)
    ui.wait_until(lambda: combo._filter_popup is not None
                  and combo._filter_popup.isVisible(),
                  message="The combo's popup didn't open")

    def coords():
        view = combo._filter_popup.list_view
        model = view.model()
        row = next(r for r in range(model.rowCount())
                   if model.index(r, 0).data() == text)
        point = view.viewport().mapToGlobal(
            view.visualRect(model.index(row, 0)).center())
        return point.x(), point.y()
    ui.click_coords(*ui.run_on_main(coords))
    ui.wait_until(lambda: combo.currentText() == text,
                  message=f"Couldn't pick {text!r}")


def _type_into(ui, widget, text):
    """Replace the text of a field's editor or spin box."""
    ui.click_widget(widget)
    ui.hotkey('ctrl', 'a')
    if text:
        ui.type_text(text)
    else:
        ui.press('backspace')


def _rows(files):
    def rows():
        return [(files.topLevelItem(i).text(0),
                 files.topLevelItem(i).data(0, Qt.UserRole)
                 or files.topLevelItem(i).text(1))
                for i in range(files.topLevelItemCount())]
    return rows()


def _bars(files):
    """The progress bar format of each download row, by link."""
    bars = {}
    for i in range(files.topLevelItemCount()):
        item = files.topLevelItem(i)
        bar = files.itemWidget(item, 1)
        if bar is not None:
            bars[item.text(0)] = bar.format()
    return bars


def _hidden_clips(ui, clips):
    return ui.run_on_main(lambda: [
        clips.tree.topLevelItem(i).text(1)
        for i in range(clips.tree.topLevelItemCount())
        if clips.tree.topLevelItem(i).isHidden()])


def _status_cell(page, name=VOICE):
    items = page.tree.findItems(name, Qt.MatchExactly | Qt.MatchRecursive, 0)
    return items[0].text(2) if items else None


def _manifest():
    """Two sources: source one has a main speaker and one with a single
    clip, source two has one speaker."""
    def clip(source, speaker, i, duration, confidence, text):
        return {'id': f'{source}_{i:04d}', 'file': f'clips/{source}_{i:04d}.wav',
                'source': source, 'speaker': f'{source}:{speaker}',
                'duration': duration, 'confidence': confidence, 'text': text}
    return {
        'sources': {'s1': 'Source one', 's2': 'Source two'},
        'clips': [
            clip('s1', 'SPEAKER_00', 0, 4.0, 0.9, 'Hello there'),
            clip('s1', 'SPEAKER_00', 1, 12.0, 0.95, 'A long one'),
            clip('s1', 'SPEAKER_00', 2, 1.5, 0.8, 'Short'),
            clip('s1', 'SPEAKER_01', 3, 5.0, 0.5, 'Low conf'),
            clip('s2', 'SPEAKER_00', 0, 6.0, 0.7, 'Other source'),
        ],
    }


def _training_manifest(count):
    """``count`` usable clips of one speaker, plus one without text. Clip 7
    is the most confident of 3 to 10 seconds, clip 11 the most confident."""
    clips = [{
        'id': f'c_{i:04d}', 'file': f'clips/c_{i:04d}.wav', 'source': 'c',
        'speaker': 'c:SPEAKER_00', 'duration': 2.0 + i,
        'confidence': 0.99 if i == 11 else 0.9 if i == 7 else 0.7,
        'text': 'Clip 1 has | a pipe' if i == 1 else f'Clip {i}',
    } for i in range(count)]
    clips.append({**clips[0], 'id': 'c_empty', 'file': 'clips/c_empty.wav',
                  'text': '   '})
    return {'sources': {'c': 'Source'}, 'clips': clips}


def _subset(config, expected):
    return all(config.get(key) == value for key, value in expected.items())


def _voice_id(name=VOICE):
    return sql.get_scalar("SELECT id FROM voice_models WHERE name = ?",
                          (name,))


def _uuid(item_id):
    return sql.get_scalar("SELECT uuid FROM voice_models WHERE id = ?",
                          (item_id,))


def _meta(item_id):
    return sql.get_scalar("SELECT metadata FROM voice_models WHERE id = ?",
                          (item_id,), load_json=True)


def _config(item_id):
    return sql.get_scalar("SELECT config FROM voice_models WHERE id = ?",
                          (item_id,), load_json=True)


def _source_paths(item_id):
    return [s['path'] for s in _meta(item_id).get('sources', [])]


def _model_count(item_uuid):
    return sql.get_scalar("""
        SELECT COUNT(*) FROM models
        WHERE provider_plugin = 'trained_voice'
            AND json_extract(config, '$._model_name') = ?""", (item_uuid,))


def _api_id():
    return sql.get_scalar("SELECT id FROM apis WHERE name = ?",
                          (vt.API_NAME,))


def _touch(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(b'RIFF')
    return path


def _read(path):
    if not os.path.isfile(path):
        return None
    with open(path) as f:
        return f.read()


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w') as f:
        f.write(text)
