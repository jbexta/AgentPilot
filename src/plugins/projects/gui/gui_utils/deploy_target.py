import ftplib
import re

import qasync
from PySide6.QtWidgets import QLabel

from gui.gui_utils.form_dialog import FormDialog
from plugins.projects.utils import deploy
from plugins.projects.utils.deploy_transport import transport

PROTOCOLS = (('SSH', 'ssh'), ('FTPS', 'ftps'), ('FTP (unencrypted)', 'ftp'))
SSH_ONLY = ('identity', 'file_mode', 'dir_mode', 'post')


class DeployTargetDialog(FormDialog):
    """Adds a deploy target to the repo at `root`, or edits `target`."""

    def __init__(self, parent, root, target=None):
        self.old_name = target.name if target else None
        target = target or deploy.Target(
            'production', maps=[('.', '~/public_html')])
        super().__init__(
            parent,
            title='Deploy Target',
            heading=('Edit deploy target' if self.old_name
                     else 'Add a deploy target'),
            width=520,
            inline_labels=True,
            extra_buttons=[('Test Connection', self.test)],
            schema=[
                {
                    'text': 'Name',
                    'key': 'name',
                    'default': target.name,
                    'required': True,
                },
                {
                    'text': 'Protocol',
                    'key': 'protocol',
                    'type': PROTOCOLS,
                    'default': target.protocol,
                },
                {
                    'text': 'Host',
                    'key': 'host',
                    'default': target.host,
                    'required': True,
                },
                {
                    'text': 'Port',
                    'key': 'port',
                    'default': str(target.port or ''),
                    'placeholder': 'Default',
                },
                {'text': 'User', 'key': 'user', 'default': target.user},
                {
                    'text': 'Key file',
                    'key': 'identity',
                    'default': target.identity,
                    'placeholder': 'Optional, else ssh-agent and ~/.ssh/config',
                },
                {
                    'text': 'Password',
                    'key': 'password',
                    'password': True,
                    'placeholder': 'Saved in the system keyring',
                },
                {
                    'text': 'Folders',
                    'key': 'maps',
                    'num_lines': 3,
                    'default': '\n'.join(
                        f'{local}:{remote}' for local, remote in target.maps),
                    'placeholder': 'local/folder:~/remote/folder, one per line',
                    'required': True,
                },
                {
                    'text': 'Include',
                    'key': 'include',
                    'num_lines': 3,
                    'default': '\n'.join(target.include),
                    'placeholder': 'Gitignored files to upload, e.g. dist/*',
                },
                {
                    'text': 'File mode',
                    'key': 'file_mode',
                    'default': f'{target.file_mode:o}' if target.file_mode else '',
                    'placeholder': '644, or 755 if executable',
                },
                {
                    'text': 'Folder mode',
                    'key': 'dir_mode',
                    'default': f'{target.dir_mode:o}' if target.dir_mode else '',
                    'placeholder': 'Server default',
                },
                {
                    'text': 'Marker folder',
                    'key': 'marker',
                    'default': target.marker,
                    'placeholder': 'Folder for .deploy-rev, else the first remote folder',
                },
                {
                    'text': 'After push',
                    'key': 'post',
                    'num_lines': 3,
                    'default': '\n'.join(target.post),
                    'placeholder': 'Commands run on the server after a push',
                },
            ],
        )
        self.root = root

        self.warning_lbl = QLabel(
            'Plain FTP sends your password and files unencrypted. Use FTPS '
            'if your host supports it.')
        self.warning_lbl.setObjectName('dialogError')
        self.warning_lbl.setWordWrap(True)
        self.body.addWidget(self.warning_lbl)

        self.fields['protocol'].currentIndexChanged.connect(
            self.on_protocol_changed)
        self.on_protocol_changed()
        self.fields['host'].setFocus()

    def on_protocol_changed(self):
        protocol = self.value('protocol')
        for key in SSH_ONLY:
            self.set_field_visible(key, protocol == 'ssh')
        self.warning_lbl.setVisible(protocol == 'ftp')

    def lines(self, key):
        return [
            line.strip() for line in self.value(key).splitlines()
            if line.strip()]

    def target(self):
        """The target from the fields. Raises ValueError if one is invalid."""
        name = self.value('name')
        if not re.fullmatch(r'[A-Za-z0-9_-]+', name):
            raise ValueError(
                'Use only letters, digits, - and _ in the name')
        maps = []
        for line in self.lines('maps'):
            local, sep, remote = line.partition(':')
            if not sep or not remote.strip():
                raise ValueError(f'Folders need local:remote, got "{line}"')
            maps.append((local.strip().strip('/') or '.', remote.strip()))
        is_ssh = self.value('protocol') == 'ssh'

        def number(key, base):
            text = self.value(key)
            try:
                return int(text, base) if text else None
            except ValueError:
                raise ValueError(f'"{text}" is not a valid number')

        return deploy.Target(
            name=name,
            protocol=self.value('protocol'),
            host=self.value('host'),
            port=number('port', 10),
            user=self.value('user'),
            identity=self.value('identity') if is_ssh else '',
            maps=maps,
            include=self.lines('include'),
            dir_mode=number('dir_mode', 8) if is_ssh else None,
            file_mode=number('file_mode', 8) if is_ssh else None,
            marker=self.value('marker'),
            post=self.lines('post') if is_ssh else [],
        )

    @qasync.asyncSlot()
    async def test(self):
        try:
            target = self.target()
        except ValueError as e:
            self.show_error(str(e))
            return
        self.set_busy(True, 'Connecting...')
        password = (
            self.value('password') if self.fields['password'].isModified()
            else await deploy.get_password(target))
        remote = target.maps[0][1]
        try:
            connection = transport(
                target.protocol, target.host, target.port, target.user,
                target.identity, password)
            files = await connection.list(remote)
        except (RuntimeError, OSError, ftplib.Error) as e:
            self.set_busy(False)
            self.show_error(str(e) or type(e).__name__)
            return
        self.set_busy(False, f'Connected. {len(files)} files in {remote}.')

    @qasync.asyncSlot()
    async def submit(self):
        try:
            target = self.target()
        except ValueError as e:
            self.show_error(str(e))
            return
        if (target.name != self.old_name
                and target.name in await deploy.targets(self.root)):
            self.show_error(f'There is already a target named {target.name}')
            return
        self.set_busy(True)
        try:
            await deploy.save_target(self.root, target, self.old_name)
            if self.fields['password'].isModified():
                await deploy.set_password(target, self.value('password'))
        except RuntimeError as e:
            self.set_busy(False)
            self.show_error(str(e))
            return
        self.accept()
