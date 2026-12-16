"""The service runner, running harmless local Python processes in temp
folders, and its HTTPS proxy on local ports only."""
import socket
import sys
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import QProcess

from gui.tests import _load_mirror
from plugins.projects.core.web_stacks.python import PythonStack
from plugins.projects.utils.services import ServiceRunner, runner
from plugins.projects.utils.tls_proxy import free_port

fx = _load_mirror('plugins.projects.utils.vcs')
tp = _load_mirror('plugins.projects.utils.tls_proxy')
web = _load_mirror('plugins.projects.gui.project_types.website')

SLEEPER = ("import os,time;print(os.environ.get('ZZ_VAR','-'));"
           "print(os.getcwd());time.sleep(60)")


def _sleeper(name='srv', env=None):
    service = {'name': name,
               'command': f'"{sys.executable}" -u -c "{SLEEPER}"'}
    if env:
        service['env'] = env
    return service


def _http_service(port, folder):
    return {'name': 'web',
            'command': f'"{sys.executable}" -u -m http.server {port} '
                       f'--bind 127.0.0.1 --directory "{folder}"'}


def _new_runner(main, ui):
    """A runner owned by the main window, and the lines it prints."""
    def make():
        new = ServiceRunner()
        new.setParent(main)
        return new
    new = ui.run_on_main(make)
    lines = []
    ui.run_on_main(lambda: new.output.connect(lines.append))
    return new, lines


def _retry(fetch, timeout=15):
    """``fetch()``'s result once it's truthy, retrying while it isn't or
    the server isn't up yet."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            result = fetch()
            if result:
                return result
        except OSError:
            if time.monotonic() > deadline:
                raise
        assert time.monotonic() < deadline, f"Timed out waiting for {fetch}"
        time.sleep(0.2)


def _http_get(port):
    with socket.create_connection(('127.0.0.1', port), timeout=5) as sock:
        sock.sendall(b'GET / HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n')
        return tp._read_all(sock).decode(errors='replace')


def _listening(port):
    with socket.socket() as sock:
        return sock.connect_ex(('127.0.0.1', port)) == 0


def test_services(main, ui):
    folder = Path(tempfile.mkdtemp(prefix='zz_services_')).resolve()
    other = Path(tempfile.mkdtemp(prefix='zz_services_')).resolve()
    supervised, lines = _new_runner(main, ui)
    try:
        _shared_runner_step(ui, folder)
        _steps(ui, supervised, lines, folder, other)
    finally:
        ui.run_on_main(supervised.stop)
        ui.run_on_main(supervised.deleteLater)
        ui.run_on_main(runner.stop)
        fx._remove(folder, other)


def _shared_runner_step(ui, folder):
    with ui.feature('Plugins/projects/Services'):
        site = folder / 'site'
        site.mkdir()
        web._serve_here(site)
        port = free_port()
        services = PythonStack.services(str(site), port)
        try:
            fx._run(runner.start(services, str(site), force=True))
            assert ui.run_on_main(runner.running), "The stack didn't start"
            response = _retry(lambda: (text := _http_get(port))
                              and 'ZZ site' in text and text)
            assert ' 200 ' in response.partition('\r\n')[0], response
        finally:
            ui.run_on_main(runner.stop)
        assert not ui.run_on_main(runner.running)
        _retry(lambda: not _listening(port), timeout=5)


def _steps(ui, supervised, lines, folder, other):
    services = [_sleeper(env={'ZZ_VAR': 'zz value'}),
                {'name': 'empty', 'command': ''}]
    command = services[0]['command']

    def start(*args, **kwargs):
        fx._run(supervised.start(*args, **kwargs))

    with ui.feature('Plugins/projects/Services/start'):
        start(services, str(folder))
        ui.wait_until(
            lambda: '[srv] zz value' in lines and f'[srv] {folder}' in lines,
            timeout=10, message=f"The service didn't print its env and "
                                f"folder: {lines}")
        assert lines[0] == f'[srv] $ {command}', lines
        assert not any(line.startswith('[empty]') for line in lines), lines
        assert list(supervised._procs) == ['srv']
        assert ui.run_on_main(supervised.running)

    with ui.feature('Plugins/projects/Services/same services aren\'t restarted'):
        proc = supervised._procs['srv']
        count = len(lines)
        start(services, str(folder))
        assert supervised._procs['srv'] is proc and len(lines) == count, (
            f"Starting the same services restarted them: {lines[count:]}")

        start(services, str(folder), force=True)
        assert supervised._procs['srv'] is not proc, "force didn't restart"
        assert lines[count:count + 2] == ['[srv] stopped',
                                          f'[srv] $ {command}'], lines[count:]
        ui.wait_until(lambda: lines.count(f'[srv] {folder}') == 2, timeout=10,
                      message="The restarted service didn't run")

        count = len(lines)
        start(services, str(other))
        assert lines[count:count + 2] == ['[srv] stopped',
                                          f'[srv] $ {command}'], (
            "Another folder didn't restart them")
        ui.wait_until(lambda: f'[srv] {other}' in lines, timeout=10,
                      message="The restarted service isn't in the new folder")

    with ui.feature('Plugins/projects/Services/stop'):
        proc = supervised._procs['srv']
        ui.run_on_main(supervised.stop)
        assert lines[-1] == '[srv] stopped', lines[-3:]
        assert not ui.run_on_main(supervised.running)
        assert ui.run_on_main(proc.state) == QProcess.NotRunning, (
            "The process is still running")
        count = len(lines)
        ui.run_on_main(supervised.stop)
        assert len(lines) == count, "Stopping nothing printed something"

    with ui.feature('Plugins/projects/Services/errors'):
        missing = folder / 'zz_missing_program'
        start([{'name': 'bad', 'command': str(missing)}], str(folder))
        ui.wait_until(lambda: '[bad] FailedToStart' in lines, timeout=10,
                      message=f"The start error wasn't printed: {lines}")
        ui.run_on_main(supervised.stop)

    with ui.feature('Plugins/projects/Services/https proxy'):
        (folder / 'index.html').write_text('<h1>ZZ proxied</h1>\n')
        with tp._temp_certs() as certs:
            port, target = free_port(), free_port()
            start([_http_service(target, folder)], str(folder),
                  proxy=(port, target))
            assert f'[https] port {port} -> {target}' in lines, lines[-3:]
            response = _retry(
                lambda: (text := tp._https_get(port, certs / 'localhost.pem'))
                and 'ZZ proxied' in text and text)
            assert ' 200 ' in response.partition('\r\n')[0], response

            ui.run_on_main(supervised.stop)
            assert '[https] stopped' in lines and '[web] stopped' in lines
            _retry(lambda: not _listening(port), timeout=5)

            blocker = socket.socket()
            blocker.bind(('127.0.0.1', 0))
            blocker.listen()
            try:
                taken = blocker.getsockname()[1]
                count = len(lines)
                start([_http_service(free_port(), folder)], str(folder),
                      proxy=(taken, free_port()))
                new = lines[count:]
                assert len(new) == 1 and new[0].startswith('[https] '), new
                assert not ui.run_on_main(supervised.running), (
                    "The services started without their proxy")
            finally:
                blocker.close()
