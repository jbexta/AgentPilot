"""The Commit Identity dialog, opened by committing in the VCS panel
without a git identity. GitHub is faked."""
import subprocess

from gui.tests import _load_mirror

fx = _load_mirror('plugins.projects.utils.vcs')
gh = _load_mirror('plugins.projects.gui.gui_utils.github_sign_in')
ftv = _load_mirror('plugins.projects.gui.widgets.file_tree_vcs')

NOREPLY = '1234+zz-user@users.noreply.github.com'


def _config(key):
    """``key`` in the global git config, which is a temp one here."""
    return subprocess.run(['git', 'config', '--global', key],
                          capture_output=True, text=True).stdout.strip()


def test_commit_identity_dialog(main, ui):
    async def identity(token):
        assert token == 'zz-token', token
        return 'ZZ Hub', NOREPLY

    with fx._isolated_git(identity=False):
        root = fx._repo()
        for key in ('user.name', 'user.email'):
            fx._git(root, 'config', '--unset', key)
        fx._write(root, {'a.txt': 'changed\n'})
        try:
            with ftv._vcs_project(main, ui, root) as (files, ext):
                ftv._vcs_menu(ui, ext, 'Changes...')
                changes = ui.wait_until(lambda: ext.vcs_panel).changes
                with ui.feature('Plugins/projects/Version control/Commit identity dialog'):
                    _identity_steps(ui, root, changes, identity)
        finally:
            fx._remove(root)


def _commit(ui, changes):
    ui.click_widget(changes.message_edit)
    ui.hotkey('ctrl', 'a')
    ui.type_text('ZZ identity')
    ui.click_widget(changes.commit_btn)
    return gh._dialog(ui, 'Commit Identity')


def _identity_steps(ui, root, changes, identity):
    head = ftv._rev(root, 'HEAD')
    dialog = _commit(ui, changes)
    assert ui.run_on_main(lambda: (
        dialog.value('name'), dialog.value('email'), dialog.action_btn.isEnabled(),
        dialog.status_lbl.isHidden())) == ('', '', False, True)
    ui.click_widget(dialog.fields['name'])
    ui.type_text('ZZ Typed')
    assert not ui.run_on_main(dialog.action_btn.isEnabled), (
        "Save is enabled without an email")
    ui.click_widget(dialog.cancel_btn)
    gh._wait_closed(ui, dialog)
    assert (_config('user.name'), ftv._rev(root, 'HEAD')) == ('', head), (
        "Cancel saved the identity or committed")

    with gh._fake_github(token='zz-token', get_identity=identity):
        dialog = _commit(ui, changes)
        ui.wait_until(lambda: (dialog.value('name'), dialog.value('email'))
                      == ('ZZ Hub', NOREPLY), timeout=10,
                      message="The identity wasn't filled in from GitHub")
        status = ui.run_on_main(dialog.status_lbl.text)
        assert status.startswith('Filled in from your GitHub account.'), status
        ui.click_widget(dialog.action_btn)
        gh._wait_closed(ui, dialog)
    assert (_config('user.name'), _config('user.email')) == ('ZZ Hub', NOREPLY)
    ftv._until(lambda: ftv._subject(root) == 'ZZ identity',
               "Saving the identity didn't commit")
    author = fx._git(root, 'log', '-1', '--format=%an <%ae>').strip()
    assert author == f'ZZ Hub <{NOREPLY}>', author
