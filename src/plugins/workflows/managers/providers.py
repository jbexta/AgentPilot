
import asyncio
import json
from abc import abstractmethod

import aiohttp
import httpx
from typing_extensions import override

from gui import system
from utils import sql
from utils.helpers import set_module_type, convert_model_json_to_obj
from utils.helpers import BaseManager

# Failures to reach a provider, so a retried request can't run twice
CONNECTION_ERRORS = (
    ConnectionError, aiohttp.ClientConnectorError,
    httpx.ConnectError, httpx.ConnectTimeout,
)


@set_module_type(module_type='Managers')
class ProviderManager(BaseManager):
    @override
    def load(self):
        provider_classes = system.manager.modules.get_modules_in_folder(
            module_type='Providers',
            fetch_keys=('name', 'class',),
        )
        for name, provider_class in provider_classes:
            if name not in self:
                self[name] = provider_class(self)
            elif hasattr(self[name], 'refresh_credentials'):
                self[name].refresh_credentials()
    #     return

    #     model_res = sql.get_results("""
    #         SELECT
    #             CASE
    #                 WHEN json_extract(a.config, '$.litellm_prefix') != '' THEN
    #                     json_extract(a.config, '$.litellm_prefix') || '/' || json_extract(m.config, '$.model_name')
    #                 ELSE
    #                     json_extract(m.config, '$.model_name')
    #             END AS model_name,
    #             m.name AS alias,
    #             m.config AS model_config,
    #             a.config AS api_config,
    #             a.provider_plugin AS provider,
    #             m.kind,
    #             m.api_id,
    #             a.name AS api_name,
    #             COALESCE(a.api_key, '')
    #         FROM models m
    #         LEFT JOIN apis a 
    #             ON m.api_id = a.id""")
    #     for model_name, alias, model_config, api_config, provider, kind, api_id, api_name, api_key in model_res:
    #         if provider is None:
    #             print(f"Skipping model '{model_name}' with no provider.")
    #             continue
    #         if provider not in self:
    #             provider_class = system.manager.modules.get_module_class(
    #                 module_type='Providers',
    #                 module_name=provider,
    #             )
    #             if not provider_class:
    #                 continue
    #             provider_obj = provider_class(self, api_id=api_id)
    #             self[provider] = provider_obj

    #         self[provider].insert_model(model_name, alias, model_config, kind, api_id, api_name, api_config, api_key)

    #         if api_name.lower() == 'openai':
    #             self[provider].visible_tabs = ['Chat', 'Speech']
    #         if api_name.lower() == 'elevenlabs':
    #             pass

    # def get_model(self, model_obj):  # provider, model_name):
    #     model_obj = convert_model_json_to_obj(model_obj)
    #     model_provider = self.get(model_obj.get('provider'))
    #     if not model_provider:
    #         return None
    #     return model_provider.get_model(model_obj)

    # async def run_model(self, model_obj, **kwargs):
    #     model_obj = convert_model_json_to_obj(model_obj)
    #     provider = self.get(model_obj['provider'])
    #     if provider is None:
    #         raise ValueError(f"Provider '{model_obj['provider']}' not found.")
    #     rr = await provider.run_model(model_obj, **kwargs)
    #     return rr

    # async def get_structured_output(self, model_obj, **kwargs):
    #     model_obj = convert_model_json_to_obj(model_obj)
    #     provider = self.get(model_obj['provider'])
    #     if provider is None:
    #         raise ValueError(f"Provider '{model_obj['provider']}' not found.")
    #     if not hasattr(provider, 'get_structured_output'):
    #         return None
    #     return await provider.get_structured_output(model_obj, **kwargs)

    # def get_model_parameters(self, model_obj, incl_api_data=True):
    #     model_obj = convert_model_json_to_obj(model_obj)
    #     model_provider = self.get(model_obj.get('provider'))
    #     if not model_provider:
    #         return {}
    #     return model_provider.get_model_parameters(model_obj, incl_api_data)

    # # async def get_scalar(self, prompt, single_line=False, num_lines=0, model_obj=None):
    # #     model_obj = convert_model_json_to_obj(model_obj)
    # #     provider = self.get(model_obj['provider'])
    # #     if provider is None:
    # #         raise ValueError(f"Provider '{model_obj['provider']}' not found.")
    # #     if not hasattr(provider, 'get_scalar'):
    # #         return None
    # #     return provider.get_scalar(prompt, single_line, num_lines, model_obj)


