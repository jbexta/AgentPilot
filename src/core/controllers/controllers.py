from core.managers.modules import ModulesController


class ControllersController(ModulesController):
    def __init__(self, system):
        super().__init__(
            system, 
            module_type='controllers', 
            load_to_path='core.controllers',
            class_based=True,
            inherit_from='ModulesController',
            description="Module type management controllers",
            long_description="Define different types of modules and how they're tested"
        )