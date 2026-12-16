"""Chat worktrees, on temp repos and temp chats."""
import asyncio
import os
import tempfile
from pathlib import Path

from PySide6.QtWidgets import QMessageBox

from gui.tests import _load_mirror
from plugins.projects.utils import worktrees
from utils import sql

fx = _load_mirror('plugins.projects.utils.vcs')


def _chat(cwd=''):
    return sql.execute(
        "INSERT INTO contexts (name, kind, cwd) VALUES ('zz_wt', 'CHAT', ?)",
        (str(cwd),))


def _delete_chats(*ids):
    for context_id in ids:
        sql.execute("DELETE FROM contexts WHERE id = ?", (context_id,))


def _branches(root):
    return fx._git(root, 'branch', '--format=%(refname:short)').split()


def test_worktrees(main, ui):
    chats = []
    roots = []

    def repo(files=None):
        root = fx._repo(files or {'a.txt': 'a\n', 'c.txt': 'c\n', 'sub/s.txt': 's\n'})
        roots.append(root)
        return root

    def chat(cwd=''):
        chats.append(_chat(cwd))
        return chats[-1]

    def create(context_id, cwd, name, base=worktrees.BASES[1]):
        fx._run(worktrees.create(context_id, cwd, name, base))
        return worktrees.get(context_id)

    with fx._isolated_git():
        try:
            _steps(ui, repo, chat, create)
        finally:
            fx._remove(*roots)
            _delete_chats(*chats)


