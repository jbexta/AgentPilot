import asyncio
import json
from types import SimpleNamespace

import litellm as litellm_lib

from gui import system
from plugins.workflows.providers import litellm as litellm_module
from utils import sql

MODEL_KEY = ('litellm', 'CHAT', 'openai/zz-test-model')
MODEL = {'provider': 'litellm', 'kind': 'CHAT',
         '_model_name': 'openai/zz-test-model'}
MESSAGES = [{'role': 'user', 'content': 'hi'}]
TEST_API = 'zz_litellm_prov'
MODEL_COST = {
    f'{TEST_API}/zz-chat-4o': {'litellm_provider': TEST_API, 'mode': 'chat'},
    f'{TEST_API}/gpt-live-1': {'litellm_provider': TEST_API,
                               'mode': 'realtime'},
    'zz-embed-3-small': {'litellm_provider': TEST_API, 'mode': 'embedding'},
    'zz-rerank': {'litellm_provider': TEST_API, 'mode': 'rerank'},
    'zz-fal-image': {'litellm_provider': 'fal_ai',
                     'mode': 'image_generation'},
    'zz-no-provider': {'mode': 'chat'},
}


def _await(ui, coro, timeout=30):
    loop = ui.run_on_main(asyncio.get_event_loop)
    return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout)


def _model(**params):
    return {**MODEL, 'model_params': params}


def _fake_completion(calls, failures=()):
    failures = list(failures)

    async def acompletion(**kwargs):
        calls.append(kwargs)
        if failures:
            raise failures.pop(0)
        return 'ok'
    return acompletion


def test_litellm_run_model(main, ui):
    provider = system.manager.providers['litellm']
    models = system.manager.models
    old_completion = litellm_lib.acompletion
    old_network = litellm_module.network_connected
    old_display = litellm_module.display_message
    shown = []
    calls = []
    try:
        ui.run_on_main(lambda: models.__setitem__(MODEL_KEY, {
            'temperature': 0.2, 'api_key': 'zz-key', 'zz_unknown': 1}))
        litellm_module.network_connected = lambda: True
        litellm_module.display_message = lambda **kw: shown.append(kw)

        with ui.feature('Plugins/workflows/Providers/litellm/run_model()'):
            response = _await(ui, provider.run_model(
                _model(), messages=MESSAGES, stream=False))
            assert response.choices[0].message.content == (
                'Dummy test response.'), response
            litellm_lib.acompletion = _fake_completion(calls)
            _await(ui, provider.run_model(
                json.dumps(_model(max_tokens=5, zz_other=2)),
                messages=MESSAGES))
            assert calls[0] == {
                'model': 'openai/zz-test-model', 'messages': MESSAGES,
                'stream': True, 'request_timeout': 100, 'max_tokens': 5,
                'temperature': 0.2, 'api_key': 'zz-key',
                'mock_response': 'Dummy test response.'}, calls[0]

        with ui.feature(
                'Plugins/workflows/Providers/litellm/run_model()/tools'):
            calls.clear()
            tools = [{'type': 'function', 'function': {'name': 'f'}}]
            _await(ui, provider.run_model(_model(), messages=MESSAGES,
                                          tools=tools))
            assert (calls[0]['tools'], calls[0]['tool_choice']) == (
                tools, 'auto'), calls[0]
            computer = tools + [{'type': 'computer_20250124'}]
            _await(ui, provider.run_model(_model(), messages=MESSAGES,
                                          tools=computer))
            assert calls[1]['tools'] == computer
            assert 'tool_choice' not in calls[1], calls[1]

        with ui.feature(
                'Plugins/workflows/Providers/litellm/run_model()/retries'):
            calls.clear()
            litellm_lib.acompletion = _fake_completion(
                calls, [RuntimeError('a'), RuntimeError('b')])
            assert _await(ui, provider.run_model(
                _model(), messages=MESSAGES)) == 'ok'
            assert len(calls) == 3, calls
            calls.clear()
            litellm_lib.acompletion = _fake_completion(
                calls, [RuntimeError(str(i)) for i in range(5)])
            try:
                _await(ui, provider.run_model(_model(), messages=MESSAGES))
            except RuntimeError as e:
                assert str(e) == '4', str(e)
            else:
                raise AssertionError("Five failures didn't raise")
            assert len(calls) == 5, calls

        with ui.feature('Plugins/workflows/Providers/litellm/run_model()/'
                        'unverified organisation'):
            calls.clear()
            litellm_lib.acompletion = _fake_completion(calls, [RuntimeError(
                'Your organization must be verified to stream this model.')])
            assert _await(ui, provider.run_model(
                _model(), messages=MESSAGES)) == 'ok'
            assert [c['stream'] for c in calls] == [True, False], calls
            assert len(shown) == 1 and 'verify' in shown[0]['message'], shown

        with ui.feature(
                'Plugins/workflows/Providers/litellm/run_model()/no network'):
            calls.clear()
            litellm_module.network_connected = lambda: False
            litellm_lib.acompletion = _fake_completion(
                calls, [RuntimeError('offline')])
            try:
                _await(ui, provider.run_model(_model(), messages=MESSAGES))
            except ConnectionError as e:
                assert str(e) == 'No network connection.', str(e)
            else:
                raise AssertionError("No network didn't raise")
            assert len(calls) == 1, "It retried without a network"

        with ui.feature(
                'Plugins/workflows/Providers/litellm/get_structured_output()'):
            calls.clear()

            async def structured(**kwargs):
                calls.append(kwargs)
                return SimpleNamespace(choices=[SimpleNamespace(
                    message=SimpleNamespace(content='{"full_name": "Ada"}'))])
            litellm_lib.acompletion = structured
            result = _await(ui, provider.get_structured_output(_model(**{
                'structured.class_name': 'ZZPerson',
                'structure.data': [
                    {'attribute': 'full name', 'type': 'str', 'req': True},
                    {'attribute': 'age', 'type': 'int', 'req': False},
                ]}), messages=MESSAGES))
            assert json.loads(result) == {'full_name': 'Ada', 'age': None}
            schema = calls[0]['response_format']
            assert schema.__name__ == 'ZZPerson', schema
            assert schema.model_json_schema()['required'] == ['full_name']
            assert calls[0]['temperature'] == 0.2, calls[0]
            assert 'structure.data' not in calls[0], calls[0]

        with ui.feature(
                'Plugins/workflows/Providers/litellm/get_model_parameters()'):
            assert provider.get_model_parameters(MODEL) == {
                'temperature': 0.2, 'api_key': 'zz-key'}
            assert provider.get_model_parameters(
                MODEL, incl_api_data=False) == {'temperature': 0.2}
            assert provider.get_model_parameters(
                {**MODEL, 'kind': 'IMAGE'}) == {}
    finally:
        litellm_lib.acompletion = old_completion
        litellm_module.network_connected = old_network
        litellm_module.display_message = old_display
        ui.run_on_main(lambda: models.pop(MODEL_KEY, None))


