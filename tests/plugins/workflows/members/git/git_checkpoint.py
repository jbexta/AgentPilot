import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import contextmanager

from gui.tests import _load_mirror

_wf = _load_mirror('plugins.workflows.members.workflow')


@contextmanager
def _repo():
    """A temp git repo with one commit of ``a.txt``."""
    if shutil.which('git') is None:
        raise unittest.SkipTest('git is not installed')
    path = tempfile.mkdtemp()
    try:
        for args in (('init', '-q'), ('config', 'user.name', 'AP Test'),
                     ('config', 'user.email', 'ap@test.invalid'),
                     ('config', 'commit.gpgsign', 'false')):
            _git(path, *args)
        _write(path, 'a.txt', 'one\n')
        _git(path, 'add', 'a.txt')
        _git(path, 'commit', '-q', '-m', 'init')
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _git(path, *args):
    return subprocess.run(['git', *args], cwd=path, check=True,
                          capture_output=True, text=True).stdout.strip()


def _write(path, name, content):
    with open(os.path.join(path, name), 'w') as f:
        f.write(content)


def _checkpoint(main, path, **config):
    wf = _wf._make(main, _wf._config(_wf._member(1, {
        '_TYPE': 'git_checkpoint', 'directory': path, **config})))
    messages = _wf._run(wf)
    assert [m[:2] for m in messages] == [('1', 'block')], (
        f"The checkpoint saved {messages}")
    return messages[0][2]
