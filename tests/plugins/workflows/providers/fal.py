import asyncio
import json
import os
from types import SimpleNamespace

from gui import system
from plugins.workflows.providers import fal as fal_module
from utils import sql

MODEL_KEY = ('fal', 'IMAGE', 'fal-ai/zz-model')
MEDIA = json.dumps({'url': 'http://zz.invalid/in.png',
                    'local_path': '/tmp/zz_in.png'})
SYNCED = ('zz-img', 'zz-nocat', 'zz-cat-a', 'zz-cat-b', 'qwen-3-tts-zz',
          'zz-missing', 'zz-empty', 'zz-noschema', 'zz-bad')


def _await(ui, coro, timeout=30):
    loop = ui.run_on_main(asyncio.get_event_loop)
    return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout)


class _Status:
    def __init__(self, position=None):
        self.position = position


class Queued(_Status):
    pass


class InProgress(_Status):
    pass


class Completed(_Status):
    pass


def _schemas(*properties):
    return {'openapi': {'components': {'schemas': {
        'ZzInput': {'properties': {p: {'type': 'string'} for p in properties},
                    'x-fal-order-properties': list(properties)},
        'ZzOutput': {'type': 'object', 'title': 'Out'},
    }}}}


def _entry(endpoint_id, category, schemas=True):
    return {'endpoint_id': endpoint_id, 'metadata': {'category': category},
            **(_schemas('prompt', 'seed') if schemas else {})}


def _synced_rows():
    return {row[0]: (row[1], row[2], json.loads(row[3]), json.loads(row[4]))
            for row in sql.get_results(
                "SELECT name, kind, provider_plugin, config, metadata "
                f"FROM models WHERE name IN ({','.join('?' * len(SYNCED))})",
                SYNCED)}


def _fake_client(calls, statuses=(), result=None):
    statuses = list(statuses)

    async def submit_async(model_name, arguments):
        calls.append(('submit', model_name, arguments))
        return SimpleNamespace(request_id='zz-req')

    async def status_async(model_name, request_id):
        calls.append(('status', model_name, request_id))
        return statuses.pop(0)

    async def result_async(model_name, request_id):
        calls.append(('result', model_name, request_id))
        return result

    async def upload_file_async(path):
        calls.append(('upload', path))
        return 'http://zz.invalid/cdn/file.png'

    return SimpleNamespace(
        Queued=Queued, InProgress=InProgress, Completed=Completed,
        submit_async=submit_async, status_async=status_async,
        result_async=result_async, upload_file_async=upload_file_async)


async def _no_sleep(seconds):
    pass


