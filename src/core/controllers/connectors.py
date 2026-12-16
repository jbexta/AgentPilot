from core.managers.modules import ModulesController

CONNECTOR_METHODS = ('execute', 'get_results', 'get_scalar', 'define_table')


class ConnectorsController(ModulesController):
    def __init__(self, system):
        super().__init__(
            system,
            module_type='connectors',
            load_to_path='core.connectors',
            class_based=True,
            inherit_from=None,
            description="Database connection modules",
            long_description="Handle connections to external sources such as databases"
        )

    def test_all(self, main):
        """Test every connector and return each one's ``(status, info)``
        result by name."""
        from gui.tests import test_modules
        return test_modules(self, main, self.run_connector_test)

    def run_connector_test(self, name, cls, main, ui):
        """A database connector has the query methods that managers and
        ``utils.sql`` call on a ``db_connector``."""
        missing = [
            method for method in CONNECTOR_METHODS
            if not callable(getattr(cls, method, None))
        ]
        if len(missing) == len(CONNECTOR_METHODS):
            return 'skip'  # not a database connector
        assert not missing, f"{cls.__name__} has no {', '.join(missing)}"
