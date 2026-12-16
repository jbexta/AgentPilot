import sys
import time

from gui import system
from gui.tests import _load_mirror
from plugins.workflows.environments.safe_integrated import (
    SafeIntegratedEnvironment)
from plugins.workflows.utils.jsonrpc import JsonRpcError
from utils import sql

_wf = _load_mirror('plugins.workflows.members.workflow')
P = 'Plugins/workflows/Environments/safe_integrated'
ENV_NAME = 'ZZ_env_safe_integrated'


def _run(env, code, timeout=60):
    return _wf._on_loop(env.run_code('Python', code), timeout)


def _error(env, code, kind=Exception):
    try:
        _run(env, code)
    except kind as e:
        return str(e)
    raise AssertionError(f"{code!r} didn't fail")


def test_safe_integrated_run_code(main, ui):
    env = SafeIntegratedEnvironment({
        'safe.imports': ['math', 'datetime', 'collections'],
        'safe.methods': ['sql.get_scalar'],
    })
    try:
        with ui.feature(P + '/run_code()'):
            output = _run(env, "x = [i * 2 for i in range(3)]\n"
                               "x += [9]\nprint(sorted(x), sum(x))")
            assert output == '[0, 2, 4, 9] 15\n', output
            message = _error(env, 'raise KeyError("zz")', JsonRpcError)
            assert message == "KeyError: 'zz'", message
            assert 'invalid syntax' in _error(env, 'def ('), (
                "A syntax error wasn't reported")
            assert _run(env, "class A:\n    def __init__(self):\n"
                             "        self.x = 3\nprint(A().x)") == '3\n'
            try:
                _wf._on_loop(env.run_code('Bash', 'echo hi'))
            except ValueError as e:
                assert "Language 'Bash' is not supported" in str(e)
            else:
                raise AssertionError("Bash ran in the safe environment")

        with ui.feature(P + '/imports'):
            assert _run(env, "import math\nfrom datetime import date\n"
                             "print(math.sqrt(16), date(2020, 1, 2))"
                        ) == '4.0 2020-01-02\n'
            assert _run(env, "from datetime import date\n"
                             "print(date.today().year > 2000)") == 'True\n', (
                "The interpreter's own import of `time` was blocked")
            for code, expected in {
                'import os': "Importing 'os' is not allowed",
                'import json': "Importing 'json' is not allowed",
                'import datetime\ndatetime.sys':
                    "has no attribute 'sys'",
                'from collections import abc':
                    "cannot import name 'abc'",
                "open('/etc/hosts')": "name 'open' is not defined",
                '().__class__': 'starts with "_"',
                "getattr((), '__class__')": 'starts with "_"',
                'g = (x for x in [1])\ng.gi_frame': 'restricted name',
                "'{0.__class__}'.format(1)": 'not safe',
                'import math\nmath.pi = 3': 'attribute-less object',
            }.items():
                message = _error(env, code)
                assert expected in message, (code, message)

        with ui.feature(P + '/app methods'):
            assert _run(env, "print(sql.get_scalar('SELECT 41 + 1'))"
                        ) == '42\n'
            message = _error(env, "sql.execute('DELETE FROM zz')")
            assert 'not an allowed app method' in message, message
            assert "name 'system' is not defined" in _error(
                env, 'system.manager'), "The worker exposed `system`"
            outside = SafeIntegratedEnvironment(
                {'safe.methods': ['os.system']})
            try:
                message = _error(outside, "os.system('echo hi')")
                assert 'not an allowed app method' in message, message
            finally:
                outside.close()

        with ui.feature(P + '/workers'):
            worker = env.idle_workers[0]
            _run(env, 'x = 1')
            assert env.idle_workers == [worker], "The worker wasn't reused"
            assert 'NameError' in _error(env, 'print(x)'), (
                "A run saw the previous run's variables")

            async def both():
                import asyncio
                return await asyncio.gather(
                    env.run_code('Python', 'print(1)'),
                    env.run_code('Python', 'print(2)'))
            assert _wf._on_loop(both()) == ['1\n', '2\n']
            assert len(env.idle_workers) == 2, env.idle_workers

        with ui.feature(P + '/timeout'):
            env.config['safe.timeout'] = 0.02
            worker = env.idle_workers[-1]
            started = time.monotonic()
            message = _error(env, 'while True:\n    pass', TimeoutError)
            assert 'ran for over' in message, message
            assert time.monotonic() - started < 10
            ui.wait_until(lambda: worker.exited.done(),
                          message="The timed out worker wasn't killed")
            assert worker not in env.idle_workers
            del env.config['safe.timeout']
            assert _run(env, 'print(5)') == '5\n'

        if sys.platform == 'linux':
            with ui.feature(P + '/memory limit'):
                limited = SafeIntegratedEnvironment({'safe.memory_mb': 256})
                try:
                    message = _error(
                        limited, "x = 'a' * (1024 * 1024 * 1024)")
                    assert 'MemoryError' in message, message
                    assert _run(limited, 'print(6)') == '6\n'
                finally:
                    limited.close()

        with ui.feature(P + '/workers'):
            workers = list(env.idle_workers)
            env.close()
            assert env.idle_workers == []
            ui.wait_until(lambda: all(w.exited.done() for w in workers),
                          message="Closing didn't stop the idle workers")
    finally:
        env.close()


