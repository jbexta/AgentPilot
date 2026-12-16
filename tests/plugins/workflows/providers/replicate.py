import asyncio
import json
import os
import shutil
import tempfile
from types import SimpleNamespace

from gui import system
from gui.tests import _load_mirror
from plugins.workflows.providers import replicate as replicate_module

P = 'Plugins/workflows/Providers/replicate'
MEDIA = json.dumps({'url': 'http://zz.invalid/in.png',
                    'local_path': '/tmp/zz_in.png'})
MODEL_KEYS = [('replicate', 'IMAGE', 'zz/model:v1'),
              ('replicate', 'IMAGE', 'zz/model')]
CATALOG = 'https://api.replicate.com/v1/models'


def _helpers():
    return _load_mirror('plugins.workflows.providers.__init__')


def _prediction(status, output=None, error=None):
    return SimpleNamespace(id='zz-pred', status=status, output=output,
                           error=error)


def _fake_replicate(calls, predictions=()):
    predictions = list(predictions)

    class Predictions:
        def create(self, **kwargs):
            calls.append(('create', kwargs))
            return SimpleNamespace(id='zz-pred')

        def get(self, prediction_id):
            calls.append(('get', prediction_id))
            return predictions.pop(0)

    class Files:
        def create(self, file, filename):
            calls.append(('file', filename, file.read()))
            return SimpleNamespace(urls={'get': 'http://zz.invalid/f'})

    def client(api_token):
        calls.append(('client', api_token))
        return SimpleNamespace(predictions=Predictions(), files=Files())

    return SimpleNamespace(Client=client)


def _model(name, output, input_props=None, version='ver1', schemas=None,
           openapi=True):
    components = dict(schemas or {})
    if input_props is not None:
        components['Input'] = {'properties': input_props,
                               'required': ['prompt']}
    components['Output'] = {'type': 'string', 'format': 'uri'}
    latest = None
    if version:
        latest = {'id': version, 'openapi_schema': (
            {'components': {'schemas': components}} if openapi else None)}
    return {'owner': 'zz', 'name': name, 'description': f'{name} desc',
            'run_count': 3, 'latest_version': latest,
            'default_example': None if output is None else {'output': output}}


PROMPT = {'prompt': {'type': 'string', 'title': 'Prompt'}}
CATALOG_MODELS = {
    'zz-rep-img': _model('zz-rep-img', 'https://zz.invalid/o.png', {
        **PROMPT,
        'aspect_ratio': {'allOf': [
            {'$ref': '#/components/schemas/aspect_ratio'}],
            'default': '1:1'},
        'duration': {'type': 'integer', 'minimum': -1, 'maximum': 10,
                     'default': 5},
    }, schemas={'aspect_ratio': {'type': 'string',
                                 'enum': ['1:1', '16:9']}}),
    'zz-rep-text': _model('zz-rep-text', ['a', 'b'], PROMPT),
    'zz-rep-wrapped': _model('zz-rep-wrapped', {'output': {
        'bass': 'https://zz.invalid/a.mp3',
        'drums': 'https://zz.invalid/b.mp3'}}, PROMPT),
    'zz-rep-mixed': _model('zz-rep-mixed', [
        'https://zz.invalid/a.png', 'https://zz.invalid/b.mp4'], PROMPT),
    'zz-rep-nover': _model('zz-rep-nover', 'https://zz.invalid/o.png',
                           PROMPT, version=None),
    'zz-rep-noschema': _model('zz-rep-noschema', 'https://zz.invalid/o.png',
                              PROMPT, openapi=False),
    'zz-rep-noinput': _model('zz-rep-noinput', 'https://zz.invalid/o.png'),
    'zz-rep-nooutput': _model('zz-rep-nooutput', None, PROMPT),
}


def _provider():
    return replicate_module.ReplicateProvider(system.manager.providers)


