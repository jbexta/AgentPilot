from plugins.grok.utils import usage
from plugins.workflows.members.base import AcpAgent
from utils.helpers import set_module_type


@set_module_type(module_type='Members', settings='grok_settings')
class Grok(AcpAgent):
    agent_name = 'Grok'
    context_files = ('AGENTS.md',)
    skills_dir = '.grok/skills'
    command = ('grok', 'agent', 'stdio')
    install_hint = 'Install it with `curl -fsSL https://x.ai/cli/install.sh | bash`, then run `grok login`.'
    api_key_env_vars = ('XAI_API_KEY',)
    subscription_auth_method = 'grok.com'

    get_usage = classmethod(usage.get_usage)
    read_tokens = staticmethod(usage.read_tokens)

    async def _open_session(self, client, caps, working_dir, mcp_servers):
        new_session = await super()._open_session(client, caps, working_dir, mcp_servers)
        options = {'model': self.config.get('chat.grok_model'), 'reasoning_effort': self.config.get('chat.effort')}
        for config_id, value in options.items():
            if value:
                await client.request('session/set_config_option', {
                    'sessionId': self._session_id, 'configId': config_id, 'value': {'value': value}})
        return new_session
