"""The projects plugin's module types."""
from plugins.projects.core.web_stacks.base import WebStack
from plugins.projects.gui.project_types.general import GeneralProject

TYPES = (
    ('web_stacks', 'plugins.projects.core.web_stacks', WebStack,
     {'node', 'php', 'python', 'static', 'wamp', 'xampp'}),
    ('project_types', 'plugins.projects.gui.project_types', GeneralProject,
     {'general', 'website', 'android', 'application', 'plugin'}),
)


def test_module_types(main, ui):
    from gui import system
    with ui.feature('Plugins/projects/Module types'):
        controllers = system.manager.modules.type_controllers
        for key, load_to_path, base, names in TYPES:
            controller = controllers.get(key)
            assert controller is not None, f"No {key} module type"
            assert controller.load_to_path == load_to_path
            assert controller.description, f"{key} has no description"
            modules = dict(controller.get_modules(fetch_keys=('name', 'class')))
            assert names <= set(modules), (
                f"{key} misses {names - set(modules)}")
            assert 'base' not in modules, f"{key} lists its base module"
            for name in names:
                assert issubclass(modules[name], base), (
                    f"{key} module {name} isn't a {base.__name__}")