def _steps(ui, repo, chat, create):
    with ui.feature('Plugins/projects/Worktrees/create()'):
        outside = tempfile.mkdtemp()
        empty = fx._repo(commit=False)
        try:
            for cwd, error in ((outside, 'not in a git repository'),
                               (empty, 'needs a commit')):
                try:
                    fx._run(worktrees.create(chat(), cwd, 'x'))
                    raise AssertionError(f"create() in {cwd} didn't refuse")
                except RuntimeError as e:
                    assert error in str(e), e
        finally:
            fx._remove(outside, empty)

        root = repo()
        context_id = chat(root / 'sub')
        worktree = create(context_id, root / 'sub', 'one')
        path = root / '.agentpilot' / 'one'
        assert (worktree['path'], worktree['branch'], worktree['repo']) == (
            str(path), 'worktree-one', str(root))
        assert (path / 'a.txt').read_text() == 'a\n'
        assert sql.get_scalar("SELECT cwd FROM contexts WHERE id = ?",
                              (context_id,)) == str(path / 'sub')
        exclude = Path(fx._git(
            root, 'rev-parse', '--path-format=absolute',
            '--git-path', 'info/exclude').strip()).read_text()
        assert '/.agentpilot/' in exclude.splitlines()

        # Reopens the branch, with its commits, when only the folder went
        fx._write(path, {'wt.txt': 'wt\n'})
        fx._git(path, 'add', '-A')
        fx._git(path, 'commit', '-q', '-m', 'In worktree')
        fx._git(root, 'worktree', 'remove', '--force', str(path))
        reopened = create(context_id, root / 'sub', 'one')
        assert reopened['base'] == worktree['base']
        assert (path / 'wt.txt').is_file(), "The branch wasn't reopened"

    with ui.feature('Plugins/projects/Worktrees/bases'):
        root = repo()
        fx._write(root, {'a.txt': 'uncommitted\n'})
        working = create(chat(), root, 'work', 'Working tree')
        assert Path(working['path'], 'a.txt').read_text() == 'uncommitted\n'
        last = create(chat(), root, 'last', 'Last commit')
        assert Path(last['path'], 'a.txt').read_text() == 'a\n'
        no_remote = create(chat(), root, 'nodefault', 'Default branch')
        assert no_remote['base'] == fx._git(root, 'rev-parse', 'HEAD').strip()

        remote = fx._bare_remote(root)
        try:
            fx._git(root, 'push', '-q', 'origin', 'main')
            fx._git(root, 'remote', 'set-head', 'origin', 'main')
            pushed = fx._git(root, 'rev-parse', 'HEAD').strip()
            fx._git(root, 'commit', '-q', '-am', 'Local only')
            default = create(chat(), root, 'default', 'Default branch')
            assert default['base'] == pushed, "Didn't start from origin/HEAD"
        finally:
            fx._remove(remote)

    with ui.feature('Plugins/projects/Worktrees/included files'):
        root = repo({'a.txt': 'a\n', '.gitignore': 'secret.env\nbuild/\n'})
        fx._write(root, {
            '.worktreeinclude': 'secret.env\n', 'secret.env': 'KEY=1\n',
            'build/out.bin': 'x',
        })
        fx._git(root, 'add', '.worktreeinclude')
        fx._git(root, 'commit', '-q', '-m', 'Include')
        included = create(chat(), root, 'inc')
        link = Path(included['path'], 'secret.env')
        assert included['links'] == [['secret.env', 'symlink']], included['links']
        assert link.is_symlink() and link.read_text() == 'KEY=1\n'
        assert not Path(included['path'], 'build').exists()
        assert fx._git(included['path'], 'status', '--porcelain') == ''

    with ui.feature('Plugins/projects/Worktrees/has_work()'):
        root = repo()
        worktree = create(chat(), root, 'work')
        assert not fx._run(worktrees.has_work(worktree))
        fx._write(worktree['path'], {'new.txt': 'n\n'})
        assert fx._run(worktrees.has_work(worktree))
        assert not fx._run(worktrees.has_work(
            {**worktree, 'path': worktree['path'] + '_missing'}))

    with ui.feature('Plugins/projects/Worktrees/remove_from_chat()'):
        root = repo({'a.txt': 'a\n', '.gitignore': 'secret.env\n',
                     '.worktreeinclude': 'secret.env\n'})
        fx._write(root, {'secret.env': 'KEY=1\n', 'sub/s.txt': 's\n'})
        context_id = chat(root / 'sub')
        worktree = create(context_id, root / 'sub', 'gone')
        fx._run(worktrees.remove_from_chat(context_id))
        assert not os.path.exists(worktree['path'])
        assert 'worktree-gone' not in _branches(root)
        assert (root / 'secret.env').read_text() == 'KEY=1\n'
        assert worktrees.get(context_id) is None
        assert sql.get_scalar("SELECT cwd FROM contexts WHERE id = ?",
                              (context_id,)) == str(root / 'sub')

    with ui.feature('Plugins/projects/Worktrees/discard()'):
        root = repo()
        clean = create(chat(), root, 'clean')
        fx._run(worktrees.discard(clean))
        assert not os.path.exists(clean['path']), "A clean worktree was kept"

        busy = create(chat(), root, 'busy')
        fx._write(busy['path'], {'work.txt': 'w\n'})
        for button, kept in ((QMessageBox.No, True), (QMessageBox.Yes, False)):
            from gui import main as gui_main
            future = asyncio.run_coroutine_threadsafe(
                worktrees.discard(busy), gui_main.loop)
            box = ui.wait_for_modal(QMessageBox, timeout=10)
            assert busy['path'] in ui.run_on_main(box.text)
            ui.confirm(button)
            future.result(30)
            assert os.path.exists(busy['path']) == kept, (
                f"{'No' if kept else 'Yes'} didn't {'keep' if kept else 'remove'} it")

    with ui.feature('Plugins/projects/Worktrees/apply()'):
        root = repo()
        worktree = create(chat(), root, 'apply')
        fx._write(worktree['path'], {'a.txt': 'from worktree\n', 'c.txt': 'wt c\n',
                                     'added.txt': 'new\n'})
        os.remove(Path(worktree['path'], 'sub', 's.txt'))
        fx._write(root, {'c.txt': 'main c\n', 'main.txt': 'main\n'})
        conflicts = fx._run(worktrees.apply(worktree))
        assert conflicts == ['c.txt'], conflicts
        assert (root / 'a.txt').read_text() == 'from worktree\n'
        assert (root / 'added.txt').read_text() == 'new\n'
        assert (root / 'main.txt').read_text() == 'main\n'
        assert not (root / 'sub' / 's.txt').exists()
        assert '<<<<<<<' in (root / 'c.txt').read_text()
        staged = [line for line in fx._git(root, 'status', '--porcelain').splitlines()
                  if line[0] not in ' ?']
        assert not staged, f"apply() staged {staged}"

    with ui.feature('Plugins/projects/Worktrees/merge()'):
        root = repo()
        worktree = create(chat(), root, 'merge')
        fx._write(worktree['path'], {'a.txt': 'merged\n'})
        fx._run(worktrees.merge(worktree))
        parents = fx._git(root, 'log', '-1', '--format=%P').split()
        assert len(parents) == 2, "merge() didn't make a merge commit"
        assert (root / 'a.txt').read_text() == 'merged\n'

        squashed = create(chat(), root, 'squash')
        fx._write(squashed['path'], {'c.txt': 'squashed\n'})
        fx._run(worktrees.merge(squashed, squash=True))
        assert 'M  c.txt' in fx._git(root, 'status', '--porcelain')

        fx._git(root, 'commit', '-q', '-m', 'Squash')
        fx._write(root, {'a.txt': 'dirty\n'})
        from_snapshot = create(chat(), root, 'snap', 'Working tree')
        try:
            fx._run(worktrees.merge(from_snapshot))
            raise AssertionError("merge() of a snapshot worktree didn't refuse")
        except RuntimeError as e:
            assert 'Apply Changes' in str(e), e

    with ui.feature('Plugins/projects/Worktrees/discard_chats()'):
        root = repo()
        gone, alive = chat(), chat()
        clean = create(gone, root, 'gone-clean')
        kept = create(alive, root, 'alive')

        async def discard_gone():
            worktrees.discard_chats([gone, chat()])
        fx._run(discard_gone())
        ui.wait_until(lambda: not os.path.exists(clean['path']), timeout=30,
                      message="A deleted chat's worktree was kept")
        assert os.path.exists(kept['path']), "Another chat's worktree was removed"

    with ui.feature('Plugins/projects/Worktrees/refusal()'):
        worktree = {'repo': '/zz/repo', 'path': '/zz/repo/.agentpilot/w'}
        refused = {
            ('Edit', 'file_path', '/zz/repo/a.py', None),
            ('NotebookEdit', 'notebook_path', '/zz/repo/n.ipynb', None),
            ('Edit', 'file_path', '../../a.py', None),
        }
        allowed = {
            ('Edit', 'file_path', '/zz/repo/.agentpilot/w/a.py', None),
            ('Edit', 'file_path', 'a.py', None),
            ('Edit', 'file_path', '/elsewhere/a.py', None),
            ('Read', 'pattern', '*.py', None),
        }
        for tool, key, value, cwd in refused | allowed:
            reason = worktrees.refusal(worktree, tool, {key: value}, cwd)
            assert bool(reason) == ((tool, key, value, cwd) in refused), (
                f"{tool} {value}: {reason!r}")
        commands = {
            'cd /zz/repo && ls': True,
            'git -C "/zz/repo" status': True,
            'GIT_DIR=/zz/repo/.git git log': True,
            'git --work-tree=/zz/repo status': True,
            'ls -la': False,
            'cd sub && make': False,
        }
        for command, is_refused in commands.items():
            reason = worktrees.refusal(worktree, 'Bash', {'command': command})
            assert bool(reason) == is_refused, f"{command!r}: {reason!r}"
        assert worktrees.refusal(worktree, 'Bash', {'command': 'ls'}, '/zz/repo')
        assert not worktrees.refusal(
            worktree, 'Bash', {'command': 'ls'}, '/zz/repo/.agentpilot/w/sub')