def test_fal_requests(main, ui):
    provider = system.manager.providers['fal']
    models = system.manager.models
    old_client = fal_module.fal_client
    old_asyncio = fal_module.asyncio
    old_key = os.environ.get('FAL_API_KEY')
    calls = []
    try:
        fal_module.asyncio = SimpleNamespace(sleep=_no_sleep)

        with ui.feature('Plugins/workflows/Providers/fal/run_model()'):
            fal_module.fal_client = _fake_client(calls)
            ui.run_on_main(lambda: models.__setitem__(MODEL_KEY, {
                'api_key': 'zz-fal-key', 'api_base': 'x', 'num_images': 2}))
            queued = _await(ui, provider.run_model({
                'provider': 'fal', 'kind': 'IMAGE',
                '_model_name': 'fal-ai/zz-model',
                'model_params': {'image_url': MEDIA, 'prompt': 'p',
                                 'image_urls': [MEDIA, 'http://zz.invalid/b']},
            }))
            assert [json.loads(m) for m in queued] == [{
                'request_id': 'zz-req', 'model_name': 'fal-ai/zz-model',
                'provider': 'fal', 'status': 'queued'}]
            assert calls == [('submit', 'fal-ai/zz-model', {
                'image_url': 'http://zz.invalid/in.png', 'prompt': 'p',
                'image_urls': ['http://zz.invalid/in.png',
                               'http://zz.invalid/b'],
                'num_images': 2})], calls
            assert os.environ['FAL_API_KEY'] == 'zz-fal-key'
            ui.run_on_main(lambda: models.__setitem__(
                MODEL_KEY, {'api_key': 'NA'}))
            try:
                _await(ui, provider.run_model({
                    'provider': 'fal', 'kind': 'IMAGE',
                    '_model_name': 'fal-ai/zz-model'}))
            except ValueError as e:
                assert 'not set' in str(e), str(e)
            else:
                raise AssertionError("A missing API key didn't raise")

        with ui.feature(
                'Plugins/workflows/Providers/fal/get_request_status()'):
            fal_module.fal_client = _fake_client(calls, [
                Queued(3), InProgress(), Completed(), object()])
            statuses = [_await(ui, provider.get_request_status('m', 'r'))
                        for _ in range(4)]
            assert statuses == [
                {'status': 'queued', 'position': 3},
                {'status': 'in_progress'}, {'status': 'completed'},
                {'status': 'unknown'}], statuses

        with ui.feature(
                'Plugins/workflows/Providers/fal/get_request_result()'):
            fal_module.fal_client = _fake_client(calls, result={
                'images': [{'url': 'http://zz.invalid/1.png'},
                           {'url': 'http://zz.invalid/2.png'}],
                'video': {'url': 'http://zz.invalid/v.mp4'},
                'seed': 7,
            })
            assert _await(ui, provider.get_request_result('m', 'r')) == [
                'http://zz.invalid/1.png', 'http://zz.invalid/2.png',
                'http://zz.invalid/v.mp4']
            fal_module.fal_client = _fake_client(calls, result={})
            assert _await(ui, provider.get_request_result('m', 'r')) == []
            fal_module.fal_client = _fake_client(
                calls, result={'audio_url': 'http://zz.invalid/a.mp3'})
            try:
                _await(ui, provider.get_request_result('m', 'r'))
            except NotImplementedError:
                pass
            else:
                raise AssertionError("An unknown result type didn't raise")

        with ui.feature(
                'Plugins/workflows/Providers/fal/get_transcription_result()'):
            calls.clear()
            fal_module.fal_client = _fake_client(
                calls, [InProgress(), Completed()],
                result={'custom_voice_id': 'v1'})
            assert _await(ui, provider.get_transcription_result(
                'fal-ai/zz-clone', 'r9')) == {'custom_voice_id': 'v1'}
            assert [c[0] for c in calls] == ['status', 'status', 'result']

        with ui.feature('Plugins/workflows/Providers/fal/upload_file()'):
            calls.clear()
            assert _await(ui, provider.upload_file('/tmp/zz.png')) == (
                'http://zz.invalid/cdn/file.png')
            assert calls == [('upload', '/tmp/zz.png')]

        with ui.feature(
                'Plugins/workflows/Providers/fal/get_model_parameters()'):
            try:
                provider.get_model_parameters({})
            except NotImplementedError:
                pass
            else:
                raise AssertionError("get_model_parameters didn't raise")
    finally:
        fal_module.fal_client = old_client
        fal_module.asyncio = old_asyncio
        if old_key is None:
            os.environ.pop('FAL_API_KEY', None)
        else:
            os.environ['FAL_API_KEY'] = old_key
        ui.run_on_main(lambda: models.pop(MODEL_KEY, None))