class Provider:
    OPENAPI_TYPE_MAP = {
        'string': 'text',
        'boolean': 'boolean',
        'integer': 'integer',
        'number': 'float',
        'array': 'list',
        'media_upload': 'media_upload',
    }

    API_NAME = None

    def __init__(self, parent):
        self.parent = parent

    def _get_api_key(self):
        """Retrieve and resolve the provider's API key from DB."""
        api_key = sql.get_scalar(
            "SELECT api_key FROM apis WHERE LOWER(name) = ?",
            (self.API_NAME,),
        )
        return system.manager.secrets.resolve_provider(api_key) if api_key is not None else None

    def _headers(self, api_key):
        return {
            'Authorization': f'Bearer {api_key}',
            'Content-Type': 'application/json',
        }

    def _prepare_model(self, model_obj):
        """Return ``(model_name, api_key, arguments)`` for a model request,
        with the model's stored params merged into ``model_params``."""
        model_obj = convert_model_json_to_obj(model_obj)
        model_params = {
            **model_obj.get('model_params', {}),
            **system.manager.models.get_model(model_obj),
        }
        arguments = {
            k: v for k, v in model_params.items()
            if k not in ('api_key', 'api_base')
        }
        return model_obj['_model_name'], model_params.get('api_key'), arguments

    @staticmethod
    def _media_url(value):
        """Media upload fields store {"url": ..., "local_path": ...} --
        extract just the URL before sending to the API."""
        if not isinstance(value, str):
            return value
        try:
            obj = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return value
        if isinstance(obj, dict) and len(obj) == 2:
            if 'url' in obj and 'local_path' in obj:
                return obj['url']
        return value

    @staticmethod
    def _queued(provider, request_id, model_name):
        yield json.dumps({
            'request_id': request_id,
            'model_name': model_name,
            'provider': provider,
            'status': 'queued',
        })

    @abstractmethod
    async def run_model(self, model_obj, **kwargs):
        pass

    def resolve_schema(self, schema):
        """Resolve complex JSON schemas into a single type.

        Returns
        -------
        tuple
            (resolved_schema_dict, is_nullable)
        """
        is_nullable = False

        if 'anyOf' in schema or 'oneOf' in schema:
            choices = schema.get('anyOf') or schema.get('oneOf')
            valid_options = []

            for choice in choices:
                if choice.get('type') == 'null':
                    is_nullable = True
                else:
                    valid_options.append(choice)

            if valid_options:
                inner_number = next(
                    (c for c in valid_options
                        if c.get('type') == 'number'), None
                )
                inner_integer = next(
                    (c for c in valid_options
                        if c.get('type') == 'integer'), None
                )
                inner_enum = next(
                    (c for c in valid_options
                        if c.get('enum')), None
                )
                inner_string = next(
                    (c for c in valid_options
                        if c.get('type') == 'string'), None
                )
                inner_array = next(
                    (c for c in valid_options
                        if c.get('type') == 'array'), None
                )

                chosen = valid_options[0]

                if len(valid_options) == 2:
                    if inner_number and inner_integer:
                        chosen = inner_number
                        if 'le' in schema:
                            chosen['maximum'] = float(schema['le'])
                        if 'ge' in schema:
                            chosen['minimum'] = float(schema['ge'])
                    elif inner_enum and inner_string:
                        chosen = inner_enum
                    elif inner_array and inner_string:
                        chosen = inner_array

                chosen_schema, inner_nullable = self.resolve_schema(
                    chosen
                )
                return chosen_schema, (is_nullable or inner_nullable)

            return {'type': 'null'}, True

        elif 'allOf' in schema:
            merged_schema = {}
            for sub_schema in schema['allOf']:
                resolved_sub, _ = self.resolve_schema(sub_schema)
                merged_schema.update(resolved_sub)
            return merged_schema, False

        return schema, False

    async def get_request_status(self, model_name, request_id):
        """Return normalized status dict for a queued request.

        Returns
        -------
        dict
            One of:
            ``{'status': 'queued', 'position': int|None}``
            ``{'status': 'in_progress'}``
            ``{'status': 'completed'}``
        """
        raise NotImplementedError

    async def get_request_result(self, model_name, request_id):
        """Return a list of media URLs for a completed request.

        Returns
        -------
        list[str]
            Downloadable media URLs.
        """
        raise NotImplementedError

    async def wait_for_result(self, model_name, request_id):
        """Poll a queued request until it completes, backing off from 2 to
        10 seconds, and return its media URLs. A poll that can't reach the
        provider is retried at the next one."""
        delay = 2
        while True:
            try:
                status = await self.get_request_status(model_name, request_id)
            except CONNECTION_ERRORS:
                status = {}
            if status.get('status') == 'completed':
                return await self.get_request_result(model_name, request_id)
            if status.get('status') == 'failed':
                raise RuntimeError(f"Media generation failed for {model_name}")
            await asyncio.sleep(delay)
            delay = min(delay * 1.5, 10)
    
    def convert_all_openapi_properties(self, properties, property_order=None, required_fields=None):
        if property_order is not None:
            properties = {
                **{k: properties[k] for k in property_order if k in properties},
                **properties
            }

        input_schema = []
        last_property = {}
        row_key_counter = 0
        for property_name, raw_property_data in properties.items():
            property_data, allow_none = self.resolve_schema(raw_property_data)
            new_property = self.convert_openapi_property(
                property_name, property_data,
                raw_property_data=raw_property_data,
                allow_none=allow_none,
            )

            if required_fields is not None:
                has_toggle = property_name not in required_fields
                # A checkbox with a known default already expresses both of its
                # states — a presence toggle on top of it is redundant.
                if new_property.get('type') == 'boolean' and new_property.get('default') is not None:
                    has_toggle = False
                new_property['has_toggle'] = has_toggle

            if new_property.get('stretch_x') and new_property.get('stretch_y'):
                if last_property.get('stretch_x') and last_property.get('stretch_y'):
                    input_schema[-1]['row_key'] = row_key_counter
                    new_property['row_key'] = row_key_counter
                    row_key_counter += 1

            last_property = new_property
            input_schema.append(new_property)
        
        return input_schema


    
    def convert_openapi_property(self, property_name, property_data,
                                 raw_property_data=None,
                                 allow_none=False):
        """Convert an OpenAPI schema property to internal schema format.

        Parameters
        ----------
        property_name : str
            The property key name.
        property_data : dict
            The resolved schema dict (after resolve_schema).
        raw_property_data : dict, optional
            The original unresolved schema dict for default/description
            fallback. Defaults to property_data if None.
        allow_none : bool
            Whether the field is nullable.

        Returns
        -------
        dict
            A property dict ready for input_schema.
        """
        if raw_property_data is None:
            raw_property_data = property_data

        default_val = raw_property_data.get(
            'default', property_data.get('default')
        )

        prop_type = property_data.get('type', 'string')
        if prop_type not in self.OPENAPI_TYPE_MAP:
            print(
                f"Warning: Unknown type '{prop_type}' for "
                f"{property_name}. Defaulting to text."
            )
            property_type = 'text'
        else:
            property_type = self.OPENAPI_TYPE_MAP[prop_type]

        # Detect media upload: URI format (Replicate pattern)
        prop_format = property_data.get('format', '')
        if prop_type == 'string' and prop_format == 'uri':
            property_type = 'media_upload'

        # Detect media upload: title-based (Fal/Wavespeed pattern)
        title = property_data.get('title', property_name)
        media_names = {
            'image', 'video', 'audio',
            'image_url', 'video_url', 'audio_url',
        }
        url_media_names = {n for n in media_names if n.endswith('_url')}
        c_title = title.replace(' ', '_').lower()
        if c_title in media_names:
            property_type = 'media_upload'
        elif c_title.endswith('_url') and any(
            mt in c_title for mt in url_media_names
        ):
            property_type = 'media_upload'

        enum = property_data.get('enum')
        if enum:
            property_type = tuple(enum)

        if default_val is None and property_type == 'text':
            default_val = ''

        # Strip trailing ' url' / ' urls' from title
        for suffix in ('url', 'urls'):
            if title.lower().endswith(f' {suffix}'):
                title = title[:-len(suffix) - 1]

        new_property = {
            'key': property_name,
            'text': title,
            'type': property_type,
            'default': default_val,
        }

        desc = (raw_property_data.get('description')
                or property_data.get('description'))
        if desc:
            new_property['tooltip'] = desc

        if allow_none or property_data.get('nullable'):
            new_property['has_toggle'] = True

        if property_type == 'text':
            is_prompt = 'prompt' in property_name.lower()
            is_lyrics = property_name.lower() == 'lyrics'
            if is_prompt or is_lyrics:
                new_property['num_lines'] = 2
                new_property['stretch_x'] = True
                new_property['stretch_y'] = True
                new_property['label_position'] = 'top'
                new_property['highlighter'] = 'xml'
                new_property['fold_mode'] = 'xml'
                new_property['format_blocks'] = True
                if is_prompt:
                    new_property['wrap_text'] = True

        elif property_type == 'list':
            items = property_data.get('items', {})
            of_type = items.get('type', 'string')
            if of_type == 'string' and items.get('format') == 'uri':
                of_type = 'media_upload'
            if ' urls' in property_data.get('title', '').lower():
                of_type = 'media_upload'
            new_property['of_type'] = self.OPENAPI_TYPE_MAP.get(
                of_type, 'text'
            )
            if new_property['of_type'] == 'media_upload':
                new_property['label_position'] = 'top'

        elif property_type in ('integer', 'float'):
            if property_type == 'integer':
                default_min = -2147483648
                default_max = 2147483647
            else:
                default_min = -3.402823466e+38
                default_max = 3.402823466e+38
            new_property['minimum'] = property_data.get(
                'minimum', default_min
            )
            new_property['maximum'] = property_data.get(
                'maximum', default_max
            )

        return new_property



    # def sync_chat(self):
    #     """Implement this method to show sync button for chat models"""
    #     pass

    # class ChatConfig(ConfigFields):
    #     """Implement this method to show custom config tab in chat tab"""
    #     def __init__(self, parent):
    #         super().__init__(parent=parent)
    #         self.schema = []

    # class ChatModelParameters(ConfigFields):
    #     """Implement this method to show custom parameters for chat models"""
    #     def __init__(self, parent):
    #         super().__init__(parent=parent)
    #         self.schema = []

