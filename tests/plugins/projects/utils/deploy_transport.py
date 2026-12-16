"""Deploy transports, against temp folders. SSH runs through a fake `ssh`
on the PATH that runs the remote command locally. Also the fake ssh and
keyring the other deploy tests load with ``_load_mirror``."""
import ftplib
import os
import posixpath
import tarfile
import tempfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from keyring.errors import KeyringError, PasswordDeleteError

from gui.tests import _load_mirror
from plugins.projects.utils import deploy_transport
from plugins.projects.utils.deploy_transport import (
    FtpTransport, SshTransport, ftp_path, parse_list_line, shell_path,
    transport,
)

fx = _load_mirror('plugins.projects.utils.vcs')

FAKE_SSH = '#!/bin/sh\nfor last; do :; done\nexec sh -c "$last"\n'


@contextmanager
def _fake_ssh():
    """An `ssh` first on the PATH that runs its last argument locally."""
    folder = tempfile.mkdtemp(prefix='zz_bin_')
    script = Path(folder, 'ssh')
    script.write_text(FAKE_SSH)
    script.chmod(0o755)
    path = os.environ.get('PATH', '')
    os.environ['PATH'] = f'{folder}{os.pathsep}{path}'
    try:
        yield
    finally:
        os.environ['PATH'] = path
        fx._remove(folder)


def _fake_keyring(store=None, fail=False):
    """A stand-in for the `keyring` module, keeping passwords in ``store``."""
    store = {} if store is None else store

    def get_password(service, user):
        if fail:
            raise KeyringError('locked')
        return store.get((service, user))

    def set_password(service, user, value):
        store[(service, user)] = value

    def delete_password(service, user):
        if (service, user) not in store:
            raise PasswordDeleteError('missing')
        del store[(service, user)]

    return SimpleNamespace(
        get_password=get_password, set_password=set_password,
        delete_password=delete_password, store=store)


def _tar(path, files):
    """Write a tar at ``path`` of ``files`` ({name: text})."""
    with tempfile.TemporaryDirectory() as folder, tarfile.open(path, 'w') as tar:
        for name, text in files.items():
            full = Path(folder, name)
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_text(text)
            tar.add(full, name)


def test_ssh_transport(main, ui):
    with ui.feature('Plugins/projects/Deploy/SSH transport'):
        assert isinstance(transport('ssh', 'host'), SshTransport)
        try:
            transport('scp', 'host')
            raise AssertionError("An unknown protocol didn't raise")
        except ValueError as e:
            assert 'scp' in str(e)
        keyed = transport('ssh', 'host', 2222, 'me', '~/.ssh/zz_key')
        assert keyed.destination == 'me@host'
        assert ['-p', '2222'] == keyed.options[keyed.options.index('-p'):][:2]
        assert os.path.expanduser('~/.ssh/zz_key') in keyed.options
        assert 'BatchMode=yes' in keyed.options
        with_password = transport('ssh', 'host', password='pw')
        assert with_password.destination == 'host'
        assert 'BatchMode=yes' not in with_password.options
        assert shell_path('~') == '"$HOME"'
        assert shell_path('~/my site') == '"$HOME"\'/my site\''
        assert shell_path('/srv/my site') == "'/srv/my site'"
        askpass = deploy_transport.askpass_script()
        assert os.access(askpass, os.X_OK) and 'AP_SSH_PASSWORD' in Path(askpass).read_text()

        server = tempfile.mkdtemp(prefix='zz_server_')
        work = tempfile.mkdtemp()
        try:
            with _fake_ssh():
                _ssh_operations(ui, server, work)
        finally:
            fx._remove(server, work)


def _ssh_operations(ui, server, work):
    ssh = transport('ssh', 'localhost')
    site = posixpath.join(server, 'my site')
    assert fx._run(ssh.list(site)) == {}, "A missing folder isn't empty"

    archive = os.path.join(work, 'up.tar')
    _tar(archive, {'index.html': '<h1>', 'css/a b.css': 'body{}'})
    fx._run(ssh.upload(site, archive))
    assert fx._run(ssh.list(site)) == {'index.html': 4, 'css/a b.css': 6}

    marker = posixpath.join(site, 'meta', '.deploy-rev')
    assert fx._run(ssh.read(marker)) is None
    fx._run(ssh.write(marker, b'{"commit": "x"}'))
    assert fx._run(ssh.read(marker)) == b'{"commit": "x"}'

    down = os.path.join(work, 'down.tar')
    fx._run(ssh.download(site, ['css/a b.css'], down))
    with tarfile.open(down) as tar:
        assert tar.getnames() == ['css/a b.css']

    fx._run(ssh.delete(site, ['index.html']))
    fx._run(ssh.delete(site, []))
    assert set(fx._run(ssh.list(site))) == {'css/a b.css', 'meta/.deploy-rev'}

    lines = []
    assert fx._run(ssh.run('echo one; echo two', lines.append)) == 'one\ntwo'
    assert lines == ['one', 'two']
    try:
        fx._run(ssh.run('echo broke; exit 4'))
        raise AssertionError("A failing command didn't raise")
    except RuntimeError as e:
        assert 'broke' in str(e), e

    with_password = transport('ssh', 'localhost', password='zz-secret')
    echoed = fx._run(with_password.run(
        'echo "$AP_SSH_PASSWORD $SSH_ASKPASS_REQUIRE"'))
    assert echoed == 'zz-secret force', echoed