def test_fal_sync_models(main, ui):
    provider = system.manager.providers['fal']
    old_asyncio = fal_module.asyncio
    old_display = fal_module.display_message
    shown = []
    requests = []

    def fetcher(responses):
        async def fetch(params):
            requests.append(params)
            return responses(params)
        return fetch

    def targeted(params):
        found = {
            'fal-ai/zz-img': [_entry('fal-ai/zz-img', 'text-to-image')],
            'fal-ai/zz-empty': [],
            'fal-ai/zz-nocat': [_entry('fal-ai/zz-nocat', '')],
            'fal-ai/zz-noschema': [_entry('fal-ai/zz-noschema',
                                          'text-to-image', schemas=False)],
        }
        endpoint = params['endpoint_id']
        if endpoint not in found:
            return 404, 'not found'
        return 200, json.dumps({'models': found[endpoint]})

    def catalog(params):
        if 'endpoint_id' in params:
            parent = params['endpoint_id']
            category = ('unknown' if 'qwen' in parent else 'text-to-video')
            return 200, json.dumps({'models': [_entry(parent, category)]})
        if params['category'] != 'text-to-image':
            return 200, json.dumps({'models': [], 'has_more': False})
        if params.get('cursor') is None:
            return 200, json.dumps({
                'models': [_entry('fal-ai/zz-cat-a', 'text-to-image')],
                'has_more': True, 'next_cursor': 'c2'})
        return 200, json.dumps({'models': [
            _entry('fal-ai/zz-cat-b/sub', 'text-to-image', schemas=False)
            | {'openapi': {}},
            _entry('fal-ai/qwen-3-tts-zz/voice', 'text-to-speech')
            | {'openapi': {}},
            _entry('fal-ai/zz-bad', 'weird'),
        ], 'has_more': False})

    try:
        fal_module.asyncio = SimpleNamespace(sleep=_no_sleep)
        fal_module.display_message = lambda **kw: shown.append(kw)

        with ui.feature(
                'Plugins/workflows/Providers/fal/sync_models()/chosen models'):
            provider._fetch_models = fetcher(targeted)
            names = ['fal-ai/zz-img', 'fal-ai/zz-missing', 'fal-ai/zz-empty',
                     'fal-ai/zz-nocat', 'fal-ai/zz-noschema']
            _await(ui, provider.sync_models(model_names=names,
                                            default_kind='AUDIO'))
            assert [r['endpoint_id'] for r in requests] == names, requests
            rows = _synced_rows()
            assert set(rows) == {'zz-img', 'zz-nocat'}, rows
            kind, plugin, config, metadata = rows['zz-img']
            assert (kind, plugin, config) == (
                'IMAGE', 'fal', {'_model_name': 'fal-ai/zz-img'}), rows
            assert [f['key'] for f in metadata['input_schema']] == [
                'prompt', 'seed'], metadata
            assert metadata['output_schema'] == {'type': 'object',
                                                 'title': 'Out'}
            assert rows['zz-nocat'][0] == 'AUDIO', rows
            assert not shown, shown

        with ui.feature('Plugins/workflows/Providers/fal/sync_models()'):
            requests.clear()
            provider._fetch_models = fetcher(catalog)
            _await(ui, provider.sync_models(), timeout=60)
            categories = {r.get('category') for r in requests}
            assert {'text-to-image', 'text-to-speech', '3d-to-3d'} <= (
                categories), categories
            rows = _synced_rows()
            assert rows['zz-cat-a'][:3] == (
                'IMAGE', 'fal', {'_model_name': 'fal-ai/zz-cat-a'}), rows
            assert 'zz-bad' not in rows, "A model without a kind was added"
            assert not shown, shown

        with ui.feature(
                'Plugins/workflows/Providers/fal/sync_models()/schema fallback'):
            assert rows.get('zz-cat-b', ())[:3] == (
                'VIDEO', 'fal', {'_model_name': 'fal-ai/zz-cat-b'}), rows
            assert rows.get('qwen-3-tts-zz', [None])[0] == 'AUDIO', (
                f"The Qwen TTS kind patch wasn't applied: {sorted(rows)}")

        with ui.feature('Plugins/workflows/Providers/fal/sync_models()/errors'):
            provider._fetch_models = fetcher(lambda params: (500, 'zz down'))
            _await(ui, provider.sync_models())
            _await(ui, provider.sync_models(model_names=['x']))
            assert [s['title'] for s in shown] == ['FalAI model sync error'], (
                shown)
            assert 'zz down' in shown[0]['message'], shown

            async def broken(params):
                raise RuntimeError('zz broken')
            provider._fetch_models = broken
            _await(ui, provider.sync_models(model_names=['x']))
            assert len(shown) == 2 and 'zz broken' in shown[1]['message'], (
                shown)
    finally:
        vars(provider).pop('_fetch_models', None)
        fal_module.asyncio = old_asyncio
        fal_module.display_message = old_display
        sql.execute(
            "DELETE FROM models WHERE provider_plugin = 'fal' AND "
            f"name IN ({','.join('?' * len(SYNCED))})", SYNCED)
