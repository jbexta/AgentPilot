import json

from core.managers.modules import ModulesController
from utils.helpers import BaseManager


class ManagersController(ModulesController):
    def __init__(self, system):
        super().__init__(
            system,
            module_type='managers',
            load_to_path='core.managers',
            class_based=True,
            inherit_from='BaseManager',
            description="System-level management modules",
            long_description="Initialized on startup, often a collection and have CRUD abilities with persistance to a database table"
        )

    def test_all(self, main):
        """Test every manager and return each one's ``(status, info)``
        result by name."""
        from gui.tests import test_modules
        return test_modules(self, main, self.run_manager_test)

    def run_manager_test(self, name, cls, main, ui):
        """A manager is built on startup as an attribute of the system
        manager, named after its module, and can be loaded again. One with
        a table that offers the item tools to agents can list its rows and
        get any of them."""
        from gui import system
        from gui.tests import run_own_hook

        manager = getattr(system.manager, name, None)
        assert type(manager) is cls, (
            f"system.manager.{name} is a {type(manager).__name__}, "
            f"not the {cls.__name__} of the module"
        )

        ui.run_on_main(manager.load)

        if isinstance(manager, BaseManager) and manager.table_name:
            table = manager.db_connector.get_scalar(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name = ?", (manager.table_name,))
            assert table, f"{name} has no {manager.table_name!r} table"

            if manager.llm_crud:
                items = json.loads(ui.run_on_main(manager.list_items))
                for item in items[:1]:
                    row = json.loads(
                        ui.run_on_main(lambda: manager.get_item(item['id'])))
                    assert row['name'] == item['name'], (
                        f"{name}.get_item({item['id']}) returned "
                        f"{row['name']!r}, listed as {item['name']!r}"
                    )

        run_own_hook(manager, main, ui)
