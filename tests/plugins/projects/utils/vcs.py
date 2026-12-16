"""Git commands, on temp repos only. Also the git fixtures the other
tests of the projects plugin load with ``_load_mirror``."""
import asyncio
import os
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

from plugins.projects.utils import github, vcs


def _run(coro, timeout=60):
    """Run ``coro`` on the app's event loop and return its result."""
    from gui import main as gui_main
    return asyncio.run_coroutine_threadsafe(coro, gui_main.loop).result(timeout)


def _git(cwd, *args):
    return subprocess.run(
        ['git', *args], cwd=cwd, check=True, capture_output=True, text=True,
    ).stdout


@contextmanager
def _patched(obj, **attrs):
    """Set ``obj``'s attributes for the block, then restore them, deleting
    the ones it only inherited."""
    missing = object()
    saved = {name: vars(obj).get(name, missing) for name in attrs}
    for name, value in attrs.items():
        setattr(obj, name, value)
    try:
        yield
    finally:
        for name, value in saved.items():
            if value is missing:
                delattr(obj, name)
            else:
                setattr(obj, name, value)


async def _none(*args, **kwargs):
    return None


@contextmanager
def _isolated_git(identity=True):
    """Git with a temp global config and no system one, so nothing reads
    or writes the user's, and no GitHub sign-in. Yields the config path."""
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, 'gitconfig')
    Path(path).touch()
    keys = ('GIT_CONFIG_GLOBAL', 'GIT_CONFIG_NOSYSTEM')
    saved = {key: os.environ.get(key) for key in keys}
    os.environ.update(GIT_CONFIG_GLOBAL=path, GIT_CONFIG_NOSYSTEM='1')
    try:
        _git(folder, 'config', '--global', 'init.defaultBranch', 'main')
        if identity:
            _git(folder, 'config', '--global', 'user.name', 'ZZ Tester')
            _git(folder, 'config', '--global', 'user.email', 'zz@example.com')
        with _patched(github, get_token=_none, get_account=_none):
            yield path
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(folder, ignore_errors=True)


def _repo(files=None, commit=True):
    """A temp repo on `main` with ``files`` ({path: text}) committed."""
    root = Path(tempfile.mkdtemp(prefix='zz_repo_')).resolve()
    _git(root, 'init', '-q', '-b', 'main')
    _git(root, 'config', 'user.name', 'ZZ Tester')
    _git(root, 'config', 'user.email', 'zz@example.com')
    _write(root, files if files is not None else {'a.txt': 'a\n'})
    if commit:
        _git(root, 'add', '-A')
        _git(root, 'commit', '-q', '-m', 'First')
    return root


def _bare_remote(root):
    """A local bare repo added to ``root`` as origin."""
    remote = Path(tempfile.mkdtemp(prefix='zz_remote_')).resolve()
    _git(remote, 'init', '-q', '--bare', '-b', 'main')
    _git(root, 'remote', 'add', 'origin', str(remote))
    return remote


def _write(root, files):
    for rel, text in files.items():
        path = Path(root) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def _remove(*paths):
    for path in paths:
        shutil.rmtree(path, ignore_errors=True)


def test_git_commands(main, ui):
    with _isolated_git():
        root = _repo({'a.txt': 'a\n', 'c.txt': 'c\n'})
        outside = tempfile.mkdtemp()
        try:
            _commands(ui, root, outside)
        finally:
            _remove(root, outside)


def test_git_commands_flow(main, ui):
    with _isolated_git():
        root = _repo()
        try:
            with ui.feature('Plugins/projects/Version control/git commands'):
                _write(root, {'a.txt': 'edited\n'})
                assert _run(vcs.status(root)) == {'a.txt': ' M'}
                _run(vcs.stage_all(root))
                _run(vcs.commit(root, 'Edit'))
                assert _run(vcs.status(root)) == {}
                assert [c['subject'] for c in _run(vcs.log(root))] == [
                    'Edit', 'First']
                prompt = _run(vcs.git(
                    root, '-c', 'alias.p=!echo "$GIT_TERMINAL_PROMPT"', 'p'))
                assert prompt.strip() == '0', (
                    f"git may prompt for credentials: {prompt!r}")
        finally:
            _remove(root)