def test_replicate_requests(main, ui):
    h = _helpers()
    provider = _provider()
    models = system.manager.models
    old_client = replicate_module.replicate
    old_asyncio = replicate_module.asyncio
    old_aiohttp = replicate_module.aiohttp
    old_token = os.environ.get('REPLICATE_API_TOKEN')
    tmp = tempfile.mkdtemp()
    calls = []
    try:
        replicate_module.asyncio = SimpleNamespace(
            sleep=h.no_sleep, to_thread=asyncio.to_thread)

        with ui.feature(f'{P}/run_model()'):
            replicate_module.replicate = _fake_replicate(calls)
            for key in MODEL_KEYS:
                ui.run_on_main(lambda key=key: models.__setitem__(key, {
                    'api_key': 'zz-rep-key', 'api_base': 'x', 'n': 2}))
            queued = h.run(ui, provider.run_model({
                'provider': 'replicate', 'kind': 'IMAGE',
                '_model_name': 'zz/model:v1',
                'model_params': {'image': MEDIA, 'prompt': 'p',
                                 'images': [MEDIA, 'http://zz.invalid/b']},
            }))
            assert [json.loads(m) for m in queued] == [{
                'request_id': 'zz-pred', 'model_name': 'zz/model:v1',
                'provider': 'replicate', 'status': 'queued'}]
            assert calls == [('client', 'zz-rep-key'), ('create', {
                'version': 'v1', 'input': {
                    'image': 'http://zz.invalid/in.png', 'prompt': 'p',
                    'images': ['http://zz.invalid/in.png',
                               'http://zz.invalid/b'],
                    'n': 2}})], calls
            assert os.environ['REPLICATE_API_TOKEN'] == 'zz-rep-key'
            calls.clear()
            list(h.run(ui, provider.run_model({
                'provider': 'replicate', 'kind': 'IMAGE',
                '_model_name': 'zz/model'})))
            assert calls[-1] == ('create', {'model': 'zz/model',
                                            'input': {'n': 2}}), calls
            ui.run_on_main(lambda: models.__setitem__(
                MODEL_KEYS[0], {'api_key': 'NA'}))
            h.expect_error(lambda: h.run(ui, provider.run_model({
                'provider': 'replicate', 'kind': 'IMAGE',
                '_model_name': 'zz/model:v1'})), ValueError, 'not set')

        with ui.feature(f'{P}/get_request_status()'):
            raw = ['starting', 'queued', 'processing', 'succeeded',
                   'failed', 'canceled', 'zz-weird']
            replicate_module.replicate = _fake_replicate(
                calls, [_prediction(s) for s in raw])
            statuses = [h.run(ui, provider.get_request_status('m', 'r'))
                        ['status'] for _ in raw]
            assert statuses == [
                'queued', 'queued', 'in_progress', 'completed', 'failed',
                'failed', 'unknown'], statuses

        with ui.feature(f'{P}/get_request_result()'):
            outputs = [
                ['http://zz.invalid/1.png',
                 SimpleNamespace(url='http://zz.invalid/2.png'), 7],
                'http://zz.invalid/3.png',
                SimpleNamespace(url='http://zz.invalid/4.png'),
                None,
            ]
            replicate_module.replicate = _fake_replicate(
                calls, [_prediction('succeeded', o) for o in outputs])
            results = [h.run(ui, provider.get_request_result('m', 'r'))
                       for _ in outputs]
            assert results == [
                ['http://zz.invalid/1.png', 'http://zz.invalid/2.png'],
                ['http://zz.invalid/3.png'], ['http://zz.invalid/4.png'],
                []], results

        with ui.feature(f'{P}/get_result()'):
            content = bytes(range(256)) * 40
            replicate_module.aiohttp = h.fake_aiohttp(
                calls, lambda method, url: h.Response(content=content))
            replicate_module.replicate = _fake_replicate(calls, [
                _prediction('starting'),
                _prediction('succeeded', [
                    SimpleNamespace(url='http://zz.invalid/o.png')])])
            calls.clear()
            chunks = list(h.run(ui, provider.get_result('m', 'zz-pred')))
            assert b''.join(chunks) == content and len(chunks[0]) == 8192, (
                [len(c) for c in chunks])
            assert ('get', 'http://zz.invalid/o.png', {}) in calls, calls
            replicate_module.replicate = _fake_replicate(
                calls, [_prediction('failed', error='zz err')])
            h.expect_error(lambda: h.run(ui, provider.get_result('m', 'r')),
                           ValueError, 'Prediction failed: zz err')
            replicate_module.replicate = _fake_replicate(
                calls, [_prediction('succeeded', {'seed': 1})])
            h.expect_error(lambda: h.run(ui, provider.get_result('m', 'r')),
                           ValueError, 'Could not find media URL')

        with ui.feature(f'{P}/get_transcription_result()'):
            replicate_module.replicate = _fake_replicate(calls, [
                _prediction('processing'),
                _prediction('succeeded', {'text': 'zz hi'})])
            assert h.run(ui, provider.get_transcription_result(
                'm', 'r')) == {'text': 'zz hi'}
            replicate_module.replicate = _fake_replicate(
                calls, [_prediction('canceled', error='zz stop')])
            h.expect_error(
                lambda: h.run(ui, provider.get_transcription_result('m', 'r')),
                ValueError, 'Prediction canceled: zz stop')

        with ui.feature(f'{P}/upload_file()'):
            path = os.path.join(tmp, 'zz up.png')
            with open(path, 'wb') as f:
                f.write(b'zz-bytes')
            provider._get_api_key = lambda: 'zz-upload-key'
            replicate_module.replicate = _fake_replicate(calls)
            calls.clear()
            assert h.run(ui, provider.upload_file(path)) == (
                'http://zz.invalid/f')
            assert calls == [('client', 'zz-upload-key'),
                             ('file', 'zz up.png', b'zz-bytes')], calls

        with ui.feature(f'{P}/media_probe_headers()'):
            assert provider.media_probe_headers() == {
                'Authorization': 'Bearer zz-upload-key'}
    finally:
        replicate_module.replicate = old_client
        replicate_module.asyncio = old_asyncio
        replicate_module.aiohttp = old_aiohttp
        if old_token is None:
            os.environ.pop('REPLICATE_API_TOKEN', None)
        else:
            os.environ['REPLICATE_API_TOKEN'] = old_token
        for key in MODEL_KEYS:
            ui.run_on_main(lambda key=key: models.pop(key, None))
        shutil.rmtree(tmp, ignore_errors=True)


