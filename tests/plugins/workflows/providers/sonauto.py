import json

from gui import system
from gui.tests import _load_mirror
from plugins.workflows.providers import sonauto as sonauto_module

P = 'Plugins/workflows/Providers/sonauto'
BASE = sonauto_module.SonautoProvider.BASE_URL
VERSIONS = ('v3', 'v2', 'v2-extend', 'v2-inpaint', 'zz-v9')
MEDIA = json.dumps({'url': 'http://zz.invalid/song.ogg',
                    'local_path': '/tmp/zz_song.ogg'})
SYNCED = {'Sonauto v3': 'v3', 'Sonauto v2': 'v2',
          'Sonauto v2 Extend': 'v2-extend', 'Sonauto v2 Inpaint': 'v2-inpaint'}


def _helpers():
    return _load_mirror('plugins.workflows.providers.__init__')


def test_sonauto_requests(main, ui):
    h = _helpers()
    provider = sonauto_module.SonautoProvider(system.manager.providers)
    provider._get_api_key = lambda: 'zz-row-key'
    models = system.manager.models
    old_aiohttp = sonauto_module.aiohttp
    calls = []

    def submit(version, response=None, **params):
        calls.clear()
        sonauto_module.aiohttp = h.fake_aiohttp(
            calls, [response or h.Response({'task_id': 'zz-task'})])
        return h.run(ui, provider.run_model({
            'provider': 'sonauto', 'kind': 'AUDIO', '_model_name': version,
            'model_params': params}))

    def sent():
        return calls[0][2]['json']

    try:
        for version in VERSIONS:
            ui.run_on_main(lambda v=version: models.__setitem__(
                ('sonauto', 'AUDIO', v), {'api_key': 'zz-son-key'}))

        with ui.feature(f'{P}/run_model()'):
            queued = submit('v2-extend', audio_url=MEDIA, side='left')
            assert [json.loads(m) for m in queued] == [{
                'request_id': 'zz-task', 'model_name': 'v2-extend',
                'provider': 'sonauto', 'status': 'queued'}]
            method, url, kwargs = calls[0]
            assert (method, url) == ('post', f'{BASE}/generations/v2/extend')
            assert kwargs['headers']['Authorization'] == 'Bearer zz-son-key'
            assert sent() == {'audio_url': 'http://zz.invalid/song.ogg',
                              'side': 'left'}, sent()
            for version, endpoint in (('v3', '/generations/v3'),
                                      ('v2', '/generations/v2')):
                submit(version, prompt='zz')
                assert calls[0][1] == f'{BASE}{endpoint}', calls
            h.expect_error(lambda: submit('zz-v9'), ValueError,
                           'Unknown Sonauto model: zz-v9')
            assert not calls, "An unknown model was sent"
            h.expect_error(lambda: submit('v2', h.Response(
                {'message': 'zz bad tags'}, status=422)), ValueError,
                'Sonauto API error (422): zz bad tags')
            h.expect_error(lambda: submit('v2', h.Response({'ok': 1})),
                           ValueError, 'did not return a task_id')
            ui.run_on_main(lambda: models.__setitem__(
                ('sonauto', 'AUDIO', 'v2'), {'api_key': 'NA'}))
            h.expect_error(lambda: submit('v2'), ValueError, 'not set')

        with ui.feature(f'{P}/run_model()/v3 strengths'):
            cases = [
                ({'prompt_strength': 2.0}, 1.0),
                ({'prompt_strength': 2.0, 'style_scale': 4.5}, 1.0),
                ({'prompt_strength': 2.0, 'style_scale': 0.5}, 0.5),
                ({'prompt_strength': 1.0, 'style_scale': 4.5}, 4.5),
            ]
            for params, style_scale in cases:
                submit('v3', **params)
                assert sent().get('style_scale') == style_scale, (
                    params, sent())
                assert sent()['prompt_strength'] == params['prompt_strength']
            ui.run_on_main(lambda: models.__setitem__(
                ('sonauto', 'AUDIO', 'v2'), {'api_key': 'zz-son-key'}))
            submit('v2', prompt_strength=2.0, style_scale=4.5)
            assert sent()['style_scale'] == 4.5, "A v2 style scale changed"

        with ui.feature(f'{P}/run_model()/inpaint sections'):
            submit('v2-inpaint', section_start=1, section_end='3.5',
                   lyrics='zz')
            assert sent() == {'lyrics': 'zz', 'sections': [[1.0, 3.5]]}, (
                sent())
            submit('v2-inpaint', section_start=1, lyrics='zz')
            assert sent() == {'lyrics': 'zz'}, sent()

        with ui.feature(f'{P}/get_request_status()'):
            bodies = ['RECEIVED', {'status': 'TASK_SENT'}, 'GENERATING',
                      {'status': 'SAVING'}, 'SUCCESS', 'FAILURE', 'ZZ_NEW',
                      {}, ['odd']]
            calls.clear()
            sonauto_module.aiohttp = h.fake_aiohttp(
                calls, [h.Response(b) for b in bodies])
            statuses = [h.run(ui, provider.get_request_status('v3', 'zz-t'))
                        for _ in bodies]
            assert [s['status'] for s in statuses] == [
                'queued', 'queued', 'in_progress', 'in_progress', 'completed',
                'failed', 'unknown', 'unknown', 'unknown'], statuses
            assert calls[0][:2] == ('get', f'{BASE}/generations/status/zz-t')
            assert calls[0][2]['headers']['Authorization'] == (
                'Bearer zz-row-key'), calls[0]

        with ui.feature(f'{P}/get_request_result()'):
            calls.clear()
            sonauto_module.aiohttp = h.fake_aiohttp(calls, [
                h.Response({'song_paths': ['http://zz.invalid/1.ogg',
                                           'http://zz.invalid/2.ogg']}),
                h.Response({})])
            assert h.run(ui, provider.get_request_result('v3', 'zz-t')) == [
                'http://zz.invalid/1.ogg', 'http://zz.invalid/2.ogg']
            assert calls[0][1] == f'{BASE}/generations/zz-t', calls
            assert h.run(ui, provider.get_request_result('v3', 'r')) == []

        with ui.feature(f'{P}/resolve_schema()'):
            assert provider.resolve_schema({'anyOf': [
                {'type': 'null'}, {'type': 'integer'}, {'type': 'number'}]}) == (
                {'type': 'integer'}, True)
            assert provider.resolve_schema({'oneOf': [{'type': 'null'}]}) == (
                {'type': 'null'}, True)
            assert provider.resolve_schema({'allOf': [
                {'type': 'string'}, {'enum': ['a']}]}) == (
                {'type': 'string', 'enum': ['a']}, False)
            assert provider.resolve_schema({'type': 'boolean'}) == (
                {'type': 'boolean'}, False)
    finally:
        sonauto_module.aiohttp = old_aiohttp
        for version in VERSIONS:
            ui.run_on_main(lambda v=version: models.pop(
                ('sonauto', 'AUDIO', v), None))


