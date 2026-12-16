import textwrap

from gui import system

F = 'Plugins/workflows/Engine/Module types'


def test_module_types(main, ui):
    from plugins.workflows.bubbles import MessageBubble
    controllers = system.manager.modules.type_controllers

    with ui.feature(F):
        expected = {'members': 'Member', 'behaviors': None,
                    'bubbles': 'MessageBubble', 'environments': None,
                    'providers': 'Provider'}
        for module_type, inherit_from in expected.items():
            controller = controllers.get(module_type)
            assert controller is not None, f"No {module_type} module type"
            assert controller.inherit_from == inherit_from, (
                f"{module_type} modules inherit from "
                f"{controller.inherit_from!r}")
        names = {n.lower() for n in
                 system.manager.modules.get_modules_in_folder('Members')}
        assert {'agent', 'workflow', 'text'} <= names, (
            f"The member modules are {names}")

    with ui.feature(F + '/new bubble'):
        code = textwrap.dedent(
            controllers['bubbles'].initial_content('my fancy bubble'))
        namespace = {}
        exec(compile(code, '<new bubble>', 'exec'), namespace)
        bubble_class = namespace.get('Bubble_My_fancy_bubble')
        assert bubble_class is not None, (
            f"The new module defines {sorted(namespace)}")
        assert issubclass(bubble_class, MessageBubble)
