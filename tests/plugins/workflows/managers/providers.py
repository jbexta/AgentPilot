import asyncio
import json

from gui import system
from plugins.workflows.managers.providers import Provider
from utils import sql

TEST_API = 'ZZ Provider Api'
TEST_ENV = 'ZZ_TEST_PROVIDER_KEY_ENV'
MODEL_KEY = ('zz_provider', 'IMAGE', 'zz/model')


class _TestProvider(Provider):
    API_NAME = TEST_API.lower()

    async def run_model(self, model_obj, **kwargs):
        pass


def _convert(name, data, **kwargs):
    return _TestProvider(None).convert_openapi_property(name, data, **kwargs)


def test_provider_manager(main, ui):
    providers = system.manager.providers
    with ui.feature('Plugins/workflows/Managers/providers/load()'):
        modules = system.manager.modules.get_modules_in_folder(
            module_type='Providers', fetch_keys=('name', 'class'))
        assert modules, "No provider modules"
        for name, cls in modules:
            assert isinstance(providers.get(name), cls), (
                f"Provider {name!r} has no {cls.__name__} instance")
        before = dict(providers)
        ui.run_on_main(providers.load)
        assert all(providers[k] is v for k, v in before.items()), (
            "Loading again replaced the provider instances")

    with ui.feature('Plugins/workflows/Managers/providers'):
        assert {'litellm', 'fal', 'replicate'} <= set(providers), (
            sorted(providers))
        for name, provider in providers.items():
            bases = [c.__name__ for c in type(provider).__mro__]
            assert 'Provider' in bases and provider.parent is providers, (
                f"{name!r} isn't a provider instance owned by the manager")


def test_provider_base(main, ui):
    with ui.feature('Plugins/workflows/Managers/providers/Provider'):
        provider = system.manager.providers['fal']
        assert 'Provider' in [c.__name__ for c in type(provider).__mro__]
        assert provider._headers('k')['Authorization'] == 'Bearer k'
        media = json.dumps({'url': 'http://zz.invalid/a.png',
                            'local_path': '/tmp/a.png'})
        assert provider._media_url(media) == 'http://zz.invalid/a.png'
        schema = provider.convert_all_openapi_properties({
            'prompt': {'type': 'string'},
            'steps': {'type': 'integer', 'maximum': 9}})
        assert [(p['key'], p['type']) for p in schema] == [
            ('prompt', 'text'), ('steps', 'integer')], schema
        assert schema[1]['maximum'] == 9, schema


def test_provider_helpers(main, ui):
    provider = _TestProvider(None)
    models = system.manager.models
    environment = sql.disposable_secrets
    assert environment is not None
    env_key = '$' + TEST_ENV
    old_env = environment.pop(env_key, None)
    try:
        with ui.feature(
                'Plugins/workflows/Managers/providers/Provider/_get_api_key()'):
            assert provider._get_api_key() is None, "Key found without an API"
            sql.execute("INSERT INTO apis (name, api_key) VALUES (?, ?)",
                        (TEST_API, f'${TEST_ENV}'))
            assert provider._get_api_key() == '', "Unset env var isn't empty"
            environment[env_key] = 'zz-env-key'
            assert provider._get_api_key() == 'zz-env-key'
            sql.execute("UPDATE apis SET api_key = 'zz-plain' WHERE name = ?",
                        (TEST_API,))
            assert provider._get_api_key() == 'zz-plain'

        with ui.feature(
                'Plugins/workflows/Managers/providers/Provider/_headers()'):
            assert provider._headers('k') == {
                'Authorization': 'Bearer k',
                'Content-Type': 'application/json',
            }

        with ui.feature(
                'Plugins/workflows/Managers/providers/Provider/'
                '_prepare_model()'):
            ui.run_on_main(lambda: models.__setitem__(MODEL_KEY, {
                'api_key': 'zz-key', 'api_base': 'http://zz.invalid',
                'steps': 4}))
            model_json = json.dumps({
                'provider': MODEL_KEY[0], 'kind': MODEL_KEY[1],
                'model_name': MODEL_KEY[2],
                'model_params': {'prompt': 'a cat', 'steps': 2},
            })
            assert provider._prepare_model(model_json) == (
                'zz/model', 'zz-key', {'prompt': 'a cat', 'steps': 4})

        with ui.feature(
                'Plugins/workflows/Managers/providers/Provider/_media_url()'):
            media = json.dumps({'url': 'http://zz.invalid/a.png',
                                'local_path': '/tmp/a.png'})
            assert provider._media_url(media) == 'http://zz.invalid/a.png'
            for value in (3, 'plain text', '{"url": "u"}', '[1, 2]',
                          json.dumps({'url': 'u', 'local_path': 'p',
                                      'x': 1})):
                assert provider._media_url(value) == value, value

        with ui.feature(
                'Plugins/workflows/Managers/providers/Provider/_queued()'):
            assert [json.loads(m) for m in
                    provider._queued('zz', 'req1', 'zz/model')] == [{
                        'request_id': 'req1', 'model_name': 'zz/model',
                        'provider': 'zz', 'status': 'queued'}]

        with ui.feature('Plugins/workflows/Managers/providers/Provider/'
                        'polling not implemented'):
            for method in (provider.get_request_status,
                           provider.get_request_result):
                try:
                    asyncio.run(method('zz/model', 'req1'))
                except NotImplementedError:
                    pass
                else:
                    raise AssertionError(f"{method.__name__} didn't raise")
    finally:
        if old_env is None:
            environment.pop(env_key, None)
        else:
            environment[env_key] = old_env
        ui.run_on_main(lambda: models.pop(MODEL_KEY, None))
        sql.execute("DELETE FROM apis WHERE name = ?", (TEST_API,))