def _commands(ui, root, outside):
    with ui.feature('Plugins/projects/Version control/git commands/status()'):
        _write(root, {'a.txt': 'changed\n', 'b.txt': 'b\n', 'new/f.txt': 'f\n'})
        _git(root, 'mv', 'c.txt', 'd.txt')
        assert _run(vcs.status(root)) == {
            'a.txt': ' M', 'b.txt': '??', 'd.txt': 'R ', 'new/': '??',
        }, _run(vcs.status(root))

    with ui.feature('Plugins/projects/Version control/git commands/state()'):
        entries = {
            'a.txt': ' M', 'new/': '??', 'sub/x.txt': 'A ', 'u.txt': 'UU',
            'g.txt': ' D', 'aa.txt': 'AA',
        }
        cases = {
            ('a.txt', False): 'modified', ('new/f.txt', False): 'untracked',
            ('new', True): 'untracked', ('sub', True): 'changed',
            ('sub/x.txt', False): 'added', ('u.txt', False): 'conflict',
            ('aa.txt', False): 'conflict', ('g.txt', False): 'deleted',
            ('zz.txt', False): None, ('zz', True): None,
        }
        for (rel, is_dir), expected in cases.items():
            got = vcs.state(entries, rel, is_dir)
            assert got == expected, f"state({rel!r}) is {got!r}"

    with ui.feature('Plugins/projects/Version control/git commands/diff()'):
        unstaged = _run(vcs.diff(root, 'a.txt', ' M', False))
        assert '-a' in unstaged and '+changed' in unstaged, unstaged
        assert _run(vcs.diff(root, 'a.txt', ' M', True)) == ''
        _run(vcs.stage(root, [root / 'a.txt']))
        assert '+changed' in _run(vcs.diff(root, 'a.txt', 'M ', True))
        assert '+b' in _run(vcs.diff(root, 'b.txt', '??', False))
        folder = _run(vcs.diff(root, 'new/', '??', False))
        assert folder.startswith('New folder:') and 'new/f.txt' in folder

    with ui.feature('Plugins/projects/Version control/git commands/snapshot()'):
        head, entries = _run(vcs.head(root)), _run(vcs.status(root))
        sha = _run(vcs.snapshot(root))
        assert (_run(vcs.head(root)), _run(vcs.status(root))) == (head, entries)
        files = _git(root, 'ls-tree', '-r', '--name-only', sha).split()
        assert {'a.txt', 'b.txt', 'd.txt', 'new/f.txt'} <= set(files), files
        assert _git(root, 'show', f'{sha}:a.txt') == 'changed\n'

    with ui.feature('Plugins/projects/Version control/git commands/log()'):
        _run(vcs.stage_all(root))
        _run(vcs.commit(root, 'Second'))
        commits = _run(vcs.log(root))
        assert [c['subject'] for c in commits] == ['Second', 'First']
        assert commits[0]['author'] == 'ZZ Tester'
        assert commits[0]['short'] == commits[0]['sha'][:len(commits[0]['short'])]
        assert [c['subject'] for c in _run(vcs.log(root, 'b.txt'))] == ['Second']
        empty = _repo(commit=False)
        try:
            assert _run(vcs.log(empty)) == []
        finally:
            _remove(empty)

    with ui.feature('Plugins/projects/Version control/git commands/repo_root()'):
        assert _run(vcs.repo_root(root / 'new')) == root
        assert _run(vcs.repo_root(outside)) is None

    with ui.feature('Plugins/projects/Version control/git commands/push()'):
        empty = _repo(commit=False)
        remote = _bare_remote(root)
        try:
            try:
                _run(vcs.push(empty))
                raise AssertionError("push() before a commit didn't refuse")
            except RuntimeError as e:
                assert 'Nothing to push yet' in str(e), e
            _run(vcs.push(root))
            assert _git(root, 'rev-parse', '--abbrev-ref', '@{upstream}').strip() \
                == 'origin/main'
            _write(root, {'a.txt': 'pushed\n'})
            _run(vcs.stage_all(root))
            _run(vcs.commit(root, 'Third'))
            _run(vcs.push(root))
            assert _git(remote, 'log', '-1', '--format=%s').strip() == 'Third'
        finally:
            _remove(empty, remote)

    with ui.feature('Plugins/projects/Version control/git commands/identity()'):
        assert _run(vcs.identity(root)) == ('ZZ Tester', 'zz@example.com')
        empty = _repo(commit=False)
        try:
            with _isolated_git(identity=False):
                _git(empty, 'config', '--unset', 'user.name')
                _git(empty, 'config', '--unset', 'user.email')
                assert _run(vcs.identity(empty)) is None
                _run(vcs.set_identity('New Name', 'new@example.com'))
                assert _run(vcs.identity(empty)) == ('New Name', 'new@example.com')
        finally:
            _remove(empty)

    with ui.feature('Plugins/projects/Version control/git commands/github_auth_args()'):
        args = vcs.github_auth_args()
        assert args[:2] == ['-c', 'credential.https://github.com.helper=']
        assert '$AP_GITHUB_TOKEN' in args[3]

        async def token():
            return 'zz-token'
        with _patched(github, get_token=token):
            echoed = _run(vcs.git(
                root, '-c', 'alias.tok=!echo "$AP_GITHUB_TOKEN"', 'tok',
                auth=True))
        assert echoed.strip() == 'zz-token', echoed
        unauthed = _run(vcs.git(
            root, '-c', 'alias.tok=!echo "x$AP_GITHUB_TOKEN"', 'tok'))
        assert unauthed.strip() == 'x', unauthed
