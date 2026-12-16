import json

from utils import sql
from utils.helpers import set_module_type
from utils.reset import reset_table
from plugins.workflows.providers.litellm import LitellmProvider, CHAT_INPUT_SCHEMA
from plugins.workflows.utils import ollama


@set_module_type(module_type='Providers')
class LocalProvider(LitellmProvider):
    """Models on this machine, served by Ollama's OpenAI-compatible API."""
    API_NAME = 'local'
    ACCEPTED_KEYS_WITH_API = LitellmProvider.ACCEPTED_KEYS_WITH_API + ['custom_llm_provider']

    def __init__(self, parent):
        super().__init__(parent)
        if not sql.get_scalar("SELECT 1 FROM apis WHERE provider_plugin = 'local'"):
            config = {
                'api_base': f'{ollama.BASE_URL}/v1',
                'api_key': 'ollama',
                'custom_llm_provider': 'openai',
            }
            sql.execute("INSERT INTO apis (name, provider_plugin, config) VALUES ('Local', 'local', ?)", (json.dumps(config),))

    async def sync_models(self):
        if not await ollama.is_running():
            return

        api_id = sql.get_scalar("SELECT id FROM apis WHERE provider_plugin = 'local'")
        models = await ollama.list_models()
        reset_table(
            table_name='models',
            item_configs={
                (
                    ('name', name.removeprefix('hf.co/')),
                    ('kind', kind),
                    ('api_id', api_id),
                    ('provider_plugin', 'local'),
                    ('metadata', json.dumps({'input_schema': CHAT_INPUT_SCHEMA} if kind == 'CHAT' else {})),
                ): {'_model_name': name}
                for name, kind in models
            },
            delete_existing=False,
            match_on=('name', 'api_id'),
        )
        names = [name.removeprefix('hf.co/') for name, _ in models]
        sql.execute(
            f"DELETE FROM models WHERE api_id = ? AND name NOT IN ({', '.join('?' * len(names))})",
            (api_id, *names),
        )
