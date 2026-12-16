
import json
import asyncio
import os

from PySide6.QtWidgets import QMessageBox
import aiohttp
import fal_client

from utils.reset import reset_table
from utils import sql
from utils.helpers import display_message
from plugins.workflows.managers.providers import Provider


class FalProvider(Provider):
    from gui.widgets.config_fields import ConfigFields
    API_NAME = 'fal ai'

    def __init__(self, parent):
        super().__init__(parent=parent)

        self.refresh_credentials()

    def refresh_credentials(self):
        os.environ['FAL_KEY'] = self._get_api_key() or ''

    def get_model_parameters(self, model_obj, incl_api_data=True):
        raise NotImplementedError("Not implemented")
        provider, kind, model_name = model_obj['provider'], model_obj['kind'], model_obj['_model_name']
        if kind == 'CHAT':
            accepted_keys = [
                'temperature',
                'top_p',
                'presence_penalty',
                'frequency_penalty',
                'max_tokens',
            ]
            if incl_api_data:
                accepted_keys.extend([
                    'api_key',
                    'api_base',
                    'api_version',
                    'custom_provider',
                ])
        else:
            accepted_keys = []

        model_config = self.models.get((provider, kind, model_name), {})
        cleaned_model_config = {k: v for k, v in model_config.items() if k in accepted_keys}
        return cleaned_model_config

    async def run_model(self, model_obj, **kwargs):
        """Submit a Fal AI model request to queue and return request_id.

        Args:
            model_obj: Dict containing model_name, model_params, kind, provider
            **kwargs: Additional arguments (filepath, etc.)

        Returns:
            Generator yielding JSON string with request_id
        """
        model_name, api_key, arguments = self._prepare_model(model_obj)
        if not api_key or api_key == 'NA':
            raise ValueError("FAL_API_KEY environment variable not set")
        os.environ['FAL_API_KEY'] = api_key

        for k, v in arguments.items():
            if isinstance(v, list):
                arguments[k] = [self._media_url(item) for item in v]
            else:
                arguments[k] = self._media_url(v)

        # Submit to queue (returns immediately)
        handler = await fal_client.submit_async(model_name, arguments=arguments)
        return self._queued('fal', handler.request_id, model_name)

    async def get_transcription_result(self, model_name, request_id):
        """Poll and return the raw structured result as dict.

        Unlike get_result() which downloads binary media, this returns
        structured JSON output directly (transcriptions, voice ids, etc).

        Parameters
        ----------
        model_name : str
            Fal model endpoint (e.g., "fal-ai/whisper").
        request_id : str
            Saved request ID from run_model().

        Returns
        -------
        dict
            Raw response dict.
        """
        while True:
            status = await fal_client.status_async(model_name, request_id)
            if isinstance(status, fal_client.Completed):
                break
            await asyncio.sleep(2)
        return await fal_client.result_async(model_name, request_id)

    async def sync_models(self, model_names=None, default_kind=None):
        """Sync Fal models into the models table.

        With `model_names`, fetches only those endpoint ids instead of
        paginating the full catalog. `default_kind` is used for targeted
        models whose kind can't be derived from their category.
        """
        reset_table(
            table_name='apis',
            item_configs={
                (('name', 'Fal AI'),): {}
            },
            delete_existing=False,
        )
        api_id = sql.get_scalar("SELECT id FROM apis WHERE LOWER(name) = 'fal ai'")

        mode_maps = {
            'image': 'IMAGE',
            'video': 'VIDEO',
            'speech': 'AUDIO',
            'audio': 'AUDIO',
            '3d': '3D',
            'text': 'TEXT',
        }

        if model_names:
            try:
                all_models = {}
                for endpoint_id in model_names:
                    await asyncio.sleep(1)
                    status, text = await self._fetch_models({
                        "expand": "openapi-3.0",
                        "endpoint_id": endpoint_id,
                    })
                    if status != 200:
                        print(f"Skipping {endpoint_id} - {text}")
                        continue
                    models_data = json.loads(text).get('models', [])
                    if not models_data:
                        print(f"Skipping {endpoint_id} - Not found")
                        continue
                    entry = self._build_model_entry(models_data[0], api_id, mode_maps, default_kind=default_kind)
                    if entry:
                        all_models[entry[0]] = entry[1]

                reset_table(
                    table_name='models',
                    item_configs=all_models,
                    delete_existing=False,
                    match_on=('name', 'api_id'),
                )
            except Exception as e:
                display_message(
                    icon=QMessageBox.Critical,
                    title="FalAI model sync error",
                    message=f"An error occurred while syncing FalAI models: {e}"
                )
            return

        # # get all categories from the api
        # all_categories = requests.get(
        #     'https://api.fal.ai/v1/categories',
        #     params={
        #         "limit": 100,
        #     }
        # ).json()
        # all_categories = [category['name'] for category in all_categories.get('categories', [])]

        get_categories = [
            'audio-to-video',
            'text-to-image',
            'image-to-image',
            'text-to-video',
            'image-to-video',
            'video-to-video',
            'text-to-audio',
            'audio-to-audio',
            'video-to-audio',
            'text-to-speech',
            'speech-to-speech',
            'speech-to-text',
            'text-to-3d',
            'image-to-3d',
            '3d-to-3d',
            'unknown',
        ]

        # temp_list = []
        try:
            for category in get_categories:
                all_models = {}

                next_cursor = None
                while True:
                    await asyncio.sleep(7)
                    status, text = await self._fetch_models({
                        "expand":"openapi-3.0",
                        "cursor": next_cursor,
                        "status": "active",
                        "limit": 10,
                        "category": category,
                    })
                    is_error = status != 200
                    if is_error:
                        raise Exception(f"Error syncing models: {text}")

                    response = json.loads(text)
                    for model in response.get('models', []):
                        model_name = model['endpoint_id']
                        metadata = model.get('metadata', {})
                        category = metadata.get('category', None)
                        cat_end = category.split('-')[-1].lower() if '-' in category else None
                        mode = mode_maps.get(cat_end, None)
                        if not mode:
                            # patch for any broken api data
                            if 'fal-ai/qwen-3-tts' in model_name:
                                mode = 'AUDIO'
                            else:
                                print(f"Skipping {model_name} - No valid mode")
                                continue
                        # all_categories.add(category)

                        if 'openapi' not in model:
                            print(f"Skipping {model_name} - No openapi schema")

                            continue
                        if 'components' not in model['openapi']:
                            # print(f"Skipping {model_name} - No openapi components")
                            # continue
                            await asyncio.sleep(7)
                            # model_name_last_segment = model_name.split('/')[-1]
                            orig_model_name = model_name
                            model_name = model_name.rsplit('/', 1)[0]
                            fallback_status, fallback_text = await self._fetch_models({  # todo dedupe
                                "expand":"openapi-3.0",
                                "cursor": next_cursor,
                                "status": "active",
                                "endpoint_id": model_name,
                            })
                            if fallback_status != 200:
                                print(f"Skipping {orig_model_name} - No openapi components")
                                continue

                            fallback_data = json.loads(fallback_text)
                            if len(fallback_data['models']) == 0:
                                print(f"Skipping {orig_model_name} - No openapi components")
                                continue

                            model = fallback_data['models'][0]
                            metadata = model.get('metadata', {})
                            category = metadata.get('category', None)
                            cat_end = category.split('-')[-1].lower() if '-' in category else None
                            mode = mode_maps.get(cat_end, None)
                            if not mode:  # todo dedupe
                                # patch for any broken api data
                                if 'fal-ai/qwen-3-tts' in model_name:
                                    mode = 'AUDIO'
                                else:
                                    print(f"Skipping {model_name} - No valid mode")
                                continue
                        
                        openapi_schema = model['openapi']['components']['schemas']
                        
                        # # if 'longcat' in model_name:  #  == 'fal-ai/longcat-single-avatar/audio-to-video':
                        # #     temp_list.append(model_name)
                        input_schema, output_schema = [], []
                        for schema_name, schema_data in openapi_schema.items():
                            if schema_name.endswith('Input'):  # todo how else to identify input/output schemas?
                                properties = schema_data.get('properties', {})
                                property_order = schema_data.get('x-fal-order-properties', [])
                                input_schema = self.convert_all_openapi_properties(properties, property_order)

                            elif schema_name.endswith('Output'):
                                output_schema = schema_data

                        if not (input_schema):
                            print(f"Skipping {model_name} - No input/output schemas")
                            continue

                        metadata['input_schema'] = input_schema
                        metadata['output_schema'] = output_schema

                        display_name = model_name
                        if display_name.startswith('fal-ai/'):
                            display_name = display_name[len('fal-ai/'):]

                        all_models[
                            ('name', display_name), # metadata.get('display_name', model_name)),
                            ('kind', mode),
                            ('api_id', api_id),
                            ('metadata', json.dumps(metadata)),
                            ('provider_plugin', 'fal'),
                        ] = {
                            '_model_name': model_name,
                        }
                        # print(f"Found {model_name}")

                    if not response.get('has_more', False):
                        break
                    next_cursor = response.get('next_cursor', None)

                reset_table(
                    table_name='models',
                    item_configs=all_models,
                    delete_existing=False,
                    match_on=('name', 'api_id'),
                )
            pass

        except Exception as e:
            display_message(
                icon=QMessageBox.Critical,
                title="FalAI model sync error",
                message=f"An error occurred while syncing FalAI models: {e}"
            )
            return

    @staticmethod
    async def _fetch_models(params):
        """GET the Fal models endpoint, returning (status, body_text)."""
        params = {k: v for k, v in params.items() if v is not None}
        async with aiohttp.ClientSession() as session:
            async with session.get('https://api.fal.ai/v1/models', params=params) as resp:
                return resp.status, await resp.text()

    def _build_model_entry(self, model, api_id, mode_maps, default_kind=None):
        """Convert a Fal API model dict into a models-table entry.

        Returns (key_tuple, config) for reset_table, or None to skip.
        """
        model_name = model['endpoint_id']
        metadata = model.get('metadata', {})
        category = metadata.get('category', '') or ''
        cat_end = category.split('-')[-1].lower() if '-' in category else None
        mode = mode_maps.get(cat_end) or default_kind
        if not mode:
            print(f"Skipping {model_name} - No valid mode")
            return None

        openapi_schema = model.get('openapi', {}).get('components', {}).get('schemas', {})
        if not openapi_schema:
            print(f"Skipping {model_name} - No openapi schema")
            return None

        input_schema, output_schema = [], []
        for schema_name, schema_data in openapi_schema.items():
            if schema_name.endswith('Input'):
                properties = schema_data.get('properties', {})
                property_order = schema_data.get('x-fal-order-properties', [])
                input_schema = self.convert_all_openapi_properties(properties, property_order)
            elif schema_name.endswith('Output'):
                output_schema = schema_data

        if not input_schema:
            print(f"Skipping {model_name} - No input/output schemas")
            return None

        metadata['input_schema'] = input_schema
        metadata['output_schema'] = output_schema

        display_name = model_name
        if display_name.startswith('fal-ai/'):
            display_name = display_name[len('fal-ai/'):]

        key = (
            ('name', display_name),
            ('kind', mode),
            ('api_id', api_id),
            ('metadata', json.dumps(metadata)),
            ('provider_plugin', 'fal'),
        )
        return key, {'_model_name': model_name}

    async def upload_file(self, file_path):
        """Upload a local file to Fal CDN and return the URL."""
        url = await fal_client.upload_file_async(file_path)
        return url

    async def get_request_result(self, model_name, request_id):
        response = await fal_client.result_async(
            model_name, request_id
        )
        all_media_urls = []
        coll_keys = ['images', 'image', 'video', 'videos', 'audio', 'audios']
        coll_keys.extend([f'{s}_url' for s in coll_keys])
        for key in coll_keys:
            if key in response:
                if isinstance(response[key], dict):
                    all_media_urls.append(response[key]['url'])
                elif isinstance(response[key], list):
                    all_media_urls.extend([item['url'] for item in response[key]])
                else:
                    raise NotImplementedError(f"Unknown type: {type(response[key])}")
                    # all_media_urls.extend([item['url'] for item in response[key]])
        return all_media_urls
    
    async def get_request_status(self, model_name, request_id):
        """Return normalized status dict.

        Returns
        -------
        dict
            ``{'status': 'queued', 'position': int}``
            ``{'status': 'in_progress'}``
            ``{'status': 'completed'}``
        """
        status = await fal_client.status_async(model_name, request_id)
        if isinstance(status, fal_client.Queued):
            return {
                'status': 'queued',
                'position': getattr(status, 'position', None),
            }
        elif isinstance(status, fal_client.InProgress):
            return {'status': 'in_progress'}
        elif isinstance(status, fal_client.Completed):
            return {'status': 'completed'}
        return {'status': 'unknown'}