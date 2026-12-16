import asyncio
import functools
import hashlib
import json
import os
import posixpath
import re
import shlex
import shutil
import tarfile
import tempfile
import traceback

from gui import system
from plugins.projects.utils.deploy_transport import SshTransport, shell_path
from utils import sql
from utils.helpers import BaseManager, display_message, set_module_type

TABLE = 'voice_models'
PROVIDER = 'trained_voice'
API_NAME = 'Trained voices'
BASE_MODEL = 'F5TTS_v1_Base'
WORKER_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'worker')
WORKER_FILES = ('setup.sh', 'worker.py')
POLL_SECONDS = {'Local': 3, 'Remote': 15}
LOG_TAIL_BYTES = 65536
EPOCH_PATTERN = re.compile(r'Epoch (\d+)/(\d+):\s*(\d+)%')
BUSY_STATUSES = {
    'installing': 'Installing environment',
    'preparing': 'Preparing',
    'fetching': 'Fetching results',
}
MIN_CLIPS = 10
INPUT_SCHEMA = [
    {
        'key': 'text',
        'text': 'Text',
        'type': 'text',
        'default': '',
        'num_lines': 2,
        'stretch_x': True,
    },
    {
        'key': 'speed',
        'text': 'Speed',
        'type': 'float',
        'default': 1.0,
        'minimum': 0.5,
        'maximum': 2.0,
    },
    {
        'key': 'nfe_step',
        'text': 'Steps',
        'type': 'integer',
        'default': 32,
        'minimum': 8,
        'maximum': 64,
        'tooltip': 'Fewer steps generate faster at some cost to quality.',
    },
]


async def stream(process, on_output):
    lines = []
    async for raw in process.stdout:
        line = raw.decode(errors='replace').rstrip('\n')
        lines.append(line)
        if on_output:
            on_output(line)
    if await process.wait() != 0:
        raise RuntimeError('\n'.join(lines[-20:]) or
                           f'Command exited with code {process.returncode}')
    return '\n'.join(lines)


