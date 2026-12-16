"""Publish to GitHub from the VCS menu, with GitHub faked: the "created"
repo is a temp bare repo."""
import tempfile
from pathlib import Path

import aiohttp

from gui.tests import _load_mirror

fx = _load_mirror('plugins.projects.utils.vcs')
gh = _load_mirror('plugins.projects.gui.gui_utils.github_sign_in')
ftv = _load_mirror('plugins.projects.gui.widgets.file_tree_vcs')


def test_publish_to_github(main, ui):
    created = []
    result = {}

    async def create_repo(token, name, description, private):
        created.append((token, name, description, private))
        if isinstance(result['value'], Exception):
            raise result['value']
        return result['value']

    with fx._isolated_git():
        root = fx._repo()
        bare = Path(tempfile.mkdtemp(prefix='zz_remote_')).resolve()
        fx._git(bare, 'init', '-q', '--bare', '-b', 'main')
        result['value'] = str(bare)
        try:
            with gh._fake_github(approved=False, create_repo=create_repo) as state, \
                    ftv._vcs_project(main, ui, root) as (files, ext):
                _publish_steps(main, ui, root, ext, bare, state, created, result)
        finally:
            fx._remove(root, bare)


def _publish_steps(main, ui, root, ext, bare, state, created, result):
    def origin():
        return fx._git(root, 'remote', 'get-url', 'origin').strip() \
            if fx._git(root, 'remote').split() else None

    with ui.feature('Plugins/projects/Version control/Publish to GitHub/sign in first'):
        ftv._vcs_menu(ui, ext, 'Publish to GitHub...')
        sign_in = gh._dialog(ui, 'Sign in to GitHub')
        assert ui.run_on_main(lambda: gh._find_dialog('Publish to GitHub')) is None, (
            "Publish opened before signing in")
        state['approved'] = True
        gh._wait_closed(ui, sign_in)

    with ui.feature('Plugins/projects/Version control/Publish to GitHub'):
        dialog = gh._dialog(ui, 'Publish to GitHub')
        assert ui.run_on_main(lambda: (
            dialog.value('name'), dialog.value('private'))) == (root.name, True)
        ui.click_widget(dialog.fields['description'])
        ui.type_text('ZZ desc')
        ui.click_widget(dialog.action_btn)
        gh._wait_closed(ui, dialog)
        assert created == [('zz-token', root.name, 'ZZ desc', True)], created
        assert origin() == str(bare), origin()
        ftv._until(lambda: ftv._rev(bare, 'main') == ftv._rev(root, 'HEAD'),
                   "Publish didn't push the commits")
        ui.wait_until(lambda: ext.repo_remotes == ['origin'], timeout=10,
                      message="The VCS menu didn't pick up the remote")

    with ui.feature('Plugins/projects/Version control/Publish to GitHub/errors'):
        fx._git(root, 'remote', 'remove', 'origin')
        ui.run_on_main(ext.refresh)
        ui.wait_until(lambda: ext.repo_remotes == [], timeout=10,
                      message="The removed remote is still in the menu")
        ftv._vcs_menu(ui, ext, 'Publish to GitHub...')
        dialog = gh._dialog(ui, 'Publish to GitHub')
        for value, text in (
            (aiohttp.ClientError(), "Couldn't reach GitHub. Check your connection."),
            (RuntimeError('ZZ name already exists on this account'),
             'ZZ name already exists on this account'),
        ):
            result['value'] = value
            ui.click_widget(dialog.action_btn)
            gh._error(ui, dialog, text)
            assert ui.run_on_main(lambda: (
                dialog.isVisible(), dialog.action_btn.isEnabled())) == (True, True)
            assert origin() is None, f"{text!r} added a remote"

        missing = Path(tempfile.mkdtemp(prefix='zz_gone_')).resolve()
        try:
            result['value'] = str(missing / 'repo.git')
            ui.click_widget(dialog.action_btn)
            gh._wait_closed(ui, dialog)
            ftv._notified(ui, main, 'Published to GitHub, but the push failed')
            assert origin() == result['value'], "A failed push removed the remote"
        finally:
            fx._remove(missing)
