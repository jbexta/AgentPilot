import json

from core.managers.modules import ModulesController


class FieldsController(ModulesController):
    def __init__(self, system):
        super().__init__(
            system,
            module_type='fields',
            load_to_path='gui.fields',
            class_based=True,
            inherit_from='QWidget',
            description="Form field components",
            long_description="QWidget modules that represent a single data field, such as a text field, a number field, a checkbox, etc"
        )

    def test_all(self, main):
        """Test every field and return each one's ``(status, info)``
        result by name."""
        from gui.tests import test_modules
        return test_modules(self, main, self.run_field_test)

    def run_field_test(self, name, cls, main, ui):
        """A field is built from a schema entry of its type by a
        ``ConfigFields``, and shown. Its value can be saved in a config,
        and setting that value leaves it unchanged."""
        from gui.tests import _load_mirror, run_own_hook, scratch_window
        from gui.widgets.config_fields import ConfigFields

        # A field's test file can give the options its type needs as
        # ``SCHEMA``, None when it can't be built outside its page.
        options = getattr(_load_mirror(cls.__module__), 'SCHEMA', {})
        if options is None:
            return 'skip'

        def build(window):
            form = ConfigFields(parent=window, schema=[
                {'text': 'Test', 'key': 'test', 'type': name, **options},
            ])
            form.build_schema()
            return form

        with scratch_window(main, build) as form:
            field = getattr(form, 'test_wgt', None)
            assert type(field) is cls, (
                f"A {name!r} schema entry built a {type(field).__name__}, "
                f"not a {cls.__name__}"
            )
            ui.wait_until(field.isVisible,
                          message=f"{cls.__name__} isn't visible when shown")

            if hasattr(field, 'get_value'):
                value = ui.run_on_main(field.get_value)
                json.dumps(value)
                if hasattr(field, 'set_value'):
                    ui.run_on_main(lambda: field.set_value(value))
                    kept = ui.run_on_main(field.get_value)
                    assert kept == value or not (kept or value), (
                        f"Setting {cls.__name__} to its value {value!r} "
                        f"changed it to {kept!r}"
                    )

            run_own_hook(field, main, ui)
