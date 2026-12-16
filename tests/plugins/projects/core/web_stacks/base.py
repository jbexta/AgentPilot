"""The web stacks, on temp project folders. XAMPP and WAMP get fake
installs in temp folders, and nothing is run."""
import json
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from gui.tests import _load_mirror
from plugins.projects.core.web_stacks.base import WebStack
from plugins.projects.gui.project_types.website import get_stacks, resolve_stack

fx = _load_mirror('plugins.projects.utils.vcs')


def _stacks():
    return {stack.display_name: stack for stack in get_stacks()}


def _which(found):
    """A ``shutil`` stand-in finding every program, or none."""
    return SimpleNamespace(
        which=lambda name: f'/usr/bin/{name}' if found else None)


@contextmanager
def _no_bundles(stacks):
    """Hide any real XAMPP or WAMP install."""
    with fx._patched(stacks['XAMPP'], roots=()), \
            fx._patched(stacks['WAMP'], roots=()):
        yield


def _scripts(**scripts):
    return json.dumps({'name': 'zz', 'scripts': scripts})


def test_web_stacks(main, ui):
    folders = []

    def folder(files=None):
        root = Path(tempfile.mkdtemp(prefix='zz_stack_')).resolve()
        fx._write(root, files or {})
        folders.append(root)
        return root

    stacks = _stacks()
    try:
        _stack_steps(ui, stacks, folder)
        _bundle_steps(ui, stacks, folder)
    finally:
        fx._remove(*folders)


def _picked(name, path):
    stack = resolve_stack(name, str(path))
    return stack and stack.display_name


