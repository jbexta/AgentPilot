from types import SimpleNamespace

from gui.tests import _load_mirror
from plugins.workflows.environments import docker as docker_env

P = 'Plugins/workflows/Environments/docker'
NAME = 'agentpilot_env_zz7'


class _Container:
    def __init__(self, calls, status='running', output=b'zz out\n'):
        self.calls = calls
        self.status = status
        self.output = output
        self.reload_error = None
        self.stop_error = None

    def reload(self):
        self.calls.append('reload')
        if self.reload_error:
            raise self.reload_error

    def start(self):
        self.calls.append('start')
        self.status = 'running'

    def stop(self, timeout):
        self.calls.append(('stop', timeout))
        if self.stop_error:
            raise self.stop_error

    def remove(self, force):
        self.calls.append(('remove', force))

    def exec_run(self, cmd, demux, workdir):
        self.calls.append(('exec', cmd, workdir))
        return 0, self.output


def _client(calls, containers=None, images=()):
    containers = containers if containers is not None else {}

    def get_container(name):
        calls.append(('get', name))
        if name not in containers:
            raise docker_env.NotFound('zz no container')
        return containers[name]

    def run(**kwargs):
        calls.append(('run', kwargs))
        containers[kwargs['name']] = _Container(calls)
        return containers[kwargs['name']]

    def get_image(name):
        calls.append(('image', name))
        if name not in images:
            raise docker_env.ImageNotFound('zz no image')
        return f'local:{name}'

    def pull(name):
        calls.append(('pull', name))
        return f'pulled:{name}'

    def build(path, tag, rm):
        calls.append(('build', path, tag, rm))
        return f'built:{path}', []

    return SimpleNamespace(
        containers=SimpleNamespace(get=get_container, run=run),
        images=SimpleNamespace(get=get_image, pull=pull, build=build))


def _env(calls, config=None, **client_kwargs):
    env = docker_env.Docker({'_env_id': 'zz7', **(config or {})})
    env._client = _client(calls, **client_kwargs)
    return env


