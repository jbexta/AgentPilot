from plugins.muse_code.utils import usage
from plugins.workflows.members.base import AcpAgent
from utils.helpers import set_module_type


@set_module_type(module_type='Members', settings='acp_agent_settings')
class MuseCode(AcpAgent):
    agent_name = 'Muse'
    context_files = ('AGENTS.md',)
    skills_dir = '.agents/skills'
    command = ('muse', 'acp')
    install_hint = 'Install it with `curl -fsSL https://dev.meta.ai/install.sh | bash`, then run `muse login`.'
    api_key_env_vars = ('META_API_KEY',)

    get_usage = classmethod(usage.get_usage)
    read_tokens = staticmethod(usage.read_tokens)

    async def _start_turn(self):
        *turn, env = await super()._start_turn()
        return *turn, {**env, 'MUSE_EXPERIMENTAL_ACP': 'on'}
