from gui.tests import _load_mirror

_wf = _load_mirror('plugins.workflows.members.workflow')
_gc = _load_mirror('plugins.workflows.members.git.git_checkpoint')
F = 'Plugins/workflows/Members/Git Diff'


def test_git_diff(main, ui):
    from plugins.workflows.utils.git import diff

    def git_diff(path, **config):
        wf = _wf._make(main, _wf._config(_wf._member(1, {
            '_TYPE': 'git_diff', 'directory': path, **config})))
        messages = _wf._run(wf)
        assert [m[:2] for m in messages] == [('1', 'block')], (
            f"The diff saved {messages}")
        return messages[0][2]

    with _wf._scratch(), _gc._repo() as path:
        with ui.feature(F):
            _gc._checkpoint(main, path, checkpoint_name='base')
            _gc._write(path, 'a.txt', 'changed\n')
            out = git_diff(path, **{'from': 'base'})
            assert '-one' in out and '+changed' in out, (
                f"The diff to the working tree is {out!r}")
            _gc._git(path, 'commit', '-qam', 'second')
            out = git_diff(path, **{'from': 'base', 'to': 'HEAD'})
            assert '+changed' in out, f"The diff between commits is {out!r}"

        with ui.feature(F + '/large diffs'):
            base = _gc._git(path, 'rev-parse', 'HEAD~1')
            out = _wf._on_loop(diff(path, base, 'HEAD', max_chars=10))
            assert out.startswith('The diff is too large to show'), out
            assert 'a.txt' in out and '1 file changed' in out, (
                f"The summary is {out!r}")

        with ui.feature(F + '/no repository'):
            wf = _wf._make(main, _wf._config(_wf._member(1, {
                '_TYPE': 'git_diff', 'directory': '', 'from': 'x'})))
            error = _wf._run_error(wf)
            assert 'No repository set' in str(error), (
                f"No repository raised {error!r}")