def _stack_steps(ui, stacks, folder):
    with ui.feature('Plugins/projects/Web stacks'):
        with _no_bundles(stacks):
            assert _picked('Auto', folder()) == 'Static'
            assert _picked('Auto', folder({'index.html': ''})) == 'Static'
            assert _picked('Auto', folder({'index.php': ''})) == 'PHP'
            assert _picked('Auto', folder(
                {'app.py': 'from flask import Flask'})) == 'Python'
            assert _picked('Auto', folder({
                'package.json': _scripts(dev='vite'), 'index.php': '',
            })) == 'Node', "The lower priority stack wasn't picked"
            assert _picked('PHP', folder()) == 'PHP', (
                "A chosen stack wasn't used as is")

    with ui.feature('Plugins/projects/Web stacks/priority'):
        priorities = {name: stack.priority for name, stack in stacks.items()}
        expected = {'WAMP': 20, 'XAMPP': 20, 'Node': 30, 'Python': 30,
                    'PHP': 40, 'Static': 99}
        assert expected.items() <= priorities.items(), priorities
        order = [stack.display_name for stack in get_stacks()]
        assert set(order[:2]) == {'WAMP', 'XAMPP'} and order[-1] == 'Static'
        assert order.index('PHP') > max(order.index('Node'),
                                        order.index('Python')), order

    with ui.feature('Plugins/projects/Web stacks/web root'):
        path = folder()
        assert WebStack.web_root(str(path)) == str(path)
        for name in ('dist', 'htdocs', 'www', 'web', 'public', 'public_html'):
            (path / name).mkdir()
            assert WebStack.web_root(str(path)) == str(path / name), name

        both = folder({'index.html': '', 'index.php': ''})
        assert WebStack.index_page(str(both)) == both / 'index.php'
        assert WebStack.site_url(str(both), 8000) == 'http://127.0.0.1:8000/'
        assert WebStack.file_url(str(both)) == ''

        nested = folder({'public/blog/index.html': '', 'public/a.css': ''})
        page = nested / 'public' / 'blog' / 'index.html'
        assert WebStack.index_page(str(nested)) == page
        assert WebStack.site_url(str(nested), 8000) == (
            'http://127.0.0.1:8000/blog/')
        assert WebStack.file_url(str(nested)) == page.as_uri()

        deep = folder({'a/b/index.html': ''})
        assert WebStack.index_page(str(deep)) is None
        assert WebStack.site_url(str(deep), 8000) == 'http://127.0.0.1:8000/'
        assert WebStack.file_url(str(deep)) == ''

    with ui.feature('Plugins/projects/Web stacks/Node'):
        node = stacks['Node']
        module = sys.modules[node.__module__]
        for path in (folder(), folder({'package.json': '{"name": "zz"}'})):
            assert not node.detect(str(path)) and node.services(str(path), 1) == []
        build = str(folder({'package.json': _scripts(build='tsc')}))
        assert node.detect(build) and node.services(build, 1) == []
        assert node.script(str(folder({'package.json': _scripts(
            serve='x', start='y')}))) == 'start'
        full = str(folder({'package.json': _scripts(
            serve='x', start='y', dev='z')}))
        assert node.services(full, 5173) == [{
            'name': 'node', 'command': 'npm run dev',
            'env': {'PORT': '5173', 'BROWSER': 'none'},
        }]
        assert node.url(full, 5173) == 'http://127.0.0.1:5173/'
        with fx._patched(module, shutil=_which(False)):
            assert node.requirement(full) == (
                'npm is not installed. Install Node.js.')
        with fx._patched(module, shutil=_which(True)):
            assert node.requirement(build) == (
                'package.json has no dev, start or serve script.')
            assert node.requirement(full) == ''

    with ui.feature('Plugins/projects/Web stacks/PHP'):
        php = stacks['PHP']
        module = sys.modules[php.__module__]
        assert php.detect(str(folder({'index.php': ''})))
        assert php.detect(str(folder({'site/index.php': ''})))
        assert not php.detect(str(folder({'a/b/index.php': ''})))
        assert not php.detect(str(folder({'index.html': ''})))
        site = folder({'public/index.php': ''})
        with fx._patched(module, shutil=_which(False)):
            assert php.requirement(str(site)) == (
                'PHP is not installed. Install PHP, XAMPP or WAMP.')
            assert php.services(str(site), 8001) == [{
                'name': 'php',
                'command': f'"php" -S 127.0.0.1:8001 -t "{site / "public"}"',
            }]
        with fx._patched(module, shutil=_which(True)):
            assert php.requirement(str(site)) == ''
            assert php.services(str(site), 8001)[0]['command'].startswith(
                '"/usr/bin/php" -S 127.0.0.1:8001 ')
        assert php.url(str(site), 8001) == 'http://127.0.0.1:8001/'

    with ui.feature('Plugins/projects/Web stacks/Python'):
        python = stacks['Python']
        module = sys.modules[python.__module__]
        django = str(folder({'manage.py': '',
                             'app.py': 'from flask import Flask'}))
        fastapi = str(folder({'app.py': 'from fastapi import FastAPI',
                              'main.py': 'from flask import Flask'}))
        flask = folder({'server.py': 'from flask import Flask',
                        '.venv/bin/python': ''})
        plain = str(folder({'main.py': 'print(1)', 'wsgi.py': 'app = 1'}))
        venv = flask / '.venv' / 'bin' / 'python'
        flask = str(flask)
        assert python.entry_point(django) == ('django', 'manage.py')
        assert python.entry_point(fastapi) == ('fastapi', 'app.py')
        assert python.entry_point(flask) == ('flask', 'server.py')
        assert python.entry_point(plain) == ('', '')
        assert not python.detect(plain) and python.services(plain, 1) == []

        assert python.services(django, 9001) == [{
            'name': 'python',
            'command': 'python3 manage.py runserver 127.0.0.1:9001'}]
        assert python.services(fastapi, 9001)[0]['command'] == (
            'python3 -m uvicorn app:app --host 127.0.0.1 --port 9001 --reload')
        assert python.services(flask, 9001)[0]['command'] == (
            f'"{venv}" -m flask --app server run --host 127.0.0.1 '
            '--port 9001 --debug'), "The project's virtualenv isn't used"

        with fx._patched(module, shutil=_which(False)):
            assert python.requirement(flask) == ''
            assert python.requirement(django) == 'python3 is not installed.'
        with fx._patched(module, shutil=_which(True)):
            assert python.requirement(django) == ''

    with ui.feature('Plugins/projects/Web stacks/Static'):
        static = stacks['Static']
        empty = str(folder())
        assert static.detect(empty) and static.services(empty, 1) == []
        assert static.requirement(empty) == '' and static.url(empty, 1) == ''
        site = folder({'index.html': ''})
        assert static.url(str(site), 1) == (site / 'index.html').as_uri()
        assert static.url(str(folder({'index.php': ''})), 1) == ''