def test_docker_environment(main, ui):
    expect_error = _load_mirror(
        'plugins.workflows.providers.__init__').expect_error
    calls = []

    with ui.feature(f'{P}/container options'):
        env = _env(calls, {
            'docker.ports.data': [
                {'host_port': '8080', 'container_port': '80'},
                {'host_port': '', 'container_port': '81'}],
            'docker.volumes.data': [
                {'host_path': '/zz/h', 'container_path': '/c'},
                {'host_path': '/zz/r', 'container_path': '/r', 'mode': 'ro'},
                {'host_path': '/zz/x', 'container_path': ''}],
            'docker.env_vars.data': [
                {'variable': 'ZZ_A', 'value': '1'},
                {'variable': '', 'value': 'ignored'}],
            'docker.working_dir': '/work',
            'docker.network_mode': 'host',
        })
        assert env._build_container_kwargs('img', NAME) == {
            'image': 'img', 'name': NAME, 'detach': True, 'tty': True,
            'stdin_open': True, 'ports': {'80/tcp': 8080},
            'volumes': {'/zz/h': {'bind': '/c', 'mode': 'rw'},
                        '/zz/r': {'bind': '/r', 'mode': 'ro'}},
            'environment': {'ZZ_A': '1'}, 'working_dir': '/work',
            'network_mode': 'host'}
        bare = _env(calls)._build_container_kwargs('img', NAME)
        assert (bare['ports'], bare['volumes'], bare['environment'],
                bare['working_dir'], bare['network_mode']) == (
            None, None, None, '/app', 'bridge'), bare
        assert docker_env.Docker({})._container_name() == (
            'agentpilot_env_default')

    with ui.feature(f'{P}/image'):
        calls.clear()
        assert _env(calls, images={'python:3.12-slim'})._get_or_pull_image() \
            == 'local:python:3.12-slim'
        assert _env(calls, {'docker.image_name': 'zz/img:1'}) \
            ._get_or_pull_image() == 'pulled:zz/img:1'
        assert calls == [('image', 'python:3.12-slim'), ('image', 'zz/img:1'),
                         ('pull', 'zz/img:1')], calls
        built = _env(calls, {'docker.image_source': 'dockerfile',
                             'docker.dockerfile_path': '/zz/ctx'})
        assert built._get_or_pull_image() == 'built:/zz/ctx'
        assert calls[-1] == ('build', '/zz/ctx', NAME, True), calls
        expect_error(_env(calls, {'docker.image_source': 'dockerfile'})
                     ._get_or_pull_image, ValueError, 'Dockerfile path')

    with ui.feature(f'{P}/container lifecycle'):
        calls.clear()
        env = _env(calls, images={'python:3.12-slim'})
        env.start()
        assert [c[0] for c in calls] == ['get', 'image', 'run'], calls
        assert calls[2][1]['image'] == 'local:python:3.12-slim', calls
        assert calls[2][1]['name'] == NAME, calls
        created = env._container

        calls.clear()
        env.start()
        assert calls == ['reload'], "A running container wasn't reused"
        for status in ('exited', 'created'):
            calls.clear()
            created.status = status
            env.start()
            assert calls == ['reload', 'start'], (status, calls)

        calls.clear()
        created.reload_error = docker_env.NotFound('zz gone')
        stopped = _Container(calls, status='exited')
        env._client = _client(calls, containers={NAME: stopped})
        env.start()
        assert env._container is stopped and stopped.status == 'running'
        assert calls == ['reload', ('get', NAME), 'start'], calls

    with ui.feature(f'{P}/run_code()'):
        calls.clear()
        container = _Container(calls)
        env = _env(calls, {'docker.working_dir': '/work'},
                   containers={NAME: container})
        assert env.run_code('Python', 'print(1)') == 'zz out\n'
        assert calls[-1] == ('exec', ['python3', '-c', 'print(1)'], '/work')
        env.run_code('JavaScript', 'zz()')
        assert calls[-1][1] == ['node', '-e', 'zz()'], calls
        env.run_code('Lua', 'zz()')
        assert calls[-1][1] == ['lua', '-c', 'zz()'], calls
        container.output = b''
        assert env.run_code('bash', 'true') == ''

    with ui.feature(f'{P}/is_running()'):
        calls.clear()
        assert _env(calls).is_running() is False
        container = _Container(calls)
        env = _env(calls, containers={NAME: container})
        assert env.is_running() is True
        container.status = 'exited'
        assert env.is_running() is False
        container.reload_error = docker_env.APIError('zz api')
        assert env.is_running() is False
        assert env._container is None, "A broken container was kept"

    with ui.feature(f'{P}/stop and cleanup'):
        calls.clear()
        _env(calls).stop()
        _env(calls).cleanup()
        assert calls == [], "Stopping without a container did something"
        container = _Container(calls)
        env = _env(calls, {'docker.image_name': 'zz/a'})
        env._container = container
        env.stop()
        container.stop_error = RuntimeError('zz stop failed')
        env.stop()
        assert calls == [('stop', 10), ('stop', 10)], calls
        env.update({'docker.image_name': 'zz/a', 'docker.working_dir': '/w'})
        assert env._container is container, "The same image recreated it"
        assert env.config['docker.working_dir'] == '/w'
        calls.clear()
        env.update({'docker.image_name': 'zz/b'})
        assert calls == [('stop', 5), ('remove', True)], calls
        assert env._container is None, "A changed image kept the container"

    with ui.feature(P):
        calls.clear()
        env = _env(calls, images={'python:3.12-slim'})
        assert env.run_code('Python', 'print(1)') == 'zz out\n'
        assert env.run_code('Python', 'print(2)') == 'zz out\n'
        created = [c[1]['name'] for c in calls
                   if isinstance(c, tuple) and c[0] == 'run']
        assert created == [NAME], f"Container not reused: {calls}"
        assert env.is_running(), "The container didn't keep running"
