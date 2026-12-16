import json
import os
import shutil
import tarfile
import tempfile
from types import SimpleNamespace

from gui import system
from gui.tests import _load_mirror
from plugins.voice_training.managers import voice_training as vt
from plugins.voice_training.pages import voice_models as vm

vmt = _load_mirror('plugins.voice_training.pages.voice_models')

P = 'Plugins/voice_training/Settings page'
COMBOS = ('processing_on', 'training_on', 'inference_on')
KEYS = COMBOS + ('local_work_dir', 'host', 'port', 'user', 'identity_file',
                 'remote_work_dir')


def test_voice_training_settings(main, ui):
    manager = system.manager.voice_training
    tmp = tempfile.mkdtemp(prefix='ap_vt_settings_')
    local, remote = os.path.join(tmp, 'local'), os.path.join(tmp, 'remote')
    fx = SimpleNamespace(manager=manager, runner=SimpleNamespace(
        holding=set()), picked=[])
    server = _fake_server(remote)
    page = vmt._page(main, ui, 'voice_training_settings')
    original = ui.run_on_main(lambda: {
        key: getattr(page, f'{key}_wgt').get_value() for key in KEYS})
    originals = (vt.SshTransport, dict(vt.POLL_SECONDS), vm.QFileDialog)
    voices = None

    class Picker:
        @staticmethod
        def getOpenFileNames(*args, **kwargs):
            return list(fx.picked), ''

    def patch():
        manager.hf_token = lambda: 'hf_test'
        vm.QFileDialog = Picker
        vt.POLL_SECONDS.update(Remote=0.2)

    ui.run_on_main(patch)
    try:
        _set(ui, page, local_work_dir=local)
        assert manager.local_work_dir() == local, manager.local_work_dir()

        with ui.feature(P):
            def combos():
                return [[getattr(page, f'{key}_wgt').itemText(i)
                         for i in range(getattr(page, f'{key}_wgt').count())]
                        for key in COMBOS]
            assert ui.run_on_main(combos) == [['Local', 'Remote']] * 3
            spin = page.port_wgt.inner_widget
            assert ui.run_on_main(lambda: (
                spin.minimum(), spin.maximum())) == (1, 65535)
            for value in ('Remote', 'Local'):
                _set(ui, page, processing_on=value, training_on=value,
                     inference_on=value)
            _set(ui, page, host='gpu.invalid', port=2222, user='zz',
                 identity_file='~/.ssh/zz_key', remote_work_dir=remote)

        with ui.feature(f'{P}/local work dir'):
            _set(ui, page, local_work_dir='~/zz_ap_voice_work')
            assert manager.local_work_dir() == os.path.expanduser(
                '~/zz_ap_voice_work'), "~ isn't expanded"
            _set(ui, page, local_work_dir=local)
            voices = vmt._page(main, ui)
            item_id = vmt._add_voice(ui, voices)
            widgets = vmt._widgets(ui, voices)
            vmt._click_button(ui, widgets.actions, 'Process')
            ui.wait_until(lambda: vmt._meta(item_id).get('status')
                          == 'failed', message="Process didn't fail")
            log = os.path.join(local, 'jobs', vmt._uuid(item_id), 'log.txt')
            assert 'Add at least one file' in (vmt._read(log) or ''), (
                "The voice's log isn't in the local work folder")

        with ui.feature(f'{P}/remote'):
            page = vmt._page(main, ui, 'voice_training_settings')
            _set(ui, page, processing_on='Remote', host='')
            try:
                manager.runner('Remote')
            except ValueError as e:
                assert 'Set the SSH host' in str(e), str(e)
            else:
                raise AssertionError("A runner was made without a host")
            audio = vmt._touch(os.path.join(tmp, 'media', 'voice.wav'))
            voices = vmt._page(main, ui)
            item_id = _select(ui, voices)
            widgets = vmt._widgets(ui, voices)
            fx.picked[:] = [audio]
            vmt._click_button(ui, widgets.source_files, 'Add files')
            ui.wait_until(lambda: vmt._source_paths(item_id) == [audio])
            vmt._click_button(ui, widgets.actions, 'Process')
            ui.wait_until(
                lambda: any('Set the SSH host' in n.label.text() for n in
                            main.notification_manager.notifications),
                message="No SSH host warning was shown")
            ui.wait_until(lambda: vmt._meta(item_id).get('status')
                          == 'failed')

            page = vmt._page(main, ui, 'voice_training_settings')
            _set(ui, page, host='gpu.invalid', port=2222, user='zz',
                 identity_file='~/.ssh/zz_key', remote_work_dir=remote)
            runner = ui.run_on_main(lambda: manager.runner('Remote'))
            assert isinstance(runner, vt.RemoteRunner), runner
            assert runner.work_dir == remote, runner.work_dir
            options = runner.transport.options
            assert runner.transport.destination == 'zz@gpu.invalid'
            assert _follows(options, '-p', '2222'), options
            assert _follows(options, '-i', os.path.expanduser(
                '~/.ssh/zz_key')), options

        with ui.feature(f'{P}/remote/file transfer'):
            ui.run_on_main(lambda: setattr(vt, 'SshTransport', server))
            voices = vmt._page(main, ui)
            item_id = _select(ui, voices)
            widgets = vmt._widgets(ui, voices)
            uuid = vmt._uuid(item_id)
            job = os.path.join(remote, 'jobs', uuid)
            source_id = vmt._meta(item_id)['sources'][0]['id']
            raw = f'raw/{source_id}.wav'
            vmt._click_button(ui, widgets.actions, 'Process')
            ui.wait_until(lambda: vmt._meta(item_id).get('status')
                          == 'processing', timeout=10,
                          message="Process didn't start on the server")
            assert vmt._meta(item_id)['job_on'] == 'Remote'
            for name in vt.WORKER_FILES:
                assert os.path.isfile(os.path.join(remote, name)), (
                    f"{name} wasn't installed on the server")
            assert server.uploads == [[raw]], server.uploads
            assert os.path.isfile(os.path.join(job, raw))
            options = json.loads(vmt._read(os.path.join(job, 'options.json')))
            assert options['sources'][0]['file'] == raw, options
            assert vmt._read(os.path.join(job, 'hf_token')) == 'hf_test'
            assert not os.path.exists(os.path.join(
                local, 'jobs', uuid, 'options.json')), (
                "The job's options were written locally")
            assert any(f'worker.py process jobs/{uuid}' in command
                       for command in server.commands), server.commands

            vmt._write(os.path.join(job, 'process.log'), 'On the server\n')
            local_log = os.path.join(local, 'jobs', uuid, 'process.log')
            ui.wait_until(lambda: 'On the server' in (
                vmt._read(local_log) or ''), timeout=5,
                message="The server's log wasn't copied back")

            clip = f'clips/{source_id}_0000.wav'
            vmt._write(os.path.join(job, 'manifest.json'), json.dumps({
                'sources': {source_id: 'voice.wav'},
                'clips': [{'id': f'{source_id}_0000', 'file': clip,
                           'source': source_id,
                           'speaker': f'{source_id}:SPEAKER_00',
                           'duration': 4.0, 'confidence': 0.9,
                           'text': 'From the server'}]}))
            vmt._touch(os.path.join(job, clip))
            vmt._write(os.path.join(job, 'process.exit'), '0\n')
            ui.wait_until(lambda: vmt._meta(item_id).get('status')
                          == 'processed', timeout=10,
                          message="The server's results weren't fetched")
            assert os.path.isfile(os.path.join(local, 'jobs', uuid, clip)), (
                "The clips weren't downloaded")
            assert [c['text'] for c in vmt._config(item_id)[
                'clips.data']] == ['From the server']
            assert sorted(server.downloads[-1]) == sorted(
                ['manifest.json', clip]), server.downloads

            os.remove(os.path.join(job, 'process.exit'))
            ui.click_tab(widgets.tabs.content, 'Sources')
            vmt._click_button(ui, widgets.actions, 'Process')
            ui.wait_until(lambda: vmt._meta(item_id).get('status')
                          == 'processing', timeout=10,
                          message="Processing again didn't start")
            assert len(server.uploads) == 1, (
                f"A file already on the server was sent again: "
                f"{server.uploads}")
    finally:
        vmt._clean_up(ui, fx, voices)

        def unpatch():
            vars(manager).pop('hf_token', None)
            vt.SshTransport = originals[0]
            vt.POLL_SECONDS.update(originals[1])
            vm.QFileDialog = originals[2]
        ui.run_on_main(unpatch)
        page = vmt._page(main, ui, 'voice_training_settings')
        _set(ui, page, **original)
        shutil.rmtree(tmp, ignore_errors=True)


