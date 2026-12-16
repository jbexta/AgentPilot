from plugins.projects.gui.project_types.python import PythonProject
from utils.helpers import set_module_type


@set_module_type(module_type='Project_types')
class PluginProject(PythonProject):
    pass