def test_sonauto_sync_models(main, ui):
    h = _helpers()
    provider = sonauto_module.SonautoProvider(system.manager.providers)
    snapshot = h.snapshot_api('Sonauto')
    try:
        with ui.feature(f'{P}/sync_models()'):
            provider.sync_models()
            rows = h.synced_models('Sonauto', list(SYNCED))
            assert {name: row[:3] for name, row in rows.items()} == {
                name: ('AUDIO', 'sonauto', {'_model_name': version})
                for name, version in SYNCED.items()}, rows
            keys = {name: [f['key'] for f in row[3]['input_schema']]
                    for name, row in rows.items()}
            shared = ['prompt', 'lyrics', 'tags', 'instrumental',
                      'output_format', 'output_bit_rate', 'align_lyrics']
            assert keys['Sonauto v3'] == shared + [
                'prompt_strength', 'style_scale'], keys
            assert keys['Sonauto v2'][len(shared):] == [
                'prompt_strength', 'balance_strength', 'seed', 'num_songs',
                'bpm'], keys
            assert 'audio_url' in keys['Sonauto v2 Extend'], keys
            assert {'section_start', 'section_end'} <= set(
                keys['Sonauto v2 Inpaint']), keys
    finally:
        h.restore_api('Sonauto', snapshot)