def test_safe_integrated_code_block(main, ui):
    envs = system.manager.environments
    env_id = ui.run_on_main(lambda: envs.add(ENV_NAME, config={
        'environment_type': 'safe_integrated',
        'safe.methods': ['workflow.params', 'workflow.save_message'],
    }))
    try:
        ui.run_on_main(envs.load)
        env = envs[env_id][1]
        assert isinstance(env, SafeIntegratedEnvironment), env

        with _wf._scratch():
            with ui.feature(P + '/wrap_code()'):
                wf = _wf._make(main, _wf._config(_wf._member(
                    1, {'_TYPE': 'code', 'environment': env_id,
                        'data': 'import math\nreturn math.floor(n * 2.5)'})),
                    params={'n': 3})
                _wf._run(wf)
                assert _wf._messages(wf) == [('1', 'block', '7')], (
                    _wf._messages(wf))

                wf = _wf._make(main, _wf._config(_wf._member(
                    1, {'_TYPE': 'code', 'environment': env_id,
                        'data': 'return get_os_environ("PATH")'})))
                _wf._run_error(wf)
                role, output = _wf._messages(wf)[0][1:]
                assert role == 'error' and 'get_os_environ' in output, (
                    role, output)

            with ui.feature(P + '/workflow'):
                wf = _wf._make(main, _wf._config(_wf._member(
                    1, {'_TYPE': 'code', 'environment': env_id, 'data': (
                        "workflow.params['n'] = 99\n"
                        "workflow.save_message('block', 'zz saved', '1')\n"
                        "return workflow.params['n']")})), params={'n': 4})
                _wf._run(wf)
                assert _wf._messages(wf) == [
                    ('1', 'block', 'zz saved'), ('1', 'block', '99')], (
                    _wf._messages(wf))
                assert wf.params == {'n': 4}, (
                    "The code changed the real workflow's params")
                wf = _wf._make(main, _wf._config(_wf._member(
                    1, {'_TYPE': 'code', 'environment': env_id,
                        'data': 'workflow.params = {}'})))
                _wf._run_error(wf)
                assert 'attribute-less' in _wf._messages(wf)[0][2], (
                    "The code could set an attribute of `workflow`")
                message = _error(env, "workflow.save_message('block', 'x')")
                assert 'not an allowed app method' in message, (
                    "A workflow path worked without a workflow")

            with ui.feature(P + '/stop'):
                _run(env, 'pass')
                worker = env.idle_workers[-1]
                wf = _wf._make(main, _wf._config(_wf._member(
                    1, {'_TYPE': 'code', 'environment': env_id,
                        'data': 'while True:\n    pass'})))
                future = _wf._start(wf, notify=False)
                ui.wait_until(lambda: worker not in env.idle_workers,
                              message="The Code block didn't take a worker")
                ui.run_on_main(
                    lambda: system.manager.runs.stop(wf.context_id))
                future.result(30)
                ui.wait_until(lambda: worker.exited.done(),
                              message="Stopping didn't kill the worker")
                assert _wf._messages(wf) == [], _wf._messages(wf)

        with ui.feature('Plugins/workflows/Managers/environments/load()'):
            idle = list(env.idle_workers)
            ui.run_on_main(envs.load)
            ui.wait_until(lambda: all(w.exited.done() for w in idle),
                          message="Reloading didn't close the idle workers")
    finally:
        sql.execute("DELETE FROM environments WHERE id = ?", (env_id,))
        ui.run_on_main(envs.load)
