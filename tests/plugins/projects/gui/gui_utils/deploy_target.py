"""The Add/Edit deploy target dialog, opened from the Deploy menu of a temp
repo's Files tree. Test Connection lists a temp "server" folder over the
fake ssh."""
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from PySide6.QtWidgets import QLabel

from gui.tests import _load_mirror
from plugins.projects.gui.gui_utils.deploy_target import DeployTargetDialog
from plugins.projects.utils import deploy
from plugins.projects.utils.deploy import Target

fx = _load_mirror('plugins.projects.utils.vcs')
pg = _load_mirror('plugins.projects.gui.pages.projects')
fd = _load_mirror('plugins.projects.gui.widgets.file_tree_deploy')

KEYS = ['name', 'protocol', 'host', 'port', 'user', 'identity', 'password',
        'maps', 'include', 'file_mode', 'dir_mode', 'marker', 'post']
SSH_ONLY = ('identity', 'file_mode', 'dir_mode', 'post')


@contextmanager
def _failing_ssh():
    """An `ssh` first on the PATH that can't connect."""
    folder = tempfile.mkdtemp(prefix='zz_bin_')
    script = Path(folder, 'ssh')
    script.write_text("#!/bin/sh\necho 'zz: Connection refused' >&2\nexit 255\n")
    script.chmod(0o755)
    path = os.environ['PATH']
    os.environ['PATH'] = f'{folder}{os.pathsep}{path}'
    try:
        yield
    finally:
        os.environ['PATH'] = path
        fx._remove(folder)


def _open(ui, ext, *menu):
    fd._menu(ui, ext, *menu)
    return ui.wait_for_modal(DeployTargetDialog)


def _fill(ui, dialog, **values):
    """Replace the text of each field with its value."""
    for key, text in values.items():
        field = ui.run_on_main(lambda k=key: dialog.fields[k])
        ui.click_widget(field)
        ui.hotkey('ctrl', 'a')
        if text:
            ui.type_text(text)
        else:
            ui.press('backspace')
        ui.wait_until(lambda k=key, t=text: dialog.value(k) == t.strip(),
                      message=f"Typing into {key!r} didn't set it")


def _protocol(ui, dialog, text):
    pg._choose_combo_row(ui, dialog.fields['protocol'], text)
    ui.wait_until(lambda: dialog.fields['protocol'].currentText() == text,
                  message=f"Protocol {text!r} wasn't chosen")


def _save(ui, dialog):
    ui.click_widget(dialog.action_btn)


def _closed(ui, dialog):
    ui.wait_until(lambda: not dialog.isVisible(),
                  message="The dialog didn't close")


def _error(ui, dialog, contains):
    """Wait for the dialog to show an error containing ``contains``."""
    ui.wait_until(
        lambda: not dialog.error_lbl.isHidden()
        and contains in dialog.error_lbl.text(),
        message=f"No error with {contains!r}")


def _cancel(ui, dialog):
    ui.click_widget(dialog.cancel_btn)
    _closed(ui, dialog)


def test_deploy_target_dialog(main, ui):
    with fd._deploy_project(main, ui) as ctx:
        _steps(ui, ctx)


