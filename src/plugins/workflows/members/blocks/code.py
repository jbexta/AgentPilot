import asyncio
import inspect
import json

from gui import system
from plugins.workflows.managers.environments import UNIQUE_STR
from plugins.workflows.members import Block
from utils.helpers import set_module_type


@set_module_type(module_type='Members', plugin='BLOCK', settings='code_settings')
class Code(Block):
    default_role = 'block'
    default_avatar = ':/resources/icon-code.png'
    default_name = 'Code'
    workflow_insert_mode = 'list'
    OUTPUT = str

    @property
    def INPUTS(self):
        return {
            'CONFIG': {
                'data': str,
            },
        }

    async def receive(self):
        """The entry response method for the member."""
        env_id = self.config.get('environment', None)

        envs = system.manager.environments
        _, environment = (envs.get(env_id) or envs.get_env_from_name('Local')
                          or (None, envs.default))

        lang = self.config.get('language', 'Python')
        code = await self.get_content(run_sub_blocks=False)
        # venv_name = environment.config.get('venv', 'default')
        # venv = system.manager.venvs.get(venv_name)

        # if venv_name == 'default' or not venv or not venv.has_package('ipykernel'):
        #     print(f"WARNING: ipykernel not installed in venv `{venv_name}`, using default...")
        #     venv_path = None
        # else:
        #     venv_path = venv.path
        venv_path = None

        params = self.workflow.params

        if code.strip() == '':
            result = 'No code provided'
        else:
            try:
                wrapped_code = environment.wrap_code(lang, code, params)
                result = environment.run_code(
                    lang, wrapped_code, venv_path, workflow=self.workflow)
                if inspect.isawaitable(result):
                    task = asyncio.ensure_future(result)
                    while not task.done():
                        await asyncio.wait({task}, timeout=0.2)
                        if self.workflow.stop_requested:
                            task.cancel()
                            await asyncio.wait({task})
                            return
                    result = task.result()
                if UNIQUE_STR in result:
                    result = result.split(UNIQUE_STR)[-1].strip()
            except Exception as e:
                result = json.dumps({'status': 'error', 'output': str(e)})

        try:
            code_response_json = json.loads(result)
            output = code_response_json['output'] or ''
            status = code_response_json['status']
        except Exception as e: # use current output as fallback, in case code is not wrapped
            output = result
            status = 'success'

        role = self.default_role if status == 'success' else 'error'
        yield role, output
        if status == 'error':
            raise Exception(output)
        self.save_output(role, output)

        # yield 'block', output
        # self.workflow.save_message('block', output, self.full_member_id())