def _bundle_steps(ui, stacks, folder):
    site = folder({'htdocs/index.php': ''})
    docroot = site / 'htdocs'

    with ui.feature('Plugins/projects/Web stacks/XAMPP'):
        xampp = stacks['XAMPP']
        lampp = folder({'bin/php': '', 'bin/mysqld': '', 'etc/my.cnf': ''})
        missing = str(lampp / 'missing')
        with fx._patched(xampp, roots=(missing, str(lampp))), \
                fx._patched(stacks['WAMP'], roots=()):
            assert xampp.root() == str(lampp)
            assert xampp.detect(str(site))
            assert not xampp.detect(str(folder({'index.html': ''})))
            assert _picked('Auto', site) == 'XAMPP', "XAMPP didn't beat PHP"
            assert xampp.services(str(site), 8080) == [
                {'name': 'php', 'command': f'"{lampp}/bin/php" -S '
                                           f'127.0.0.1:8080 -t "{docroot}"'},
                {'name': 'mysql', 'command': f'"{lampp}/bin/mysqld" '
                 f'--defaults-file="{lampp}/etc/my.cnf"'},
            ]
            assert xampp.url(str(site), 8080) == 'http://127.0.0.1:8080/'
            (lampp / 'etc' / 'my.cnf').unlink()
            assert xampp.services(str(site), 8080)[1]['command'] == (
                f'"{lampp}/bin/mysqld"')
            (lampp / 'bin' / 'mysqld').unlink()
            assert [s['name'] for s in xampp.services(str(site), 8080)] == [
                'php']
        with fx._patched(xampp, roots=(missing,)):
            assert not xampp.detect(str(site))
            assert xampp.services(str(site), 8080) == []

    with ui.feature('Plugins/projects/Web stacks/WAMP'):
        wamp = stacks['WAMP']
        maria = 'bin/mariadb/mariadb11.4'
        root = folder({'bin/php/php8.1.0/php.exe': '',
                       'bin/php/php8.2.0/php.exe': '',
                       f'{maria}/bin/mysqld.exe': '',
                       f'{maria}/my.ini': ''})
        with fx._patched(wamp, roots=(str(root),)), \
                fx._patched(stacks['XAMPP'], roots=()):
            assert wamp.detect(str(site))
            assert not wamp.detect(str(folder({'index.html': ''})))
            assert _picked('Auto', site) == 'WAMP'
            assert wamp.services(str(site), 80) == [
                {'name': 'php', 'command': f'"{root}/bin/php/php8.2.0/php.exe"'
                                           f' -S 127.0.0.1:80 -t "{docroot}"'},
                {'name': 'mysql', 'command': f'"{root}/{maria}/bin/mysqld.exe"'
                 f' --defaults-file="{root}/{maria}/my.ini"'},
            ], "The newest PHP or the MariaDB server wasn't used"
            fx._write(root, {'bin/mysql/mysql8.0/bin/mysqld.exe': ''})
            assert wamp.services(str(site), 80)[1]['command'].startswith(
                f'"{root}/bin/mysql/mysql8.0/bin/mysqld.exe"'), (
                "MySQL wasn't preferred to MariaDB")
        with fx._patched(wamp, roots=()):
            assert not wamp.detect(str(site))
