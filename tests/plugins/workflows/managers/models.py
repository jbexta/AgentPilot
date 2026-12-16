import asyncio
import json
import os
import shutil
import tempfile
from types import SimpleNamespace

import requests

from gui import system
from plugins.workflows.managers import models as models_module
from utils import sql

TEST_API = 'ZZ_models_api'
TEST_ENV = 'ZZ_TEST_MODEL_KEY_ENV'
FAKE_PROVIDER = 'zz_fake_provider'


def _await(ui, coro, timeout=30):
    loop = ui.run_on_main(asyncio.get_event_loop)
    return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout)


def _media(url, local_path):
    return json.dumps({'url': url, 'local_path': local_path})


def _forget(models, key):
    for store in (models, models.model_api_ids, models.model_aliases,
                  models.model_metadata):
        store.pop(key, None)


class _FakeProvider:
    def __init__(self):
        self.runs = []

    async def run_model(self, model_obj, **kwargs):
        self.runs.append((model_obj, kwargs))
        return iter(['ran'])

    async def upload_file(self, path):
        return f'http://zz.invalid/new/{os.path.basename(path)}'


def test_models(main, ui):
    models = system.manager.models
    providers = system.manager.providers
    tmp = tempfile.mkdtemp()
    shown = []
    old_head = requests.head
    old_display = models_module.display_message
    old_env = os.environ.pop(TEST_ENV, None)
    keys = [(FAKE_PROVIDER, 'CHAT', 'zz-loaded'),
            (FAKE_PROVIDER, 'CHAT', 'zz-added'),
            (FAKE_PROVIDER, 'CHAT', 'zz-plain-key'),
            (None, 'CHAT', 'zz-no-provider')]
    entity_id = None
    try:
        api_id = sql.execute(
            "INSERT INTO apis (name, api_key, config) "
            "VALUES (?, 'zz-api-key', '{\"temperature\": 0.1}')", (TEST_API,))

        with ui.feature('Plugins/workflows/Managers/models/load()'):
            sql.execute(
                "INSERT INTO models (api_id, name, kind, config, metadata, "
                "provider_plugin) VALUES (?, 'ZZ loaded', 'CHAT', ?, ?, ?)",
                (api_id, json.dumps({'model_name': 'zz-loaded'}),
                 json.dumps({'k': 'v'}), FAKE_PROVIDER))
            sql.execute(
                "INSERT INTO models (api_id, name, kind, config) "
                "VALUES (?, 'ZZ no provider', 'CHAT', ?)",
                (api_id, json.dumps({'_model_name': 'zz-no-provider'})))
            ui.run_on_main(models.load)
            key = keys[0]
            assert models[key] == {
                'temperature': 0.1, 'model_name': 'zz-loaded',
                'api_key': 'zz-api-key'}, f"Loaded config: {models[key]}"
            assert models.model_aliases[key] == 'ZZ loaded'
            assert models.model_api_ids[key] == api_id
            assert models.model_metadata[key] == {'k': 'v'}
            assert not any(k[2] == 'zz-no-provider' for k in models), (
                "A model with no provider was loaded")

        with ui.feature('Plugins/workflows/Managers/models/add_model()'):
            ui.run_on_main(lambda: models.add_model(
                'zz-added', FAKE_PROVIDER, 'ZZ added', '{"b": 2}', 'CHAT',
                api_id, TEST_API, '{"a": 1, "b": 1}', f'${TEST_ENV}',
                'not json'))
            key = keys[1]
            assert models[key] == {'a': 1, 'b': 2, 'api_key': 'NA'}, (
                f"Model config didn't override the API's: {models[key]}")
            assert models.model_metadata[key] == {}, "Bad metadata kept"
            ui.run_on_main(lambda: models.add_model(
                'zz-plain-key', FAKE_PROVIDER, 'ZZ plain', '{}', 'CHAT',
                api_id, TEST_API, '{}', ''))
            assert 'api_key' not in models[keys[2]], "Empty key was added"

        with ui.feature('Plugins/workflows/Managers/models/get_model()'):
            obj = {'provider': FAKE_PROVIDER, 'kind': 'CHAT',
                   '_model_name': 'zz-added'}
            assert models.get_model(obj)['b'] == 2
            try:
                models.get_model({**obj, '_model_name': 'zz-missing'})
            except ValueError as e:
                assert 'zz-missing' in str(e), str(e)
            else:
                raise AssertionError("An unknown model didn't raise")

        with ui.feature('Plugins/workflows/Managers/models/run_model()'):
            fake = _FakeProvider()
            ui.run_on_main(lambda: providers.__setitem__(FAKE_PROVIDER, fake))
            model_json = json.dumps({'provider': FAKE_PROVIDER,
                                     'kind': 'CHAT', 'model_name': 'zz-added'})
            result = _await(ui, models.run_model(model_json, stream=False))
            assert list(result) == ['ran']
            model_obj, kwargs = fake.runs[0]
            assert model_obj['_model_name'] == 'zz-added', model_obj
            assert kwargs == {'stream': False}
            try:
                _await(ui, models.run_model(
                    {'provider': 'zz_nope', 'kind': 'CHAT',
                     '_model_name': 'x'}))
            except ValueError as e:
                assert 'zz_nope' in str(e), str(e)
            else:
                raise AssertionError("An unknown provider didn't raise")

        dead = os.path.join(tmp, 'dead.png')
        open(dead, 'wb').close()
        dead_value = _media('http://zz.invalid/dead.png', dead)
        gone_value = _media('http://zz.invalid/gone.png',
                            os.path.join(tmp, 'gone.png'))
        live_value = _media('http://zz.invalid/live.png', dead)
        statuses = {'http://zz.invalid/dead.png': 404,
                    'http://zz.invalid/gone.png': 410,
                    'http://zz.invalid/live.png': 200}
        requests.head = lambda url, **kw: SimpleNamespace(
            status_code=statuses[url])
        models_module.display_message = (
            lambda message, title=None, **kw: shown.append((title, message)))

        with ui.feature('Plugins/workflows/Managers/models/stale media'):
            entity_id = sql.execute(
                "INSERT INTO entities (name, kind, config) "
                "VALUES ('ZZ_media_entity', 'AGENT', ?)",
                (json.dumps({'image': dead_value}),))
            params = {'image': dead_value, 'images': [dead_value, 'plain']}
            obj = {'model_params': params}
            _await(ui, models._refresh_stale_media(obj, _FakeProvider()))
            new_value = _media('http://zz.invalid/new/dead.png', dead)
            assert params == {'image': new_value,
                              'images': [new_value, 'plain']}, params
            stored = json.loads(sql.get_scalar(
                "SELECT config FROM entities WHERE id = ?", (entity_id,)))
            assert stored['image'] == new_value, (
                f"Stored config kept the expired URL: {stored}")
            assert [t for t, _ in shown] == ['Media expired'], shown

        with ui.feature('Plugins/workflows/Managers/models/stale media/'
                        'missing local file'):
            shown.clear()
            params = {'audio': gone_value}
            _await(ui, models._refresh_stale_media(
                {'model_params': params}, _FakeProvider()))
            assert params == {'audio': gone_value}, params
            assert [t for t, _ in shown] == ['Media missing'], shown

        with ui.feature('Plugins/workflows/Managers/models/stale media/'
                        'live media untouched'):
            shown.clear()
            params = {'video': live_value, 'n': 3, 'text': 'hello'}
            _await(ui, models._refresh_stale_media(
                {'model_params': dict(params)}, _FakeProvider()))
            assert not shown, f"Live media was reuploaded: {shown}"

        with ui.feature('Plugins/workflows/Managers/models/delete()'):
            first = sql.execute(
                "INSERT INTO models (api_id, name, kind, config) "
                "VALUES (?, 'ZZ delete me', 'CHAT', '{}')", (api_id,))
            other = sql.execute(
                "INSERT INTO models (api_id, name, kind, config) "
                "VALUES (?, 'ZZ keep me', 'CHAT', '{}')", (first,))
            ui.run_on_main(lambda: models.delete(first))
            assert not sql.get_scalar(
                "SELECT COUNT(*) FROM models WHERE id = ?", (first,))
            assert sql.get_scalar(
                "SELECT COUNT(*) FROM models WHERE id = ?", (other,)), (
                "Deleting a model deleted another model whose api_id "
                "matches its id")

        with ui.feature('Plugins/workflows/Managers/models/no agent tools'):
            names = {t['name'] for t in ui.run_on_main(
                system.manager.tools.get_manager_tools)}
            assert not any(n.startswith('models_') for n in names), (
                f"Models offered as tools: {sorted(names)}")

        with ui.feature('Plugins/workflows/Managers/models'):
            ui.run_on_main(models.load)
            key = keys[0]
            assert (models[key]['model_name'], models.model_aliases[key],
                    models.model_api_ids[key], models.model_metadata[key]) \
                == ('zz-loaded', 'ZZ loaded', api_id, {'k': 'v'}), key
            rows = sql.get_results("""
                SELECT provider_plugin, kind,
                    COALESCE(json_extract(config, '$._model_name'),
                             json_extract(config, '$.model_name'))
                FROM models WHERE provider_plugin IS NOT NULL""")
            missing = [tuple(r) for r in rows if tuple(r) not in models]
            assert not missing, f"Models not held: {missing[:5]}"
    finally:
        requests.head = old_head
        models_module.display_message = old_display
        if old_env is not None:
            os.environ[TEST_ENV] = old_env
        ui.run_on_main(lambda: providers.pop(FAKE_PROVIDER, None))
        for key in keys:
            ui.run_on_main(lambda: _forget(models, key))
        if entity_id:
            sql.execute("DELETE FROM entities WHERE id = ?", (entity_id,))
        sql.execute("DELETE FROM models WHERE name LIKE 'ZZ %'")
        sql.execute("DELETE FROM apis WHERE name = ?", (TEST_API,))
        shutil.rmtree(tmp, ignore_errors=True)
