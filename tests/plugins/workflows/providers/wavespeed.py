import json
import os
import shutil
import tempfile
from types import SimpleNamespace

import aiohttp

from gui import system
from gui.tests import _load_mirror
from plugins.workflows.providers import wavespeed as wavespeed_module

P = 'Plugins/workflows/Providers/wavespeed'
BASE = wavespeed_module.WavespeedProvider.BASE_URL
MODEL_KEY = ('wavespeed', 'IMAGE', 'wavespeed-ai/zz-img')
MODEL = {'provider': 'wavespeed', 'kind': 'IMAGE',
         '_model_name': 'wavespeed-ai/zz-img'}
POLL = 'https://zz.invalid/poll/1'
MEDIA = json.dumps({'url': 'http://zz.invalid/in.png',
                    'local_path': '/tmp/zz_in.png'})
SYNCED = ('zz-ws-img', 'zzvendor/zz-ws-vid', 'zz-ws-weird', 'zz-ws-noschema',
          'zz-ws-empty')


def _helpers():
    return _load_mirror('plugins.workflows.providers.__init__')


def _catalog_entry(model_id, model_type, properties=None):
    entry = {'model_id': model_id, 'type': model_type,
             'description': f'{model_id} desc', 'base_price': 0.02,
             'api_schema': {}}
    if properties is not None:
        entry['api_schema']['api_schemas'] = [{'request_schema': {
            'properties': properties, 'required': ['prompt']}}]
    return entry


CATALOG = [
    _catalog_entry('wavespeed-ai/zz-ws-img', 'text-to-image', {
        'prompt': {'type': 'string'}, 'image': {'type': 'string'}}),
    _catalog_entry('zzvendor/zz-ws-vid', 'image-to-video', {
        'prompt': {'type': 'string'}}),
    _catalog_entry('wavespeed-ai/zz-ws-weird', 'text-to-3d', {
        'prompt': {'type': 'string'}}),
    _catalog_entry('wavespeed-ai/zz-ws-noschema', 'text-to-image'),
    _catalog_entry('wavespeed-ai/zz-ws-empty', 'text-to-audio', {}),
]


def test_wavespeed_requests(main, ui):
    h = _helpers()
    provider = wavespeed_module.WavespeedProvider(system.manager.providers)
    provider._get_api_key = lambda: 'zz-row-key'
    models = system.manager.models
    old_aiohttp = wavespeed_module.aiohttp
    tmp = tempfile.mkdtemp()
    calls = []

    def submit(response):
        calls.clear()
        wavespeed_module.aiohttp = h.fake_aiohttp(calls, [response])
        return h.run(ui, provider.run_model({**MODEL, 'model_params': {
            'image': MEDIA, 'prompt': 'zz'}}))

    try:
        ui.run_on_main(lambda: models.__setitem__(MODEL_KEY, {
            'api_key': 'zz-ws-key'}))

        with ui.feature(f'{P}/run_model()'):
            queued = submit(h.Response({'code': 200, 'data': {
                'urls': {'get': POLL}}}))
            assert [json.loads(m) for m in queued] == [{
                'request_id': POLL, 'model_name': 'wavespeed-ai/zz-img',
                'provider': 'wavespeed', 'status': 'queued'}]
            method, url, kwargs = calls[0]
            assert (method, url) == ('post', f'{BASE}/wavespeed-ai/zz-img')
            assert kwargs['headers']['Authorization'] == 'Bearer zz-ws-key'
            assert kwargs['json'] == {'image': 'http://zz.invalid/in.png',
                                      'prompt': 'zz'}, kwargs
            h.expect_error(lambda: submit(h.Response(
                {'message': 'zz unauthorized'}, status=401)), ValueError,
                'Wavespeed API error (401): zz unauthorized')
            h.expect_error(lambda: submit(h.Response(
                {'code': 500, 'message': 'zz busy'})), ValueError,
                'Wavespeed API error: zz busy')
            ui.run_on_main(lambda: models.__setitem__(
                MODEL_KEY, {'api_key': 'NA'}))
            h.expect_error(lambda: submit(None), ValueError, 'not set')

        with ui.feature(f'{P}/get_request_status()'):
            raw = ['created', 'processing', 'completed', 'failed', 'zz-new']
            calls.clear()
            wavespeed_module.aiohttp = h.fake_aiohttp(
                calls, [h.Response({'data': {'status': s}}) for s in raw])
            statuses = [h.run(ui, provider.get_request_status('m', POLL))
                        for _ in raw]
            assert statuses == [{'status': s, 'position': None} for s in (
                'queued', 'in_progress', 'completed', 'failed', 'unknown')], (
                statuses)
            assert calls[0][:2] == ('get', POLL), calls
            assert calls[0][2]['headers']['Authorization'] == (
                'Bearer zz-row-key'), calls[0]

        with ui.feature(f'{P}/get_request_result()'):
            wavespeed_module.aiohttp = h.fake_aiohttp(calls, [
                h.Response({'data': {'outputs': ['http://zz.invalid/o.png']}}),
                h.Response({'data': {}})])
            assert h.run(ui, provider.get_request_result('m', POLL)) == [
                'http://zz.invalid/o.png']
            assert h.run(ui, provider.get_request_result('m', POLL)) == []

        with ui.feature(f'{P}/upload_file()'):
            path = os.path.join(tmp, 'zz.png')
            with open(path, 'wb') as f:
                f.write(b'zz-png')
            calls.clear()
            wavespeed_module.aiohttp = h.fake_aiohttp(calls, [h.Response(
                {'data': {'download_url': 'http://zz.invalid/up.png'}})],
                form_data=aiohttp.FormData)
            assert h.run(ui, provider.upload_file(path)) == (
                'http://zz.invalid/up.png')
            method, url, kwargs = calls[0]
            assert (method, url) == ('post', f'{BASE}/media/upload/binary')
            assert kwargs['headers'] == {'Authorization': 'Bearer zz-row-key'}
            assert isinstance(kwargs['data'], aiohttp.FormData), kwargs
    finally:
        wavespeed_module.aiohttp = old_aiohttp
        ui.run_on_main(lambda: models.pop(MODEL_KEY, None))
        shutil.rmtree(tmp, ignore_errors=True)