def _steps(ui, ctx):
    ext, root, server = ctx.ext, ctx.root, ctx.server

    with ui.feature('Plugins/projects/Deploy/Deploy target dialog'):
        dialog = _open(ui, ext, 'Add Target...')
        assert ui.run_on_main(lambda: (
            dialog.findChild(QLabel, 'dialogTitle').text(),
            list(dialog.fields),
            dialog.value('name'), dialog.value('protocol'),
            dialog.value('maps'),
            [dialog.fields['protocol'].itemText(i) for i in range(3)],
        )) == ('Add a deploy target', KEYS, 'production', 'ssh',
               '.:~/public_html', ['SSH', 'FTPS', 'FTP (unencrypted)'])
        _fill(ui, dialog, name='zzcancel', host='h')
        _cancel(ui, dialog)
        assert fx._run(deploy.targets(root)) == {}, "Cancel saved a target"

        dialog = _open(ui, ext, 'Add Target...')
        _protocol(ui, dialog, 'FTPS')
        _fill(ui, dialog, name='zzftp', host='ftp.example.com', port='2121',
              user='me', maps='.:~/site\nweb/:/srv/web', include='dist/*',
              marker='~/meta')
        _save(ui, dialog)
        _closed(ui, dialog)
        assert fx._run(deploy.targets(root)) == {'zzftp': Target(
            'zzftp', 'ftps', 'ftp.example.com', 2121, 'me',
            maps=[('.', '~/site'), ('web', '/srv/web')],
            include=['dist/*'], marker='~/meta')}
        ui.wait_until(lambda: list(ext.targets) == ['zzftp'],
                      message="Saving didn't add the target to the menu")
        assert ctx.keyring.store == {}, "An empty password was saved"

    with ui.feature('Plugins/projects/Deploy/Deploy target dialog/protocol fields'):
        dialog = _open(ui, ext, 'Add Target...')
        for text, ssh, warning in (('FTPS', False, False),
                                   ('FTP (unencrypted)', False, True),
                                   ('SSH', True, False)):
            _protocol(ui, dialog, text)
            shown = ui.run_on_main(lambda: (
                {k: dialog.fields[k].isVisible() for k in SSH_ONLY},
                dialog.warning_lbl.isVisible()))
            assert shown == ({k: ssh for k in SSH_ONLY}, warning), (
                f"{text}: {shown}")
        _cancel(ui, dialog)

    with ui.feature('Plugins/projects/Deploy/Deploy target dialog/validation'):
        dialog = _open(ui, ext, 'Add Target...')
        _fill(ui, dialog, name='bad name', host='localhost')
        _save(ui, dialog)
        _error(ui, dialog, 'Use only letters, digits, - and _ in the name')
        _fill(ui, dialog, name='zzprod', maps='nocolon')
        _save(ui, dialog)
        _error(ui, dialog, 'Folders need local:remote, got "nocolon"')
        _fill(ui, dialog, maps='.:')
        _save(ui, dialog)
        _error(ui, dialog, 'Folders need local:remote, got ".:"')
        _fill(ui, dialog, maps=f'.:{server}', port='abc')
        _save(ui, dialog)
        _error(ui, dialog, '"abc" is not a valid number')
        _fill(ui, dialog, port='', file_mode='9')
        _save(ui, dialog)
        _error(ui, dialog, '"9" is not a valid number')
        _fill(ui, dialog, file_mode='', host='')
        assert not ui.run_on_main(lambda: (
            dialog.action_btn.isEnabled() or dialog.extra_buttons[0].isEnabled())
        ), "Save or Test Connection is enabled without a host"
        _fill(ui, dialog, host='localhost')
        assert ui.run_on_main(dialog.action_btn.isEnabled)
        assert list(fx._run(deploy.targets(root))) == ['zzftp'], (
            "An invalid target was saved")

    with ui.feature('Plugins/projects/Deploy/Deploy target dialog/test connection'):
        fx._write(server, {'a.txt': 'a', 'b/c.txt': 'c'})
        test_btn = ui.run_on_main(lambda: dialog.extra_buttons[0])
        assert ui.run_on_main(test_btn.text) == 'Test Connection'
        ui.click_widget(test_btn)
        ui.wait_until(
            lambda: dialog.status_lbl.text() == f'Connected. 2 files in {server}.',
            timeout=10, message="Test Connection didn't list the server")
        assert ui.run_on_main(dialog.error_lbl.isHidden)
        with _failing_ssh():
            ui.click_widget(test_btn)
            _error(ui, dialog, 'zz: Connection refused')
        assert not ui.run_on_main(dialog.status_lbl.isVisible), (
            "A failed connection kept a status")
        assert ui.run_on_main(dialog.action_btn.isEnabled), (
            "A failed connection left the dialog busy")

    with ui.feature('Plugins/projects/Deploy/Deploy target dialog/save'):
        _fill(ui, dialog, password='zz-pw', file_mode='640', post='echo hi')
        _save(ui, dialog)
        _closed(ui, dialog)
        config = fx._git(root, 'config', '--local', '--list')
        for line in ('deploy.zzprod.protocol=ssh', 'deploy.zzprod.host=localhost',
                     f'deploy.zzprod.map=.:{server}',
                     'deploy.zzprod.file-mode=640', 'deploy.zzprod.post=echo hi'):
            assert line in config.splitlines(), f"{line!r} wasn't saved"
        assert 'zz-pw' not in config, "The password was saved to git config"
        assert ctx.keyring.store == {
            ('agentpilot', 'deploy:ssh:@localhost'): 'zz-pw'}, ctx.keyring.store
        ui.wait_until(lambda: list(ext.targets) == ['zzftp', 'zzprod'],
                      message="Saving didn't add the target to the menu")

    with ui.feature('Plugins/projects/Deploy/Deploy target dialog/duplicate name'):
        dialog = _open(ui, ext, 'Add Target...')
        _fill(ui, dialog, name='zzprod', host='other.example.com')
        _save(ui, dialog)
        _error(ui, dialog, 'There is already a target named zzprod')
        assert ui.run_on_main(dialog.isVisible)
        _cancel(ui, dialog)
        assert fx._run(deploy.targets(root))['zzprod'].host == 'localhost'

    with ui.feature('Plugins/projects/Deploy/Deploy target dialog/edit'):
        head = fd._head(root)
        fx._git(root, 'update-ref', 'refs/deploy/zzprod', head)
        dialog = _open(ui, ext, 'zzprod', 'Edit Target...')
        assert ui.run_on_main(lambda: (
            dialog.findChild(QLabel, 'dialogTitle').text(),
            {k: dialog.value(k) for k in KEYS},
        )) == ('Edit deploy target', {
            'name': 'zzprod', 'protocol': 'ssh', 'host': 'localhost',
            'port': '', 'user': '', 'identity': '', 'password': '',
            'maps': f'.:{server}', 'include': '', 'file_mode': '640',
            'dir_mode': '', 'marker': '', 'post': 'echo hi',
        })
        _fill(ui, dialog, name='zzprod')
        _save(ui, dialog)
        _closed(ui, dialog)
        assert list(fx._run(deploy.targets(root))) == ['zzftp', 'zzprod'], (
            "Saving a target unchanged clashed with its own name")

        dialog = _open(ui, ext, 'zzprod', 'Edit Target...')
        _fill(ui, dialog, name='zzlive')
        _save(ui, dialog)
        _closed(ui, dialog)
        targets = fx._run(deploy.targets(root))
        assert set(targets) == {'zzftp', 'zzlive'}, targets
        assert targets['zzlive'].post == ['echo hi']
        assert fx._run(deploy.deployed_commit(root, 'zzlive')) == head, (
            "Renaming lost the last deploy")
        assert fx._run(deploy.deployed_commit(root, 'zzprod')) is None
        assert ctx.keyring.store == {
            ('agentpilot', 'deploy:ssh:@localhost'): 'zz-pw'}, (
            "Editing without typing a password changed it")
        ui.wait_until(lambda: set(ext.targets) == {'zzftp', 'zzlive'},
                      message="Renaming didn't update the menu")
