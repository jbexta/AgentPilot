import json

from core.managers.modules import ModulesController


class WidgetsController(ModulesController):
    def __init__(self, system):
        super().__init__(
            system,
            module_type='widgets',
            load_to_path='gui.widgets',
            class_based=True,
            inherit_from='QWidget',
            description="Reusable UI widget components",
            long_description="QWidget modules that can be used as a component of a page or used as a workflow member settings widget"
        )

    def test_all(self, main):
        """Test every widget and return each one's ``(status, info)``
        result by name."""
        from gui.tests import test_modules
        return test_modules(self, main, self.run_widget_test)

    def run_widget_test(self, name, cls, main, ui):
        """Every instance of a widget that has been shown gives a config
        that can be saved. A widget's own ``Scaffolded_Test`` runs where
        it's used, in the pages' tests."""
        from PySide6.QtCore import Qt

        def unsaveable():
            widgets = [
                w for w in main.findChildren(cls)
                if w.testAttribute(Qt.WA_WState_Created)
            ]
            failures = []
            for widget in widgets:
                if not callable(getattr(widget, 'get_config', None)):
                    continue
                try:
                    json.dumps(widget.get_config())
                except Exception as e:
                    failures.append(
                        f"{type(widget).__name__}: {type(e).__name__}: {e}")
            return len(widgets), failures

        count, failures = ui.run_on_main(unsaveable)
        if not count:
            return 'skip'
        assert not failures, (
            f"{len(failures)} of {count} {cls.__name__} widgets can't give "
            f"their config:\n" + '\n'.join(failures)
        )