def test_replicate_sync_models(main, ui):
    h = _helpers()
    provider = _provider()
    old_asyncio = replicate_module.asyncio
    old_aiohttp = replicate_module.aiohttp
    old_display = replicate_module.display_message
    snapshot = h.snapshot_api('Replicate')
    shown = []
    calls = []

    def catalog(method, url):
        names = list(CATALOG_MODELS)
        if url == CATALOG:
            return h.Response(json.dumps({
                'results': [CATALOG_MODELS[n] for n in names[:4]],
                'next': f'{CATALOG}?cursor=2'}))
        if url == f'{CATALOG}?cursor=2':
            return h.Response(json.dumps({
                'results': [CATALOG_MODELS[n] for n in names[4:]],
                'next': None}))
        name = url.rsplit('/', 1)[-1]
        if name in CATALOG_MODELS:
            return h.Response(json.dumps(CATALOG_MODELS[name]))
        return h.Response('zz not found', status=404)

    def rows():
        return h.synced_models('Replicate', [*CATALOG_MODELS, 'zz-rep-missing'])

    try:
        replicate_module.asyncio = SimpleNamespace(
            sleep=h.no_sleep, to_thread=asyncio.to_thread)
        replicate_module.display_message = lambda **kw: shown.append(kw)
        replicate_module.aiohttp = h.fake_aiohttp(calls, catalog)

        with ui.feature(f'{P}/sync_models()'):
            provider._get_api_key = lambda: ''
            h.run(ui, provider.sync_models())
            assert [s['title'] for s in shown] == ['API Key Required'], shown
            assert not calls, "Models were fetched without an API key"
            shown.clear()
            provider._get_api_key = lambda: 'zz-sync-key'
            h.run(ui, provider.sync_models())
            assert [c[1] for c in calls] == [CATALOG, f'{CATALOG}?cursor=2'], (
                calls)
            synced = rows()
            assert set(synced) == {'zz-rep-img', 'zz-rep-text',
                                   'zz-rep-wrapped'}, synced
            assert not shown, shown

        with ui.feature(f'{P}/model entries'):
            kind, plugin, config, metadata = synced['zz-rep-img']
            assert (kind, plugin, config) == (
                'IMAGE', 'replicate', {'_model_name': 'zz/zz-rep-img:ver1'}), (
                synced['zz-rep-img'])
            assert (metadata['description'], metadata['run_count']) == (
                'zz-rep-img desc', 3), metadata
            assert metadata['output_schema'] == {'type': 'string',
                                                 'format': 'uri'}
            assert synced['zz-rep-text'][0] == 'TEXT', synced['zz-rep-text']

        with ui.feature(f'{P}/model entries/skipped models'):
            for name in ('zz-rep-mixed', 'zz-rep-nover', 'zz-rep-noschema',
                         'zz-rep-noinput', 'zz-rep-nooutput'):
                assert name not in synced, f"{name} wasn't skipped"

        with ui.feature(f'{P}/model entries/wrapped outputs'):
            assert synced['zz-rep-wrapped'][0] == 'AUDIO', (
                synced['zz-rep-wrapped'])

        with ui.feature(f'{P}/model entries/auto duration'):
            fields = {f['key']: f for f in metadata['input_schema']}
            assert (fields['duration']['default'],
                    fields['duration']['has_toggle']) == (-1, False), fields
            assert fields['prompt']['has_toggle'] is False, fields['prompt']

        with ui.feature(f'{P}/resolve_schema()'):
            assert fields['aspect_ratio']['type'] == ['1:1', '16:9'], fields
            assert fields['aspect_ratio']['default'] == '1:1', fields
            schemas = {'Ratio': {'anyOf': [{'type': 'null'},
                                           {'type': 'string'}]}}
            assert provider.resolve_schema(
                {'$ref': '#/components/schemas/Ratio'}, schemas) == (
                {'type': 'string'}, True)
            missing = {'$ref': '#/components/schemas/ZzMissing'}
            assert provider.resolve_schema(missing, schemas) == (
                missing, False)
            assert provider.resolve_schema(
                {'allOf': [{'$ref': '#/components/schemas/Ratio'}],
                 'description': 'zz'}, schemas) == (
                {'type': 'string', 'description': 'zz'}, False)

        with ui.feature(f'{P}/sync_models()/chosen models'):
            calls.clear()
            h.run(ui, provider.sync_models(
                model_names=['zz/zz-rep-nooutput', 'zz/zz-rep-missing',
                             'zz/zz-rep-mixed', 'zz/zz-rep-noinput'],
                default_kind='VIDEO'))
            assert [c[1].rsplit('/', 1)[-1] for c in calls] == [
                'zz-rep-nooutput', 'zz-rep-missing', 'zz-rep-mixed',
                'zz-rep-noinput'], calls
            synced = rows()
            assert synced['zz-rep-nooutput'][0] == 'VIDEO', synced
            assert synced['zz-rep-mixed'][0] == 'VIDEO', synced
            assert 'zz-rep-missing' not in synced
            assert 'zz-rep-noinput' not in synced
            assert not shown, shown

        with ui.feature(f'{P}/sync_models()/errors'):
            replicate_module.aiohttp = h.fake_aiohttp(
                calls, lambda method, url: h.Response('zz down', status=500))
            h.run(ui, provider.sync_models())
            assert [s['title'] for s in shown] == [
                'Replicate model sync error'], shown
            assert 'zz down' in shown[0]['message'], shown
    finally:
        replicate_module.asyncio = old_asyncio
        replicate_module.aiohttp = old_aiohttp
        replicate_module.display_message = old_display
        h.restore_api('Replicate', snapshot)
