import base64
import json
import os
import shutil
import tempfile

from gui import system
from gui.tests import _load_mirror
from plugins.workflows.providers import seedance as seedance_module

P = 'Plugins/workflows/Providers/seedance'
MODEL_KEY = ('seedance', 'VIDEO', 'zz-seed')
MODEL = {'provider': 'seedance', 'kind': 'VIDEO', '_model_name': 'zz-seed'}
TASKS = f'{seedance_module.SeedanceProvider.BASE_URL}/contents/generations/tasks'
MEDIA = json.dumps({'url': 'http://zz.invalid/first.png',
                    'local_path': '/tmp/zz_first.png'})


def _helpers():
    return _load_mirror('plugins.workflows.providers.__init__')


def _data_uri(mime, content):
    return f'data:{mime};base64,{base64.b64encode(content).decode()}'


def test_seedance_requests(main, ui):
    h = _helpers()
    provider = seedance_module.SeedanceProvider(system.manager.providers)
    provider._get_api_key = lambda: 'zz-ark-key'
    models = system.manager.models
    old_aiohttp = seedance_module.aiohttp
    tmp = tempfile.mkdtemp()
    png = os.path.join(tmp, 'last.png')
    with open(png, 'wb') as f:
        f.write(b'zz-png')
    calls = []

    def submit(response, **params):
        calls.clear()
        seedance_module.aiohttp = h.fake_aiohttp(calls, [response])
        return h.run(ui, provider.run_model({**MODEL, 'model_params': params}))

    try:
        ui.run_on_main(lambda: models.__setitem__(MODEL_KEY, {
            'api_key': 'zz-model-key', 'duration': 5}))

        with ui.feature(f'{P}/run_model()'):
            queued = submit(
                h.Response({'id': 'zz-task'}), prompt='zz prompt',
                first_frame=MEDIA,
                last_frame=json.dumps({'local_path': png}),
                reference_video='',
                reference_audio='http://zz.invalid/a.mp3',
                reference_images=json.dumps([MEDIA, 'asset://zz-img']),
                resolution='720p', ratio=None, watermark=False, seed=3)
            assert [json.loads(m) for m in queued] == [{
                'request_id': 'zz-task', 'model_name': 'zz-seed',
                'provider': 'seedance', 'status': 'queued'}]
            method, url, kwargs = calls[0]
            assert (method, url) == ('post', TASKS), calls
            assert kwargs['headers']['Authorization'] == (
                'Bearer zz-model-key'), kwargs
            body = kwargs['json']
            assert {k: v for k, v in body.items() if k != 'content'} == {
                'model': 'zz-seed', 'resolution': '720p', 'watermark': False,
                'duration': 5}, body
            image = 'http://zz.invalid/first.png'
            assert body['content'] == [
                {'type': 'text', 'text': 'zz prompt'},
                {'type': 'image_url', 'image_url': {'url': image},
                 'role': 'first_frame'},
                {'type': 'image_url', 'image_url': {
                    'url': _data_uri('image/png', b'zz-png')},
                 'role': 'last_frame'},
                {'type': 'audio_url',
                 'audio_url': {'url': 'http://zz.invalid/a.mp3'},
                 'role': 'reference_audio'},
                {'type': 'image_url', 'image_url': {'url': image},
                 'role': 'reference_image'},
                {'type': 'image_url', 'image_url': {'url': 'asset://zz-img'},
                 'role': 'reference_image'},
            ], body['content']

            ui.run_on_main(lambda: models.__setitem__(MODEL_KEY, {}))
            submit(h.Response({'id': 'zz-task'}))
            assert calls[0][2]['headers']['Authorization'] == (
                'Bearer zz-ark-key'), "The API row's key wasn't used"
            assert calls[0][2]['json']['content'] == [], calls
            provider._get_api_key = lambda: ''
            h.expect_error(lambda: submit(None), ValueError, 'not set')
            ui.run_on_main(lambda: models.__setitem__(
                MODEL_KEY, {'api_key': 'NA'}))
            h.expect_error(lambda: submit(None), ValueError, 'not set')
            ui.run_on_main(lambda: models.__setitem__(
                MODEL_KEY, {'api_key': 'zz-model-key'}))

        with ui.feature(f'{P}/run_model()/real human assets'):
            for asset in (' zz-person ', 'asset://zz-person'):
                submit(h.Response({'id': 'zz-task'}), real_human_asset=asset)
                assert calls[0][2]['json']['content'] == [{
                    'type': 'image_url',
                    'image_url': {'url': 'asset://zz-person'},
                    'role': 'reference_image'}], calls

        with ui.feature(f'{P}/run_model()/api errors'):
            h.expect_error(lambda: submit(h.Response(
                {'error': {'message': 'zz bad ratio'}}, status=400)),
                ValueError, 'Seedance API error (400): zz bad ratio')
            error = h.expect_error(lambda: submit(h.Response(
                {'error': {'message': 'Image contains a Real Person'}},
                status=400)), ValueError, 'Real Person')
            assert seedance_module.VERIFY_HELP in str(error), str(error)
            h.expect_error(lambda: submit(h.Response(
                {'zz': 'odd'}, status=500)), ValueError, "{'zz': 'odd'}")

        with ui.feature(f'{P}/media values'):
            resolve = provider._resolve_media
            assert resolve('') is None and resolve(None) is None
            assert resolve('asset://zz-a') == 'asset://zz-a'
            assert resolve('[1, 2]') == '[1, 2]'
            assert resolve({'url': 'http://zz.invalid/x'}) == (
                'http://zz.invalid/x')
            assert resolve(json.dumps({'url': '', 'local_path': png})) == (
                _data_uri('image/png', b'zz-png'))
            assert resolve({'local_path': os.path.join(tmp, 'gone.png')}) is (
                None), "A missing local file wasn't skipped"

        with ui.feature(f'{P}/get_request_status()'):
            raw = ['queued', 'running', 'succeeded', 'failed', 'cancelled',
                   'zz-weird']
            calls.clear()
            seedance_module.aiohttp = h.fake_aiohttp(
                calls, [h.Response({'status': s}) for s in raw]
                + [h.Response({})])
            statuses = [h.run(ui, provider.get_request_status('m', 'zz-t'))
                        for _ in range(len(raw) + 1)]
            assert [s['status'] for s in statuses] == [
                'queued', 'in_progress', 'completed', 'failed', 'failed',
                'unknown', 'unknown'], statuses
            assert calls[0][:2] == ('get', f'{TASKS}/zz-t'), calls

        with ui.feature(f'{P}/get_request_result()'):
            seedance_module.aiohttp = h.fake_aiohttp(calls, [
                h.Response({'content': {'video_url': 'http://zz.invalid/v'}}),
                h.Response({'content': {}}), h.Response({})])
            results = [h.run(ui, provider.get_request_result('m', 'r'))
                       for _ in range(3)]
            assert results == [['http://zz.invalid/v'], [], []], results

        with ui.feature(f'{P}/upload_file()'):
            assert h.run(ui, provider.upload_file(png)) == _data_uri(
                'image/png', b'zz-png')
            other = os.path.join(tmp, 'clip.zzunknown')
            with open(other, 'wb') as f:
                f.write(b'zz')
            assert h.run(ui, provider.upload_file(other)) == _data_uri(
                'application/octet-stream', b'zz')
    finally:
        seedance_module.aiohttp = old_aiohttp
        ui.run_on_main(lambda: models.pop(MODEL_KEY, None))
        shutil.rmtree(tmp, ignore_errors=True)


def test_seedance_sync_models(main, ui):
    h = _helpers()
    provider = seedance_module.SeedanceProvider(system.manager.providers)
    snapshot = h.snapshot_api('Seedance')
    try:
        with ui.feature(f'{P}/sync_models()'):
            provider.sync_models()
            provider.sync_models()
            rows = h.synced_models('Seedance', list(provider.MODELS))
            schema = json.loads(json.dumps(provider.INPUT_SCHEMA))
            assert rows == {
                name: ('VIDEO', 'seedance', {'_model_name': model_id},
                       {'input_schema': schema})
                for name, model_id in provider.MODELS.items()}, rows
    finally:
        h.restore_api('Seedance', snapshot)