def test_wavespeed_sync_models(main, ui):
    h = _helpers()
    provider = wavespeed_module.WavespeedProvider(system.manager.providers)
    old_requests = wavespeed_module.requests
    old_display = wavespeed_module.display_message
    old_key = os.environ.get('WAVESPEED_API_KEY')
    snapshot = h.snapshot_api('Wavespeed')
    shown = []
    requests = []

    def fake_requests(status, payload):
        def get(url, headers):
            requests.append((url, headers))
            return SimpleNamespace(status_code=status, text=str(payload),
                                   json=lambda: payload)
        return SimpleNamespace(get=get)

    try:
        wavespeed_module.display_message = lambda **kw: shown.append(kw)

        with ui.feature(f'{P}/sync_models()'):
            os.environ.pop('WAVESPEED_API_KEY', None)
            wavespeed_module.requests = fake_requests(200, {'data': CATALOG})
            provider.sync_models()
            assert [s['title'] for s in shown] == ['API Key Required'], shown
            assert not requests, "Models were fetched without an API key"
            shown.clear()
            os.environ['WAVESPEED_API_KEY'] = 'zz-env-key'
            provider.sync_models()
            assert requests == [(f'{BASE}/models', {
                'Authorization': 'Bearer zz-env-key',
                'Content-Type': 'application/json'})], requests
            rows = h.synced_models('Wavespeed', SYNCED)
            assert set(rows) == {'zz-ws-img', 'zzvendor/zz-ws-vid'}, rows
            kind, plugin, config, metadata = rows['zz-ws-img']
            assert (kind, plugin, config) == (
                'IMAGE', 'wavespeed', {'_model_name': 'wavespeed-ai/zz-ws-img'})
            assert (metadata['description'], metadata['base_price']) == (
                'wavespeed-ai/zz-ws-img desc', 0.02), metadata
            fields = {f['key']: f for f in metadata['input_schema']}
            assert fields['image']['type'] == 'media_upload', fields
            assert (fields['prompt']['has_toggle'],
                    fields['image']['has_toggle']) == (False, True), fields
            assert rows['zzvendor/zz-ws-vid'][0] == 'VIDEO', rows
            assert not shown, shown

        with ui.feature(f'{P}/sync_models()/errors'):
            wavespeed_module.requests = fake_requests(500, 'zz down')
            provider.sync_models()
            assert [s['title'] for s in shown] == [
                'Wavespeed model sync error'], shown
            assert 'zz down' in shown[0]['message'], shown
    finally:
        wavespeed_module.requests = old_requests
        wavespeed_module.display_message = old_display
        if old_key is None:
            os.environ.pop('WAVESPEED_API_KEY', None)
        else:
            os.environ['WAVESPEED_API_KEY'] = old_key
        h.restore_api('Wavespeed', snapshot)