class LocalRunner:
    """Runs worker commands on this machine, where job files already live."""
    where = 'Local'

    def __init__(self, work_dir):
        self.work_dir = work_dir
        self.work = shlex.quote(work_dir)

    async def run(self, command, on_output=None):
        os.makedirs(self.work_dir, exist_ok=True)
        process = await asyncio.create_subprocess_shell(
            command,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        return await stream(process, on_output)

    async def write(self, rel, data):
        path = os.path.join(self.work_dir, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(data)

    async def read(self, rel):
        path = os.path.join(self.work_dir, rel)
        if not os.path.isfile(path):
            return None
        with open(path, 'rb') as f:
            return f.read()

    async def list(self, rel_dir):
        path = os.path.join(self.work_dir, rel_dir)
        return set(os.listdir(path)) if os.path.isdir(path) else set()

    async def push(self, rel_dir, rels):
        pass

    async def pull(self, rel_dir, rels):
        pass


class RemoteRunner:
    """Runs worker commands over SSH, copying job files to and fro."""
    where = 'Remote'

    def __init__(self, transport, work_dir, local_work_dir):
        self.transport = transport
        self.work_dir = work_dir
        self.work = shell_path(work_dir)
        self.local_work_dir = local_work_dir

    async def run(self, command, on_output=None):
        return await self.transport.run(command, on_output)

    async def write(self, rel, data):
        await self.transport.write(posixpath.join(self.work_dir, rel), data)

    async def read(self, rel):
        return await self.transport.read(posixpath.join(self.work_dir, rel))

    async def list(self, rel_dir):
        files = await self.transport.list(
            posixpath.join(self.work_dir, rel_dir))
        return set(files)

    async def push(self, rel_dir, rels):
        """`rels` can be a dict of rel: local path, for files that live
        outside the local job dir."""
        if not rels:
            return
        local_dir = os.path.join(self.local_work_dir, rel_dir)
        if not isinstance(rels, dict):
            rels = {rel: os.path.join(local_dir, rel) for rel in rels}
        with tempfile.NamedTemporaryFile(suffix='.tar') as archive:
            with tarfile.open(archive.name, 'w') as tar:
                for rel, path in rels.items():
                    tar.add(path, arcname=rel)
            await self.transport.upload(
                posixpath.join(self.work_dir, rel_dir), archive.name)

    async def pull(self, rel_dir, rels):
        if not rels:
            return
        with tempfile.NamedTemporaryFile(suffix='.tar') as archive:
            await self.transport.download(
                posixpath.join(self.work_dir, rel_dir), rels, archive.name)
            with tarfile.open(archive.name) as tar:
                tar.extractall(
                    os.path.join(self.local_work_dir, rel_dir),
                    filter='data')


@set_module_type(module_type='Managers')
class VoiceTrainingManager(BaseManager):
    """Builds voice datasets from links and fine-tunes F5-TTS on them."""

    def __init__(self, system):
        sql.define_table(TABLE)
        super().__init__(
            system,
            table_name=TABLE,
            load_columns=['uuid', 'config'],
        )
        self.tasks = {}  # item id: running step
        self.watchers = {}  # item id: detached job poller
        self.downloads = {}  # item id: {url: [label, done, total]}

    def load(self):
        super().load()
        rows = sql.get_results(f"""
            SELECT id, json_extract(metadata, '$.status')
            FROM {TABLE}""")
        for item_id, status in rows:
            if status in ('processing', 'training'):
                self.watch(item_id)
            elif status in BUSY_STATUSES and item_id not in self.tasks:
                self.set_meta(item_id, status='interrupted')

    def delete(self, key, where_field='id'):
        item_uuid = sql.get_scalar(
            f"SELECT uuid FROM {TABLE} WHERE {where_field} = ?", (key,))
        sql.execute("""
            DELETE FROM models
            WHERE provider_plugin = ?
                AND json_extract(config, '$._model_name') = ?""",
            (PROVIDER, item_uuid))
        super().delete(key, where_field)
        system.manager.models.load()

    # ---- settings and state ----

    def setting(self, key, default=''):
        return system.manager.config.get(f'voice_training.{key}', default)

    def local_work_dir(self):
        return os.path.expanduser(
            self.setting('local_work_dir', '~/agentpilot_tts'))

    def runner(self, where):
        if where == 'Local':
            return LocalRunner(self.local_work_dir())
        host = self.setting('host')
        if not host:
            raise ValueError(
                'Set the SSH host in Settings > Voice training first')
        transport = SshTransport(
            host,
            port=self.setting('port', 22),
            user=self.setting('user') or None,
            identity=self.setting('identity_file') or None,
        )
        return RemoteRunner(
            transport,
            self.setting('remote_work_dir', '~/agentpilot_tts'),
            self.local_work_dir())

    def row(self, item_id):
        item_uuid, name, config, metadata = sql.get_results(f"""
            SELECT uuid, name, config, metadata
            FROM {TABLE} WHERE id = ?""", (item_id,))[0]
        return item_uuid, name, json.loads(config), json.loads(metadata)

    def meta(self, item_id):
        return self.row(item_id)[3]

    def set_meta(self, item_id, **values):
        metadata = {**self.meta(item_id), **values}
        sql.execute(f"UPDATE {TABLE} SET metadata = ? WHERE id = ?",
                    (json.dumps(metadata), item_id))

    def job_rel(self, item_id):
        return f'jobs/{self.row(item_id)[0]}'

    def job_dir(self, item_id):
        return os.path.join(self.local_work_dir(), self.job_rel(item_id))

    def log(self, item_id, line):
        os.makedirs(self.job_dir(item_id), exist_ok=True)
        with open(os.path.join(self.job_dir(item_id), 'log.txt'), 'a') as f:
            f.write(line + '\n')

    def log_lines(self, item_id, name):
        """The end of a log, keeping the last state of tqdm's \\r lines."""
        path = os.path.join(self.job_dir(item_id), name)
        if not os.path.isfile(path):
            return []
        with open(path, 'rb') as f:
            f.seek(max(0, os.path.getsize(path) - LOG_TAIL_BYTES))
            text = f.read().decode(errors='replace')
        lines = (line.rsplit('\r', 1)[-1] for line in text.split('\n'))
        return [line for line in lines if line.strip()]

    def status_text(self, item_id):
        meta = self.meta(item_id)
        lines = self.log_lines(item_id, 'log.txt')[-30:]
        if meta.get('job'):
            lines += [line for line in
                      self.log_lines(item_id, f"{meta['job']}.log")[-30:]
                      if not line.startswith('PROGRESS ')]
        return '\n'.join(lines)

    def progress(self, item_id):
        """(label, percent) of the item's state, percent None while busy
        without a known amount, or no bar at all."""
        meta = self.meta(item_id)
        status = meta.get('status', 'new')
        if status in BUSY_STATUSES:
            return BUSY_STATUSES[status], None
        if status == 'processing':
            for line in reversed(self.log_lines(item_id, 'process.log')):
                if line.startswith('PROGRESS '):
                    label, done, total = line[9:].rsplit('|', 2)
                    total = int(total)
                    return label, int(done) * 100 // total if total else None
            return 'Starting', None
        if status == 'training':
            for line in reversed(self.log_lines(item_id, 'train.log')):
                match = EPOCH_PATTERN.findall(line)
                if match:
                    epoch, epochs, percent = map(int, match[-1])
                    return (f'Training epoch {epoch}/{epochs}',
                            ((epoch - 1) * 100 + percent) // epochs)
            return 'Starting training', None
        return status.capitalize(), False

    def hf_token(self):
        for name, api in system.manager.apis.items():
            if name.lower().replace(' ', '') == 'huggingface':
                return api['api_key']
        return os.environ.get('HF_TOKEN', '')

    def refresh_page(self, item_id):
        from gui.gui_utils.helpers import find_main
        from plugins.voice_training.pages.voice_models import (
            Page_Voice_Training)
        for page in find_main().findChildren(Page_Voice_Training):
            if page.get_selected_item_id() == item_id:
                page.on_item_selected()

    # ---- steps ----

    def start(self, item_id, status, step):
        task = self.tasks.get(item_id)
        if task and not task.done():
            display_message('This voice is already busy', 'Busy', 'Warning')
            return
        self.tasks[item_id] = asyncio.ensure_future(
            self._run_step(item_id, status, step))

    async def _run_step(self, item_id, status, step):
        self.set_meta(item_id, status=status)
        self.log(item_id, f'--- {status} ---')
        try:
            status = await step(item_id)
        except Exception as e:
            self.log(item_id, f'Error: {traceback.format_exc()}')
            self.set_meta(item_id, status='failed')
            display_message(str(e), 'Voice training failed', 'Warning')
            return
        self.set_meta(item_id, status=status)

    async def ensure_env(self, item_id, runner):
        status = self.meta(item_id)['status']
        self.set_meta(item_id, status='installing')
        await self.install(item_id, runner)
        self.set_meta(item_id, status=status)

    async def install(self, item_id, runner):
        for name in WORKER_FILES:
            with open(os.path.join(WORKER_DIR, name), 'rb') as f:
                await runner.write(name, f.read())
        await runner.run(f'cd {runner.work} && sh setup.sh',
                         lambda line: self.log(item_id, line))

    # ---- sources ----

    def sources(self, item_id):
        return self.meta(item_id).get('sources', [])

    def add_sources(self, item_id, new):
        sources = self.sources(item_id)
        paths = {source['path'] for source in sources}
        sources += [source for source in new if source['path'] not in paths]
        self.set_meta(item_id, sources=sources)

    def add_files(self, item_id, paths):
        self.add_sources(item_id, [{
            'id': hashlib.sha1(path.encode()).hexdigest()[:12],
            'title': os.path.basename(path),
            'path': path,
        } for path in paths])

    def remove_sources(self, item_id, paths):
        self.set_meta(item_id, sources=[
            source for source in self.sources(item_id)
            if source['path'] not in paths])

    def add_urls(self, item_id, urls):
        downloads = self.downloads.setdefault(item_id, {})
        urls = [url for url in urls if url not in downloads]
        for url in urls:
            downloads[url] = ['Waiting', 0, 0]
        asyncio.ensure_future(self._download(item_id, urls))

    async def _download(self, item_id, urls):
        """Download links on this machine, adding each file as it lands."""
        downloads = self.downloads[item_id]
        runner = self.runner('Local')
        rel = self.job_rel(item_id)

        def on_output(url, line):
            if line.startswith('PROGRESS '):
                label, done, total = line[9:].rsplit('|', 2)
                downloads[url] = [label, int(done), int(total)]
            elif line.startswith('SOURCE '):
                self.add_sources(item_id, [json.loads(line[7:])])

        for url in urls:
            try:
                await self.install(item_id, runner)
                await runner.run(
                    f'cd {runner.work} && venv/bin/python worker.py '
                    f'download {rel} {shlex.quote(url)}',
                    functools.partial(on_output, url))
            except RuntimeError as e:
                self.log(item_id, f'Download failed: {url}\n{e}')
                display_message(f'Download failed: {url}',
                                'Voice training', 'Warning')
            downloads.pop(url)

    async def launch(self, item_id, runner, job, command):
        """Start `command` detached from the app, so it survives a restart,
        and watch it."""
        rel = self.job_rel(item_id)
        script = f'{command}; echo $? > {rel}/{job}.exit'
        await runner.run(
            f'cd {runner.work} || exit 1; rm -f {rel}/{job}.exit; '
            f'setsid nohup sh -c {shlex.quote(script)} '
            f'> {rel}/{job}.log 2>&1 < /dev/null & echo $! > {rel}/{job}.pid')
        self.set_meta(item_id, job=job, job_on=runner.where)
        self.log(item_id, f'Started {job} on the {runner.where.lower()} '
                          'machine')
        self.watch(item_id)

    def process(self, item_id):
        self.start(item_id, 'preparing', self._process)

    async def _process(self, item_id):
        config = self.row(item_id)[2]
        sources = self.sources(item_id)
        if not sources:
            raise ValueError('Add at least one file to process')
        missing = [s['path'] for s in sources if not os.path.isfile(s['path'])]
        if missing:
            raise ValueError('These files no longer exist:\n'
                             + '\n'.join(missing))
        token = ''
        if config.get('diarize', True):
            token = self.hf_token()
            if not token:
                raise ValueError(
                    'Speaker separation needs a Hugging Face token: add a '
                    '"HuggingFace" API key, and accept the terms of '
                    'pyannote/speaker-diarization-community-1')

        runner = self.runner(self.setting('processing_on', 'Local'))
        await self.ensure_env(item_id, runner)
        rel = self.job_rel(item_id)
        files = {s['id']: s['path'] for s in sources}
        if runner.where == 'Remote':
            files = {s['id']: f"raw/{s['id']}{os.path.splitext(s['path'])[1]}"
                     for s in sources}
            uploaded = await runner.list(f'{rel}/raw')
            await runner.push(rel, {
                files[s['id']]: s['path'] for s in sources
                if posixpath.basename(files[s['id']]) not in uploaded})
        options = {
            'sources': [{'id': s['id'], 'title': s['title'],
                         'file': files[s['id']]} for s in sources],
            'isolate_vocals': config.get('isolate_vocals', True),
            'diarize': config.get('diarize', True),
            'whisper_model': config.get('whisper_model', 'large-v3-turbo'),
            'language': config.get('language', ''),
            'max_duration': config.get('max_clip_length', 15),
        }
        await runner.write(f'{rel}/options.json',
                           json.dumps(options).encode())
        if token:
            token_rel = f'{rel}/hf_token'
            await runner.run(f'cd {runner.work} && rm -f {token_rel} && '
                             f'(umask 077; touch {token_rel})')
            await runner.write(token_rel, token.encode())
        await self.launch(item_id, runner, 'process',
                          f'venv/bin/python worker.py process {rel}')
        return 'processing'

    async def _finish_process(self, item_id):
        runner = self.runner(self.meta(item_id)['job_on'])
        rel = self.job_rel(item_id)
        clips = await runner.list(f'{rel}/clips')
        await runner.pull(
            rel, ['manifest.json'] + [f'clips/{name}' for name in clips])
        with open(os.path.join(self.job_dir(item_id), 'manifest.json')) as f:
            self.apply_manifest(item_id, json.load(f))
        return 'processed'

    def apply_manifest(self, item_id, manifest):
        """Fill the speaker and transcript lists, keeping the main speaker
        of each source and the clips that pass the filters."""
        config = self.row(item_id)[2]
        min_length = config.get('min_clip_length', 2.0)
        min_confidence = config.get('min_confidence', 0.6)

        speakers = {}
        for clip in manifest['clips']:
            speaker = speakers.setdefault(clip['speaker'], {
                'speaker': clip['speaker'].split(':', 1)[1],
                'source': manifest['sources'][clip['source']],
                'source_id': clip['source'],
                'key': clip['speaker'],
                'count': 0,
                'seconds': 0.0,
                'sample': clip['file'],
                'sample_confidence': -1,
            })
            speaker['count'] += 1
            speaker['seconds'] += clip['duration']
            if 3 <= clip['duration'] <= 10 \
                    and clip['confidence'] > speaker['sample_confidence']:
                speaker['sample'] = clip['file']
                speaker['sample_confidence'] = clip['confidence']

        main_speakers = {}
        for speaker in speakers.values():
            best = main_speakers.get(speaker['source_id'])
            if best is None or speaker['seconds'] > best['seconds']:
                main_speakers[speaker['source_id']] = speaker

        config['speakers.data'] = [
            {
                'include': speaker is main_speakers[speaker['source_id']],
                'speaker': speaker['speaker'],
                'source': speaker['source'],
                'clips': str(speaker['count']),
                'minutes': f"{speaker['seconds'] / 60:.1f}",
                'key': speaker['key'],
                'sample': speaker['sample'],
            }
            for speaker in sorted(speakers.values(),
                                  key=lambda s: -s['seconds'])
        ]
        config['clips.data'] = [
            {
                'include': (clip['duration'] >= min_length
                            and clip['confidence'] >= min_confidence),
                'text': clip['text'],
                'seconds': f"{clip['duration']:.1f}",
                'confidence': f"{clip['confidence']:.2f}",
                'speaker': clip['speaker'],
                'file': clip['file'],
            }
            for clip in manifest['clips']
        ]
        sql.execute(f"UPDATE {TABLE} SET config = ? WHERE id = ?",
                    (json.dumps(config), item_id))
        self.refresh_page(item_id)

    def selected_clips(self, config):
        speakers = {s['key'] for s in config.get('speakers.data', [])
                    if s.get('include')}
        return [c for c in config.get('clips.data', [])
                if c.get('include') and c['speaker'] in speakers
                and c['text'].strip()]

    def train(self, item_id, resume=False):
        """Fine-tune on the selected clips, or with `resume` carry on from
        the last checkpoint."""
        self.start(item_id, 'preparing',
                   functools.partial(self._train, resume=resume))

    async def _train(self, item_id, resume):
        item_uuid, _, config, _ = self.row(item_id)
        clips = self.selected_clips(config)
        if len(clips) < MIN_CLIPS:
            raise ValueError(
                f'Only {len(clips)} clips are included, at least '
                f'{MIN_CLIPS} are needed')
        minutes = sum(float(c['seconds']) for c in clips) / 60
        self.log(item_id, f'Training on {len(clips)} clips, '
                          f'{minutes:.1f} minutes')
        refs = [c for c in clips if 3 <= float(c['seconds']) <= 10] or clips
        ref = max(refs, key=lambda c: float(c['confidence']))

        where = self.setting('training_on', 'Remote')
        runner = self.runner(where)
        await self.ensure_env(item_id, runner)
        rel = self.job_rel(item_id)
        metadata = '\n'.join(
            f"{c['file']}|{' '.join(c['text'].replace('|', ' ').split())}"
            for c in clips)
        await runner.write(f'{rel}/metadata.csv', metadata.encode())
        uploaded = await runner.list(f'{rel}/clips')
        await runner.push(rel, [c['file'] for c in clips
                                if posixpath.basename(c['file'])
                                not in uploaded])

        dataset = f'ap_{item_uuid[:8]}'
        await runner.run(
            f'cd {runner.work} && '
            f'venv/bin/python worker.py prepare {rel} {dataset}',
            lambda line: self.log(item_id, line))

        fresh = '' if resume else f'rm -rf F5-TTS/ckpts/{dataset}; '
        command = (
            'MP=$(command -v nvidia-smi >/dev/null '
            '&& echo --mixed_precision=fp16); '
            f'{fresh}'
            'venv/bin/accelerate launch $MP '
            'F5-TTS/src/f5_tts/train/finetune_cli.py '
            f'--exp_name {BASE_MODEL} --dataset_name {dataset} '
            '--finetune --tokenizer pinyin '
            f"--learning_rate {float(config.get('learning_rate', '1e-5'))} "
            f"--batch_size_per_gpu {config.get('batch_size', 3200)} "
            '--batch_size_type frame --max_samples 64 '
            f"--epochs {config.get('epochs', 100)} "
            f"--num_warmup_updates {config.get('warmup_updates', 200)} "
            '--save_per_updates 100000 --keep_last_n_checkpoints 0 '
            '--last_per_updates 200 '
            f'&& venv/bin/python worker.py prune '
            f'F5-TTS/ckpts/{dataset}/model_last.pt {rel}/model.safetensors'
        )
        self.set_meta(item_id, ref_clip=ref['file'], ref_text=ref['text'])
        await self.launch(item_id, runner, 'train', command)
        return 'training'

    def stop(self, item_id):
        asyncio.ensure_future(self._stop(item_id))

    async def _stop(self, item_id):
        meta = self.meta(item_id)
        if meta.get('status') not in ('processing', 'training'):
            return
        runner = self.runner(meta['job_on'])
        rel = self.job_rel(item_id)
        await runner.run(f'cd {runner.work} && '
                         f"kill -TERM -- -$(cat {rel}/{meta['job']}.pid) "
                         '|| true')
        watcher = self.watchers.pop(item_id, None)
        if watcher:
            watcher.cancel()
        self.set_meta(item_id, status='stopped')
        self.log(item_id, f"Stopped {meta['job']}")

    def watch(self, item_id):
        watcher = self.watchers.get(item_id)
        if watcher and not watcher.done():
            return
        self.watchers[item_id] = asyncio.ensure_future(self._watch(item_id))

    async def _watch(self, item_id):
        meta = self.meta(item_id)
        job = meta['job']
        runner = self.runner(meta['job_on'])
        rel = self.job_rel(item_id)
        while True:
            try:
                if runner.where == 'Remote':
                    tail = await runner.run(
                        f'cd {runner.work} && '
                        f'tail -c {LOG_TAIL_BYTES} {rel}/{job}.log')
                    with open(os.path.join(self.job_dir(item_id),
                                           f'{job}.log'), 'w') as f:
                        f.write(tail + '\n')
                exit_code = await runner.read(f'{rel}/{job}.exit')
            except (RuntimeError, OSError) as e:
                self.log(item_id, f'Checking {job} failed, retrying: {e}')
                exit_code = None
            if exit_code is not None:
                break
            await asyncio.sleep(POLL_SECONDS[runner.where])

        if exit_code.strip() != b'0':
            self.set_meta(item_id, status='failed')
            self.log(item_id, f'{job.capitalize()} failed, see {job}.log')
            display_message(f'{job.capitalize()} failed, see its log',
                            'Voice training failed', 'Warning')
            return
        finish = self._finish_process if job == 'process' \
            else self._finish_training
        self.start(item_id, 'fetching', finish)

    async def _finish_training(self, item_id):
        meta = self.meta(item_id)
        model_on = self.setting('inference_on', 'Local')
        rel = self.job_rel(item_id)
        if meta['job_on'] == 'Remote' and model_on == 'Local':
            self.log(item_id, 'Downloading model')
            await self.runner('Remote').pull(rel, ['model.safetensors'])
        elif meta['job_on'] == 'Local' and model_on == 'Remote':
            self.log(item_id, 'Uploading model')
            await self.runner('Remote').push(
                rel, ['model.safetensors', meta['ref_clip']])
        await self.ensure_env(item_id, self.runner(model_on))
        shutil.rmtree(os.path.join(self.job_dir(item_id), 'outputs'),
                      ignore_errors=True)
        self.set_meta(item_id, model_on=model_on)
        self.register_model(item_id)
        self.log(item_id, 'Trained: pick it as an AUDIO model, e.g. in an '
                          "agent's Voice tab")
        return 'trained'

    def register_model(self, item_id):
        item_uuid, name, _, _ = self.row(item_id)
        api_id = sql.get_scalar(
            "SELECT id FROM apis WHERE name = ?", (API_NAME,))
        if api_id is None:
            sql.execute("INSERT INTO apis (name, provider_plugin) "
                        "VALUES (?, ?)", (API_NAME, PROVIDER))
            api_id = sql.get_scalar(
                "SELECT id FROM apis WHERE name = ?", (API_NAME,))
            system.manager.apis.load()
        sql.execute("""
            DELETE FROM models
            WHERE provider_plugin = ?
                AND json_extract(config, '$._model_name') = ?""",
            (PROVIDER, item_uuid))
        sql.execute("""
            INSERT INTO models
                (name, kind, api_id, provider_plugin, config, metadata)
            VALUES (?, 'AUDIO', ?, ?, ?, ?)""",
            (name, api_id, PROVIDER,
             json.dumps({'_model_name': item_uuid}),
             json.dumps({'input_schema': INPUT_SCHEMA})))
        system.manager.models.load()

    async def generate(self, item_uuid, text, speed=1.0, nfe_step=32):
        """Speak `text` with a trained voice, return the local wav path."""
        item_id = sql.get_scalar(
            f"SELECT id FROM {TABLE} WHERE uuid = ?", (item_uuid,))
        if item_id is None:
            raise ValueError('This trained voice was deleted')
        meta = self.meta(item_id)
        if 'model_on' not in meta:
            raise ValueError('This voice has not finished training')
        runner = self.runner(meta['model_on'])
        rel = self.job_rel(item_id)
        name = hashlib.md5(
            f'{text}|{speed}|{nfe_step}'.encode()).hexdigest()[:16] + '.wav'
        local_path = os.path.join(self.job_dir(item_id), 'outputs', name)
        if os.path.isfile(local_path):
            return local_path
        await runner.run(
            f'cd {runner.work} && venv/bin/f5-tts_infer-cli '
            f'-m {BASE_MODEL} -p {rel}/model.safetensors '
            f"-r {rel}/{meta['ref_clip']} -s {shlex.quote(meta['ref_text'])} "
            f'-t {shlex.quote(text)} --speed {speed} --nfe_step {nfe_step} '
            f'-o {rel}/outputs -w {name}')
        await runner.pull(rel, [f'outputs/{name}'])
        return local_path