class _FakeFtp:
    """An FTP server's folders in memory: ``files`` maps absolute paths to
    bytes, and folders are implied by them."""

    def __init__(self, files, mlsd_error=None, home='/home/u'):
        self.files = files
        self.mlsd_error = mlsd_error
        self.dir = home

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def _abs(self, path):
        return posixpath.normpath(posixpath.join(self.dir, path))

    def _children(self, folder):
        found = {}
        for path, data in self.files.items():
            if path.startswith(folder.rstrip('/') + '/'):
                name, _, rest = path[len(folder.rstrip('/')) + 1:].partition('/')
                found[name] = None if rest else len(data)
        return found

    def cwd(self, path):
        path = self._abs(path)
        if not self._children(path):
            raise ftplib.error_perm('550 No such folder')
        self.dir = path

    def pwd(self):
        return self.dir

    def mlsd(self, path, facts):
        if self.mlsd_error:
            raise ftplib.error_perm(self.mlsd_error)
        for name, size in self._children(self._abs(path)).items():
            yield name, ({'type': 'dir'} if size is None
                         else {'type': 'file', 'size': str(size)})

    def retrlines(self, command, callback):
        callback('total 8')
        for name in ('.', '..'):
            callback(f'drwxr-xr-x 2 u g 4096 Jan 1 00:00 {name}')
        for name, size in self._children(self.dir).items():
            kind, size = ('d', 4096) if size is None else ('-', size)
            callback(f'{kind}rw-r--r-- 1 u g {size} Jan 1 00:00 {name}')

    def retrbinary(self, command, callback):
        path = self._abs(command.removeprefix('RETR '))
        if path not in self.files:
            raise ftplib.error_perm('550 No such file')
        callback(self.files[path])


def test_ftp_transport(main, ui):
    with ui.feature('Plugins/projects/Deploy/FTP transport'):
        ftps, ftp = transport('ftps', 'host'), transport('ftp', 'host', 2121, 'me', password='pw')
        assert isinstance(ftps, FtpTransport) and ftps.tls
        assert (ftps.port, ftps.user, ftps.password) == (21, 'anonymous', '')
        assert (ftp.tls, ftp.port, ftp.user, ftp.password) == (False, 2121, 'me', 'pw')
        assert (ftp_path('~'), ftp_path('~/site'), ftp_path('/srv/site')) == (
            '.', 'site', '/srv/site')
        assert parse_list_line('-rw-r--r-- 1 u g 12 Jan 1 00:00 my file.txt') == (
            'my file.txt', False, 12)
        assert parse_list_line('drwxr-xr-x 2 u g 4096 Jan 1 00:00 sub') == ('sub', True, 4096)
        for line in ('total 8', 'drwxr-xr-x 2 u g 4096 Jan 1 00:00 ..',
                     'lrwxrwxrwx 1 u g 4 Jan 1 00:00 link -> x'):
            assert parse_list_line(line) is None, line
        try:
            fx._run(ftp.run('ls'))
            raise AssertionError("An FTP target ran a command")
        except RuntimeError as e:
            assert 'cannot run commands' in str(e)

        files = {
            '/home/u/site/index.html': b'<h1>',
            '/home/u/site/css/a.css': b'body{}',
            '/home/u/site/.deploy-rev': b'{}',
        }
        for mlsd_error, uses_mlsd in ((None, True), ('500 Unknown command', False)):
            client = transport('ftp', 'host')
            client._connect = lambda: _FakeFtp(files, mlsd_error)
            assert fx._run(client.list('~/site')) == {
                'index.html': 4, 'css/a.css': 6, '.deploy-rev': 2,
            }, f"Listing with mlsd_error={mlsd_error!r}"
            assert client.use_mlsd == uses_mlsd
            assert fx._run(client.list('~/missing')) == {}
            assert fx._run(client.read('~/site/index.html')) == b'<h1>'
            assert fx._run(client.read('~/site/none.html')) is None

        client = transport('ftp', 'host')
        client._connect = lambda: _FakeFtp(files, '530 Not logged in')
        try:
            fx._run(client.list('~/site'))
            raise AssertionError("A login error while listing was hidden")
        except ftplib.error_perm as e:
            assert str(e).startswith('530')
