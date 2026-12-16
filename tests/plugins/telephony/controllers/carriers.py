import asyncio
from types import SimpleNamespace

from gui import system


def test_carriers(main, ui):
    with ui.feature('Plugins/telephony/Carriers'):
        modules = system.manager.modules
        controller = modules.type_controllers['carriers']
        assert (controller.load_to_path, controller.inherit_from) == (
            'plugins.telephony.carriers', 'Carrier')
        classes = dict(modules.get_modules_in_folder(
            module_type='Carriers', fetch_keys=('name', 'class')))
        assert {'telnyx', 'twilio'} <= set(classes), classes
        base = type(system.manager.telephony).start_call.__globals__[
            'Carrier']
        for name, cls in classes.items():
            assert issubclass(cls, base) and cls.name == name, name

        provider = base(SimpleNamespace())
        assert provider.parse_webhook({}, {'event': 'x'}) is None
        loop = ui.run_on_main(asyncio.get_event_loop)
        assert asyncio.run_coroutine_threadsafe(provider.connect_contact(
            'leg', '+441', '+442'), loop).result(5) is None, (
            "A provider that rings the contact itself shouldn't return a leg")
