import json
import sys

from gui import system
from plugins.workflows.environments.docker import Docker
from plugins.workflows.environments.safe_integrated import (
    SafeIntegratedEnvironment)
from plugins.workflows.managers.environments import Environment
from utils import console_log, sql

ENVS = {
    'ZZ_env_unknown': {'environment_type': 'ZZNoSuchType'},
    'ZZ_env_docker': {'environment_type': 'docker'},
}


def test_environments(main, ui):
    envs = system.manager.environments
    try:
        ids = {name: ui.run_on_main(lambda n=name, c=config: envs.add(n, config=c))
               for name, config in ENVS.items()}
        plain_id = sql.execute(
            "INSERT INTO environments (name, config) VALUES (?, ?)",
            ('ZZ_env_plain', json.dumps({'environment_type': 'docker'})))

        with ui.feature('Plugins/workflows/Managers/environments/load()'):
            ui.run_on_main(envs.load)
            assert plain_id not in envs, (
                "An environment that isn't encrypted was loaded")
            sql.execute("DELETE FROM environments WHERE id = ?", (plain_id,))
            name, env = envs[ids['ZZ_env_unknown']]
            assert name == 'ZZ_env_unknown', name
            assert isinstance(env, SafeIntegratedEnvironment), (
                "An unknown type didn't fall back to safe_integrated")
            assert env.config == {'environment_type': 'ZZNoSuchType',
                                  '_env_id': ids['ZZ_env_unknown']}, env.config
            assert isinstance(envs[ids['ZZ_env_docker']][1], Docker), (
                "The environment type's module wasn't used")
            assert isinstance(envs.default, SafeIntegratedEnvironment), (
                "There's no built-in default environment")

        with ui.feature(
                'Plugins/workflows/Managers/environments/get_env_from_name()'):
            assert envs.get_env_from_name('ZZ_env_unknown') == (
                ids['ZZ_env_unknown'], env)
            assert envs.get_env_from_name('ZZ_env_missing') is None

        with ui.feature('Plugins/workflows/Managers/environments'):
            rows = sql.get_results("SELECT id, name FROM environments")
            assert set(envs) == {row[0] for row in rows}, sorted(envs)
            for env_id, name in rows:
                held_name, held_env = envs[env_id]
                assert held_name == name, (held_name, name)
                assert held_env.config['_env_id'] == env_id, held_env.config
    finally:
        for name in (*ENVS, 'ZZ_env_plain'):
            sql.execute("DELETE FROM environments WHERE name = ?", (name,))
        ui.run_on_main(envs.load)


def test_environment_run_code(main, ui):
    env = Environment({})
    with ui.feature('Plugins/workflows/Managers/environments/'
                    'Environment.run_code()'):
        output = ui.run_on_main(lambda: env.run_code('Python', (
            "print(type(system.manager).__name__, sql.__name__)\n"
            "print(json.dumps({'a': 1}))")))
        assert output == 'SystemManager utils.sql\n{"a": 1}\n', output
        stdout = sys.stdout
        try:
            ui.run_on_main(lambda: env.run_code(
                'Python', 'raise RuntimeError("zz boom")'))
        except RuntimeError:
            pass
        else:
            raise AssertionError("An error in the code was hidden")
        assert sys.stdout is stdout, "stdout wasn't restored after an error"
        output = ui.run_on_main(lambda: env.run_code('Python', (
            "import threading\n"
            "t = threading.Thread(target=print, args=('zz other thread',))\n"
            "t.start()\n"
            "t.join()\n"
            "print('mine')")))
        assert output == 'mine\n', output
        assert 'zz other thread' in console_log.tail(200), (
            "Another thread's print was captured instead of logged")


def test_environment_modules(main, ui):
    with ui.feature('Plugins/workflows/Environments'):
        modules = dict(system.manager.modules.get_modules_in_folder(
            module_type='Environments', fetch_keys=('name', 'class')))
        assert {'docker', 'safe_integrated'} <= set(modules), sorted(modules)
        assert 'integrated' not in modules, "integrated isn't disabled"
        for name, cls in modules.items():
            assert callable(getattr(cls, 'run_code', None)), (
                f"Environment {name!r} can't run code")
