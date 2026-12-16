from core.managers.modules import ModulesController


class UtilsController(ModulesController):
    def __init__(self, system):
        super().__init__(
            system,
            module_type='utils',
            load_to_path='core.utils',
            class_based=False,
            inherit_from=None,
            description="Shared helper functions",
            long_description="Reusable methods, classes and helpers that don't depend on the GUI"
        )
