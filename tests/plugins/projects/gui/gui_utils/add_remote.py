"""The Add Remote dialog of the VCS menu, on a temp repo with a temp bare
repo as the remote. GitHub isn't reached."""
import tempfile
from pathlib import Path

from gui.tests import _load_mirror
from plugins.projects.utils import vcs

fx = _load_mirror('plugins.projects.utils.vcs')
gh = _load_mirror('plugins.projects.gui.gui_utils.github_sign_in')
ftv = _load_mirror('plugins.projects.gui.widgets.file_tree_vcs')


def _type_into(ui, field, text):
    ui.click_widget(field)
    ui.hotkey('ctrl', 'a')
    ui.press('backspace')
    ui.type_text(text)


def test_add_remote(main, ui):
    with fx._isolated_git():
        root = fx._repo()
        remote = Path(tempfile.mkdtemp(prefix='zz_remote_')).resolve()
        fx._git(remote, 'init', '-q', '--bare', '-b', 'main')
        try:
            with ftv._vcs_project(main, ui, root) as (files, ext):
                ftv._vcs_menu(ui, ext, 'Add Remote...')
                dialog = gh._dialog(ui, 'Add Remote')
                _add_remote_steps(ui, root, ext, remote, dialog)
        finally:
            fx._remove(root, remote)


def _add_remote_steps(ui, root, ext, remote, dialog):
    name, url = dialog.fields['name'], dialog.fields['url']

    def remotes():
        return fx._git(root, 'remote').split()

    with ui.feature('Plugins/projects/Version control/Add remote dialog/unreachable'):
        missing = f'{remote}_zz_missing'
        _type_into(ui, url, missing)
        ui.click_widget(dialog.action_btn)
        ui.wait_until(lambda: not dialog.error_lbl.isHidden(), timeout=20,
                      message="An unreachable URL showed no error")
        error = ui.run_on_main(dialog.error_lbl.text)
        assert missing in error and not error.startswith('fatal:'), error
        assert '\n' not in error, f"More than git's first line is shown: {error!r}"
        assert ui.run_on_main(lambda: (
            dialog.isVisible(), url.isEnabled(), dialog.action_btn.isEnabled(),
        )) == (True, True, True), "The dialog isn't usable after the error"
        assert remotes() == [], "An unreachable remote was added"

    with ui.feature('Plugins/projects/Version control/Add remote dialog/private GitHub repo'):
        async def unreachable(path, address):
            raise RuntimeError('fatal: repository not found')
        with fx._patched(vcs, check_remote=unreachable):
            _type_into(ui, url, 'https://github.com/zz-owner/zz-private.git')
            ui.click_widget(dialog.action_btn)
            gh._error(ui, dialog, 'Repository not found, or it is private. Sign in '
                                  'to GitHub in Settings to use private repositories.')
        assert remotes() == [], "An unreachable remote was added"

    with ui.feature('Plugins/projects/Version control/Add remote dialog'):
        assert ui.run_on_main(name.text) == 'origin', "The name isn't origin"
        _type_into(ui, name, '')
        ui.wait_until(lambda: not dialog.action_btn.isEnabled(),
                      message="Add is enabled without a name")
        ui.type_text('upstream')
        _type_into(ui, url, '')
        ui.wait_until(lambda: not dialog.action_btn.isEnabled(),
                      message="Add is enabled without a URL")
        ui.type_text(str(remote))
        ui.wait_until(dialog.action_btn.isEnabled, message="Add isn't enabled")
        ui.click_widget(dialog.action_btn)
        gh._wait_closed(ui, dialog)
        assert remotes() == ['upstream'], remotes()
        assert fx._git(root, 'remote', 'get-url', 'upstream').strip() == str(remote)
        ui.wait_until(lambda: ext.repo_remotes == ['upstream'], timeout=10,
                      message="The VCS menu didn't pick up the remote")