def test_provider_schemas(main, ui):
    provider = _TestProvider(None)
    resolve = provider.resolve_schema

    with ui.feature(
            'Plugins/workflows/Managers/providers/Provider/resolve_schema()'):
        assert resolve({'type': 'string'}) == ({'type': 'string'}, False)
        assert resolve({'anyOf': [{'type': 'string'}, {'type': 'null'}]}) == (
            {'type': 'string'}, True)
        assert resolve({'anyOf': [{'type': 'integer'}, {'type': 'number'}],
                        'le': 5, 'ge': 1}) == (
            {'type': 'number', 'maximum': 5.0, 'minimum': 1.0}, False)
        assert resolve({'oneOf': [{'type': 'string'},
                                  {'type': 'string', 'enum': ['a', 'b']}]}
                       )[0] == {'type': 'string', 'enum': ['a', 'b']}
        assert resolve({'anyOf': [{'type': 'string'},
                                  {'type': 'array'}]})[0] == {'type': 'array'}
        assert resolve({'anyOf': [{'type': 'null'}]}) == (
            {'type': 'null'}, True)
        assert resolve({'allOf': [{'type': 'integer'}, {'minimum': 0}]}) == (
            {'type': 'integer', 'minimum': 0}, False)

    with ui.feature('Plugins/workflows/Managers/providers/Provider/'
                    'convert_openapi_property()'):
        assert _convert('num_steps', {
            'type': 'integer', 'title': 'Num Steps', 'default': 4,
            'description': 'How many', 'minimum': 1, 'maximum': 8}) == {
            'key': 'num_steps', 'text': 'Num Steps', 'type': 'integer',
            'default': 4, 'tooltip': 'How many', 'minimum': 1,
            'maximum': 8}
        assert _convert('mode', {'type': 'string', 'enum': ['a', 'b'],
                                 'default': 'a'}) == {
            'key': 'mode', 'text': 'mode', 'type': ('a', 'b'),
            'default': 'a'}

    with ui.feature('Plugins/workflows/Managers/providers/Provider/'
                    'convert_openapi_property()/types'):
        for openapi_type, field_type in (
                ('string', 'text'), ('boolean', 'boolean'),
                ('integer', 'integer'), ('number', 'float'),
                ('array', 'list'), ('object', 'text')):
            prop = _convert('zz', {'type': openapi_type})
            assert prop['type'] == field_type, (openapi_type, prop)
        prop = _convert('size', {'type': 'string', 'enum': ['s', 'm']})
        assert prop['type'] == ('s', 'm'), prop

    with ui.feature('Plugins/workflows/Managers/providers/Provider/'
                    'convert_openapi_property()/media uploads'):
        for name, data in (
                ('init', {'type': 'string', 'format': 'uri'}),
                ('img', {'type': 'string', 'title': 'Image'}),
                ('audio_url', {'type': 'string'}),
                ('start_image_url', {'type': 'string'})):
            assert _convert(name, data)['type'] == 'media_upload', name
        assert _convert('url', {'type': 'string'})['type'] == 'text'

    with ui.feature('Plugins/workflows/Managers/providers/Provider/'
                    'convert_openapi_property()/titles and defaults'):
        prop = _convert('ref', {'type': 'string', 'title': 'Reference urls',
                                'description': 'Refs'})
        assert (prop['text'], prop['tooltip']) == ('Reference', 'Refs'), prop
        assert prop['default'] == '', prop
        assert 'has_toggle' not in prop, prop
        prop = _convert('seed', {'type': 'integer', 'default': 3},
                        allow_none=True)
        assert (prop['default'], prop['has_toggle']) == (3, True), prop
        assert _convert('n', {'type': 'integer', 'nullable': True}
                        )['has_toggle'], "Nullable property has no toggle"

    with ui.feature('Plugins/workflows/Managers/providers/Provider/'
                    'convert_openapi_property()/prompt fields'):
        prompt = _convert('negative_prompt', {'type': 'string'})
        lyrics = _convert('lyrics', {'type': 'string'})
        for prop in (prompt, lyrics):
            assert (prop['num_lines'], prop['stretch_x'], prop['stretch_y'],
                    prop['highlighter']) == (2, True, True, 'xml'), prop
        assert prompt['wrap_text'] and 'wrap_text' not in lyrics
        assert 'num_lines' not in _convert('style', {'type': 'string'})

    with ui.feature('Plugins/workflows/Managers/providers/Provider/'
                    'convert_openapi_property()/lists'):
        prop = _convert('images', {'type': 'array', 'items': {
            'type': 'string', 'format': 'uri'}})
        assert (prop['of_type'], prop['label_position']) == (
            'media_upload', 'top'), prop
        prop = _convert('refs', {'type': 'array', 'title': 'Ref urls'})
        assert prop['of_type'] == 'media_upload', prop
        prop = _convert('tags', {'type': 'array',
                                 'items': {'type': 'integer'}})
        assert prop['of_type'] == 'integer' and 'label_position' not in prop

    with ui.feature('Plugins/workflows/Managers/providers/Provider/'
                    'convert_openapi_property()/number bounds'):
        prop = _convert('steps', {'type': 'integer', 'minimum': 1,
                                  'maximum': 50})
        assert (prop['minimum'], prop['maximum']) == (1, 50), prop
        prop = _convert('n', {'type': 'integer'})
        assert (prop['minimum'], prop['maximum']) == (
            -2147483648, 2147483647), prop
        prop = _convert('scale', {'type': 'number'})
        assert prop['minimum'] == -3.402823466e+38, prop

    with ui.feature('Plugins/workflows/Managers/providers/Provider/'
                    'convert_all_openapi_properties()'):
        properties = {
            'seed': {'type': 'integer'},
            'prompt': {'type': 'string'},
            'negative_prompt': {'type': 'string'},
            'fast': {'type': 'boolean', 'default': False},
            'loud': {'type': 'boolean'},
        }
        schema = provider.convert_all_openapi_properties(
            properties, property_order=['prompt', 'missing'],
            required_fields=['prompt'])
        assert [p['key'] for p in schema] == [
            'prompt', 'seed', 'negative_prompt', 'fast', 'loud'], schema
        toggles = {p['key']: p['has_toggle'] for p in schema}
        assert toggles == {'prompt': False, 'seed': True,
                           'negative_prompt': True, 'fast': False,
                           'loud': True}, toggles
        rows = {p['key']: p.get('row_key') for p in schema}
        assert rows['prompt'] is None and rows['negative_prompt'] is None, (
            f"Non-consecutive stretch fields share a row: {rows}")
        schema = provider.convert_all_openapi_properties(
            {'prompt': {'type': 'string'}, 'lyrics': {'type': 'string'}})
        assert [p.get('row_key') for p in schema] == [0, 0], schema
        assert 'has_toggle' not in schema[0], "Toggle without required list"
