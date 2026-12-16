"""Generic tests not tied to a module, run in order after every
controller's tests.

Each ``test_<name>(main, ui)`` function here is one test, reported under
``[main_test]``. Raise ``unittest.SkipTest`` when there's nothing to test.
The same functions in a module's mirrored test file run after these;
its ``Scaffolded_Test(self, main, ui)`` is run by the module's controller.
"""
from utils import sql
from utils.filesystem import get_all_baked_items, get_baked_dirs


def test_test_database(main, ui):
    with ui.feature('Main/run_tests()'):
        assert sql.get_db_path().endswith('test_data.db'), (
            f"Tests are running on {sql.get_db_path()}"
        )
        assert main._real_db_path != sql.get_db_path()


def test_bootstrap(main, ui):
    with ui.feature('Main/bootstrap()'):
        tables = {
            folder.name for baked_dir in get_baked_dirs() if baked_dir.is_dir()
            for folder in baked_dir.iterdir() if folder.is_dir()
        }
        assert tables, "No baked items found"
        for table in tables:
            in_db = sql.get_results(
                f"SELECT uuid FROM `{table}` WHERE baked = 1",
                return_type='list')
            missing = [
                item['name'] for item in get_all_baked_items(table).values()
                if item['uuid'] not in in_db
            ]
            assert not missing, f"Baked {table} not in the database: {missing}"


def test_agent_tools(main, ui):
    pages = main.main_pages
    with ui.feature('Main/Agent tools/view_ui()'):
        refs = []
        text = ui.run_on_main(lambda: pages.view_ui(refs))
        assert refs, "view_ui() numbered no widgets"
        for number in range(1, len(refs) + 1):
            assert f'Tools [w{number}]:' in text, f"w{number} isn't listed"

    with ui.feature('Main/Agent tools/read_console()'):
        print('read_console marker')
        assert 'read_console marker' in pages.read_console(5)

    with ui.feature('Main/Agent tools/dump_stacks()'):
        assert 'Thread MainThread:' in ui.run_on_main(pages.dump_stacks)