def _fake_server(root):
    """A stand-in for SshTransport whose server is the folder ``root``.
    Commands are recorded, never run, except reading a log's tail."""
    class FakeTransport:
        commands = []
        uploads = []
        downloads = []

        def __init__(self, host, port=None, user=None, identity=None):
            pass

        async def run(self, command, on_output=None):
            FakeTransport.commands.append(command)
            if 'tail -c' in command:
                path = os.path.join(root, command.rsplit(' ', 1)[1])
                return vmt._read(path) or ''
            return ''

        async def write(self, path, data):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'wb') as f:
                f.write(data)

        async def read(self, path):
            if not os.path.isfile(path):
                return None
            with open(path, 'rb') as f:
                return f.read()

        async def list(self, remote_dir):
            files = {}
            for folder, _, names in os.walk(remote_dir):
                for name in names:
                    path = os.path.join(folder, name)
                    files[os.path.relpath(path, remote_dir)] = (
                        os.path.getsize(path))
            return files

        async def upload(self, remote_dir, archive):
            with tarfile.open(archive) as tar:
                FakeTransport.uploads.append(tar.getnames())
                tar.extractall(remote_dir, filter='data')

        async def download(self, remote_dir, rels, archive):
            FakeTransport.downloads.append(list(rels))
            with tarfile.open(archive, 'w') as tar:
                for rel in rels:
                    tar.add(os.path.join(remote_dir, rel), arcname=rel)

    return FakeTransport


def _set(ui, page, **values):
    """Set settings fields through the UI and wait for them to be saved."""
    manager = system.manager.voice_training
    for key, value in values.items():
        widget = getattr(page, f'{key}_wgt')
        if key in COMBOS:
            vmt._pick(ui, widget, value)
        elif key == 'port':
            vmt._type_into(ui, widget.inner_widget, str(value))
        else:
            vmt._type_into(ui, widget.widget, value)
        ui.wait_until(lambda: manager.setting(key, None) == value,
                      message=f"{key} wasn't saved as {value!r}")


def _select(ui, voices):
    ui.click_tree_item_cell(voices.tree, vmt.VOICE, 0)
    item_id = vmt._voice_id()
    ui.wait_until(lambda: voices.get_selected_item_id() == item_id
                  and voices.config_widget.isVisible(),
                  message="The test voice wasn't selected")
    return item_id


def _follows(options, flag, value):
    return any(options[i:i + 2] == [flag, value]
               for i in range(len(options) - 1))
