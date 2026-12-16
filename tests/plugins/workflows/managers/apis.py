
from gui import system
from utils import sql

TEST_API = 'ZZ_test_api'
TEST_ENV = 'ZZ_TEST_API_KEY_ENV'


def test_apis(main, ui):
    apis = system.manager.apis
    environment = sql.disposable_secrets
    assert environment is not None
    env_key = '$' + TEST_ENV
    old_env = environment.pop(env_key, None)
    try:
        with ui.feature('Plugins/workflows/Managers/apis/load()'):
            api_id = sql.execute(
                "INSERT INTO apis (name, client_key, api_key, config) "
                "VALUES (?, ?, ?, '{\"x\": 1}')",
                (TEST_API, f'${TEST_ENV}', f'${TEST_ENV}'))
            ui.run_on_main(apis.load)
            assert apis[TEST_API] == {
                'client_key': '', 'api_key': '', 'config': {'x': 1},
            }, f"Unset env var didn't load as empty: {apis[TEST_API]}"
            environment[env_key] = 'zz-not-a-real-key'
            ui.run_on_main(apis.load)
            assert apis[TEST_API]['api_key'] == 'zz-not-a-real-key'
            assert apis[TEST_API]['client_key'] == 'zz-not-a-real-key'

        with ui.feature('Plugins/workflows/Managers/apis'):
            names = sql.get_results("SELECT name FROM apis",
                                    return_type='list')
            assert set(apis) == set(names), (
                f"APIs held: {sorted(apis)}, rows: {sorted(names)}")
            sql.execute("UPDATE apis SET api_key = 'zz-plain', config = ? "
                        "WHERE id = ?", ('{"y": 2}', api_id))
            ui.run_on_main(apis.load)
            assert apis[TEST_API] == {
                'client_key': 'zz-not-a-real-key', 'api_key': 'zz-plain',
                'config': {'y': 2}}, apis[TEST_API]

        with ui.feature('Plugins/workflows/Managers/apis/delete()'):
            sql.execute(
                "INSERT INTO models (api_id, name, kind, config) "
                "VALUES (?, 'ZZ_api_model', 'CHAT', '{}')", (api_id,))
            ui.run_on_main(lambda: apis.delete(api_id))
            assert not sql.get_scalar(
                "SELECT COUNT(*) FROM apis WHERE id = ?", (api_id,))
            assert not sql.get_scalar(
                "SELECT COUNT(*) FROM models WHERE api_id = ?", (api_id,)), (
                "Deleting the API left its models")
            assert TEST_API not in apis

        with ui.feature('Plugins/workflows/Managers/apis/no agent tools'):
            names = {t['name'] for t in ui.run_on_main(
                system.manager.tools.get_manager_tools)}
            assert not any(n.startswith('apis_') for n in names), (
                f"APIs offered as tools: {sorted(names)}")
    finally:
        if old_env is None:
            environment.pop(env_key, None)
        else:
            environment[env_key] = old_env
        ids = sql.get_results("SELECT id FROM apis WHERE name = ?",
                              (TEST_API,), return_type='list')
        for api_id in ids:
            sql.execute("DELETE FROM models WHERE api_id = ?", (api_id,))
        sql.execute("DELETE FROM apis WHERE name = ?", (TEST_API,))
        ui.run_on_main(apis.load)