def test_litellm_sync_models(main, ui):
    provider = system.manager.providers['litellm']
    old_cost = litellm_lib.model_cost
    old_display = litellm_module.display_message
    shown = []
    try:
        litellm_lib.model_cost = MODEL_COST
        litellm_module.display_message = lambda **kw: shown.append(kw)

        with ui.feature('Plugins/workflows/Providers/litellm/sync_models()'):
            ui.run_on_main(provider.sync_models)
            assert not shown, shown
            api_id, config = sql.get_results(
                "SELECT id, config FROM apis WHERE name = 'Zz Litellm Prov'",
                return_type='tuple')
            assert json.loads(config) == {'litellm_prefix': TEST_API}, config
            rows = {row[0]: row[1:] for row in sql.get_results(
                "SELECT json_extract(config, '$._model_name'), kind, "
                "provider_plugin FROM models WHERE api_id = ?", (api_id,))}
            assert rows == {
                'zz-chat-4o': ('CHAT', 'litellm'),
                'gpt-live-1': ('CHAT', 'litellm'),
                'zz-embed-3-small': ('EMBEDDING', 'litellm'),
            }, rows
            assert not sql.get_scalar(
                "SELECT COUNT(*) FROM models "
                "WHERE json_extract(config, '$._model_name') = 'zz-fal-image'")

        def model_row(model_name):
            name, metadata = sql.get_results(
                "SELECT name, metadata FROM models WHERE api_id = ? AND "
                "json_extract(config, '$._model_name') = ?",
                (api_id, model_name), return_type='tuple')
            return name, json.loads(metadata).get('input_schema')

        with ui.feature('Plugins/workflows/Providers/litellm/sync_models()/'
                        'display names'):
            names = [model_row(m)[0] for m in (
                'zz-chat-4o', 'gpt-live-1', 'zz-embed-3-small')]
            assert names == ['Zz Chat-4o', 'Gpt Live-1',
                             'Zz Embed-3-Small'], names

        with ui.feature('Plugins/workflows/Providers/litellm/sync_models()/'
                        'live models'):
            live = model_row('gpt-live-1')[1]
            assert [f['text'] for f in live] == [
                'Voice', 'Delegation', 'Backend model'], live
            chat = model_row('zz-chat-4o')[1]
            assert [f['key'] for f in chat] == [
                'temperature', 'presence_penalty', 'top_p',
                'frequency_penalty', 'max_tokens'], chat
            assert model_row('zz-embed-3-small')[1] is None

        with ui.feature(
                'Plugins/workflows/Providers/litellm/sync_models()/errors'):
            litellm_lib.model_cost = SimpleNamespace()
            ui.run_on_main(provider.sync_models)
            assert [s['title'] for s in shown] == [
                'LiteLLM model sync error'], shown
    finally:
        litellm_lib.model_cost = old_cost
        litellm_module.display_message = old_display
        ids = sql.get_results("SELECT id FROM apis WHERE name = ?",
                              ('Zz Litellm Prov',), return_type='list')
        for api_id in ids:
            sql.execute("DELETE FROM models WHERE api_id = ?", (api_id,))
        sql.execute("DELETE FROM apis WHERE name = ?", ('Zz Litellm Prov',))


def test_providers_polling(main, ui):
    with ui.feature('Plugins/workflows/Providers'):
        providers = system.manager.providers
        queued = ('fal', 'replicate', 'seedance', 'sonauto', 'wavespeed')
        assert set(queued) | {'litellm'} <= set(providers), sorted(providers)
        base = next(c for c in type(providers['fal']).__mro__
                    if c.__name__ == 'Provider')
        for name in queued + ('litellm',):
            polled = (type(providers[name]).get_request_status
                      is not base.get_request_status)
            assert polled == (name != 'litellm'), (
                f"{name!r} polled: {polled}")
        models = system.manager.models
        old_network = litellm_module.network_connected
        try:
            ui.run_on_main(lambda: models.__setitem__(MODEL_KEY, {}))
            litellm_module.network_connected = lambda: True
            response = _await(ui, providers['litellm'].run_model(
                _model(), messages=MESSAGES, stream=False))
            assert response.choices[0].message.content == (
                'Dummy test response.'), "LiteLLM chat wasn't answered directly"
        finally:
            litellm_module.network_connected = old_network
            ui.run_on_main(lambda: models.pop(MODEL_KEY, None))
