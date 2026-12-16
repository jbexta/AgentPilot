import asyncio
import os
import shutil
import tempfile

from plugins.workflows.utils import git as git_utils

P = 'Plugins/workflows/Utils/git'


def _await(ui, coro, timeout=30):
    loop = ui.run_on_main(asyncio.get_event_loop)
    return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout)


def _write(repo, name, text):
    with open(os.path.join(repo, name), 'w') as f:
        f.write(text)


def test_git_utils(main, ui):
    repo = tempfile.mkdtemp()

    def git(*args):
        return _await(ui, git_utils.git(repo, *args))

    try:
        with ui.feature(f'{P}/checkpoint_ref()'):
            ref = git_utils.checkpoint_ref
            assert ref(' my cp/1! ') == 'refs/agentpilot/checkpoints/my_cp_1_'
            assert ref('v1.0-a') == 'refs/agentpilot/checkpoints/v1.0-a'
            assert ref('   ') == 'refs/agentpilot/checkpoints/default'

        with ui.feature(f'{P}/git()'):
            try:
                _await(ui, git_utils.git('', 'status'))
            except ValueError as e:
                assert 'No repository set' in str(e), str(e)
            else:
                raise AssertionError("A missing repository didn't raise")
            git('init', '-q')
            for key, value in (('user.email', 'zz@zz.invalid'),
                               ('user.name', 'zz'),
                               ('commit.gpgsign', 'false')):
                git('config', key, value)
            _write(repo, 'a.txt', 'one\n')
            _write(repo, 'd.log', 'kept\n')
            git('add', '-A')
            git('commit', '-q', '-m', 'first')
            head1 = git('rev-parse', 'HEAD')
            assert len(head1) == 40 and '\n' not in head1, repr(head1)
            try:
                git('rev-parse', '--verify', 'zz-no-such-ref')
            except RuntimeError as e:
                assert 'fatal' in str(e), str(e)
            else:
                raise AssertionError("A failing git command didn't raise")

        with ui.feature(f'{P}/save_checkpoint()'):
            cp_ref = git_utils.checkpoint_ref('zz cp')
            _await(ui, git_utils.save_checkpoint(repo, cp_ref, head1))
            assert git('rev-parse', cp_ref) == head1
            assert len(git('reflog', 'show', cp_ref).splitlines()) == 1
            git('commit', '-q', '--allow-empty', '-m', 'second')
            head2 = git('rev-parse', 'HEAD')
            _await(ui, git_utils.save_checkpoint(repo, cp_ref, head2))
            assert len(git('reflog', 'show', cp_ref).splitlines()) == 2, (
                "The reflog didn't keep the older checkpoint")
            _await(ui, git_utils.save_checkpoint(repo, cp_ref, head1,
                                                 expire='now'))
            assert git('rev-parse', cp_ref) == head1
            assert git('reflog', 'show', cp_ref) == '', (
                "The reflog didn't expire")

        with ui.feature(f'{P}/resolve_commit()'):
            resolve = git_utils.resolve_commit
            assert _await(ui, resolve(repo, 'zz cp')) == head1
            assert _await(ui, resolve(repo, 'HEAD')) == head2
            assert _await(ui, resolve(repo, head1[:10])) == head1
            assert _await(ui, resolve(repo, 'zz-missing')) is None

        with ui.feature(f'{P}/snapshot()'):
            _write(repo, 'a.txt', 'two\n')
            _write(repo, 'b.txt', 'new\n')
            _write(repo, 'd.log', 'changed\n')
            _write(repo, 'e.log', 'untracked log\n')
            snap = _await(ui, git_utils.snapshot(repo, exclude='*.log'))
            files = git('ls-tree', '-r', '--name-only', snap).splitlines()
            assert files == ['a.txt', 'b.txt', 'd.log'], files
            assert git('show', f'{snap}:a.txt') == 'two'
            assert git('show', f'{snap}:d.log') == 'kept', (
                "An excluded tracked file didn't keep its committed version")
            assert git('rev-parse', f'{snap}^') == head2
            assert git('log', '-1', '--format=%s', snap).startswith(
                'Checkpoint ')
            assert git('rev-parse', 'HEAD') == head2, "The branch moved"
            assert git('diff', '--cached', '--name-only') == '', (
                "The real index changed")
            assert 'b.txt' in git('status', '--porcelain'), (
                "An untracked file was staged")
            tracked = _await(ui, git_utils.snapshot(
                repo, include_untracked=False))
            files = git('ls-tree', '-r', '--name-only', tracked).splitlines()
            assert files == ['a.txt', 'd.log'], files
            assert git('show', f'{tracked}:d.log') == 'changed'

        with ui.feature(f'{P}/diff()'):
            content = _await(ui, git_utils.diff(repo, head1, snap))
            assert content.startswith('diff --git'), content
            assert '+two' in content and '+new' in content, content
            summary = _await(ui, git_utils.diff(repo, head1, snap,
                                                max_chars=20))
            assert summary.startswith('The diff is too large to show ('), (
                summary)
            assert f'git diff {head1} {snap} -- <path>' in summary, summary
            assert 'a.txt' in summary and 'files changed' in summary, summary
            assert _await(ui, git_utils.diff(repo, head1, head1)) == ''
    finally:
        shutil.rmtree(repo, ignore_errors=True)
