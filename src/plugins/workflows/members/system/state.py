from gui import system
from plugins.workflows.members import Member
from utils.helpers import set_module_type


@set_module_type(module_type='Members', settings='set_variable_settings')
class SetVariable(Member):
    """Saves a global variable, usable as `{{ variable }}` in any template,
    in this and later runs."""
    default_avatar = ':/resources/icon-notif.png'
    default_name = 'Set Variable'
    workflow_insert_mode = 'single'
    OUTPUT = None

    @property
    def INPUTS(self):
        return {
            'CONFIG': {
                'variable': str,
                'value': str,
            },
        }


    async def receive(self):
        name = self.config.get('variable', '').strip()
        if not name:
            raise ValueError('Set Variable needs a variable name')
        value = await self.format_config_value('value')
        system.manager.variables[name] = value
        content = f'Set `{name}` to: {value}'
        yield 'sys', content
        self.save_output('sys', content)
