"""The Deploy menu of a project's Files tree, on a temp repo deployed to a
temp "server" folder over the fake ssh. Also the fixtures the other deploy
GUI tests load with ``_load_mirror``."""
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication, QMenu, QMessageBox

from gui.tests import _load_mirror
from plugins.projects.utils import deploy
from plugins.projects.utils.deploy import Target

fx = _load_mirror('plugins.projects.utils.vcs')
tx = _load_mirror('plugins.projects.utils.deploy_transport')
pg = _load_mirror('plugins.projects.gui.pages.projects')

SITE = {
    'index.html': '<h1>ZZ</h1>\n',
    'css/site.css': 'body {}\n',
    'README.md': 'readme\n',
}


@contextmanager
def _deploy_project(main, ui, files=None):
    """Open a temp repo of ``files`` as a project, with a fake ssh and
    keyring, and yield its page, root, temp server folder, Files tree,
    Deploy extension and the keyring."""
    keyring = tx._fake_keyring()
    with fx._isolated_git(), tx._fake_ssh(), \
            fx._patched(deploy, keyring=keyring):
        root = fx._repo(files or SITE)
        server = Path(tempfile.mkdtemp(prefix='zz_server_'))
        try:
            with pg._temp_project(main, ui, path=root) as (page, _, _):
                files_tree = _show_files(ui, page)
                yield SimpleNamespace(
                    page=page, root=root, server=server, files=files_tree,
                    ext=_extension(ui, files_tree), keyring=keyring)
        finally:
            fx._remove(root, server)


def _show_files(ui, page):
    ui.click_tab(page.config_widget.widgets[1].content, 'Files')
    return pg._files(page)


def _extension(ui, files, visible=True):
    """The Files tree's Deploy extension, once it's shown or hidden."""
    ext = ui.run_on_main(lambda: next(
        e for e in files.extensions if type(e).__name__ == 'FileTreeDeploy'))
    ui.wait_until(lambda: ext.isVisible() == visible, timeout=10,
                  message=f"The Deploy menu isn't {'shown' if visible else 'hidden'}")
    return ext


def _head(root):
    return fx._git(root, 'rev-parse', 'HEAD').strip()


def _commit(root, files, message='ZZ change'):
    fx._write(root, files)
    fx._git(root, 'add', '-A')
    fx._git(root, 'commit', '-q', '-m', message)
    return _head(root)


def _save_target(ui, ctx, name, **kwargs):
    """Save an ssh target to the temp server, and refresh the menu."""
    fx._run(deploy.save_target(ctx.root, Target(
        name, 'ssh', 'localhost', maps=[('.', str(ctx.server))], **kwargs)))
    _refresh(ui, ctx.ext)


def _refresh(ui, ext):
    """Refresh the Deploy menu, waiting for it to have the repo's targets."""
    expected = fx._run(deploy.targets(ext.repo_root))
    ui.run_on_main(ext.refresh)
    ui.wait_until(lambda: ext.targets == expected,
                  message="The Deploy menu didn't load the targets")


def _action_point(text):
    popup = QApplication.activePopupWidget()
    if not isinstance(popup, QMenu):
        return None
    action = next((a for a in popup.actions()
                   if a.text() == text and a.isVisible()), None)
    if action is None:
        return None
    point = popup.mapToGlobal(popup.actionGeometry(action).center())
    return point.x(), point.y()


def _menu(ui, ext, *texts):
    """Open the Deploy menu and click through ``texts``."""
    ui.click_widget(ui.run_on_main(
        lambda: ext.menu.inner_widget.btn_deploy.widget_ref))
    for text in texts:
        ui.click_coords(*ui.wait_until(
            lambda t=text: _action_point(t),
            message=f"No Deploy menu action {text!r}"))


def _menu_labels(ui, ext, containing, *texts):
    """The labels of the Deploy menu, or its submenu at ``texts``, once it
    has ``containing``. The menu is closed again."""
    _menu(ui, ext, *texts)

    def labels():
        popup = QApplication.activePopupWidget()
        found = [a.text() for a in getattr(popup, 'actions', list)()
                 if a.text()]
        return found if containing in found else None
    try:
        return ui.wait_until(labels, message=f"No menu with {containing!r}")
    finally:
        ui.dismiss_modals()


def test_deploy_menu(main, ui):
    with pg._temp_project(main, ui) as (page, _, _):
        ext = _extension(ui, _show_files(ui, page), visible=False)
        time.sleep(1)
        outside_repo = ui.run_on_main(ext.isVisible)

    with _deploy_project(main, ui) as ctx:
        _steps(main, ui, ctx, outside_repo)


def _steps(main, ui, ctx, outside_repo):
    ext, root, server = ctx.ext, ctx.root, ctx.server

    with ui.feature('Plugins/projects/Deploy/Deploy menu'):
        assert not outside_repo, "The Deploy menu shows outside a git repo"
        assert _menu_labels(ui, ext, 'Add Target...') == [
            'Add Target...'], "A repo without targets lists some"
        _save_target(ui, ctx, 'zzprod')
        _save_target(ui, ctx, 'zzold')
        assert _menu_labels(ui, ext, 'Add Target...') == [
            'zzprod', 'zzold', 'Add Target...']
        assert _menu_labels(ui, ext, 'Push...', 'zzold') == [
            'Push...', 'Pull...', 'Edit Target...', 'Delete Target...']

    with ui.feature('Plugins/projects/Deploy/Deploy menu/delete target'):
        (server / 'kept.txt').write_text('kept\n')
        fx._git(root, 'update-ref', 'refs/deploy/zzold', _head(root))
        for answer in (QMessageBox.No, QMessageBox.Yes):
            _menu(ui, ext, 'zzold', 'Delete Target...')
            box = ui.wait_for_modal(QMessageBox)
            assert "Delete deploy target 'zzold'?" in ui.run_on_main(box.text)
            ui.confirm(answer)
            if answer == QMessageBox.No:
                time.sleep(0.5)
                assert 'zzold' in fx._run(deploy.targets(root)), (
                    "No deleted the target")
        ui.wait_until(lambda: list(ext.targets) == ['zzprod'],
                      message="Yes didn't remove the target from the menu")
        assert list(fx._run(deploy.targets(root))) == ['zzprod']
        assert fx._run(deploy.deployed_commit(root, 'zzold')) is None, (
            "The deleted target's last deploy was kept")
        assert (server / 'kept.txt').read_text() == 'kept\n', (
            "Deleting the target touched the server")
        (server / 'kept.txt').unlink()

    with ui.feature('Plugins/projects/Deploy/Deploy menu/push()'):
        try:
            fx._run(ext.push('zznope'))
            raise AssertionError("push() of an unknown target didn't refuse")
        except ValueError as e:
            assert "No deploy target 'zznope'" in str(e), e
            assert 'Targets: zzprod' in str(e), e
        text = fx._run(ext.push('zzprod'))
        assert f'Deployed {_head(root)[:7]} to zzprod' in text, text
        assert 'Not ticked' not in text, text
        for rel, content in SITE.items():
            assert (server / rel).read_text() == content, f"{rel} wasn't pushed"

        (server / 'css' / 'site.css').write_text('edited on the server\n')
        head = _commit(root, {'css/site.css': 'body { margin: 0 }\n',
                              'index.html': '<h1>Two</h1>\n'})
        text = fx._run(ext.push('zzprod'))
        assert f'Deployed {head[:7]} to zzprod' in text, text
        assert text.endswith(
            'Not ticked, so skipped: css/site.css (changed on server)'), text
        assert (server / 'index.html').read_text() == '<h1>Two</h1>\n'
        assert (server / 'css' / 'site.css').read_text() == (
            'edited on the server\n'), "A file changed on the server was pushed"

    with ui.feature('Plugins/projects/Deploy/Deploy menu/pull()'):
        (server / 'index.html').write_text('<h1>Edited on the server</h1>\n')
        (server / 'upload.jpg').write_text('jpg')
        text = fx._run(ext.pull('zzprod'))
        assert f'{server} → .: 2 downloaded, 0 deleted' in text, text
        assert text.endswith(
            'Not ticked, so skipped: upload.jpg (new on server)'), text
        assert (root / 'index.html').read_text() == (
            '<h1>Edited on the server</h1>\n')
        assert (root / 'css' / 'site.css').read_text() == (
            'edited on the server\n')
        assert not (root / 'upload.jpg').exists(), (
            "pull() took a change that isn't ticked by default")
        try:
            fx._run(ext.pull('zznope'))
            raise AssertionError("pull() of an unknown target didn't refuse")
        except ValueError as e:
            assert 'Targets: zzprod' in str(e), e

    with ui.feature('Plugins/projects/Deploy'):
        shown = ui.run_on_main(lambda: ctx.files.get_agent_visualisation([]))
        for line in ('push(target: str)', 'pull(target: str)',
                     'Deploy targets: zzprod'):
            assert line in shown, f"{line!r} isn't in the Files tree's view"
        assert fx._run(deploy.deployed_commit(root, 'zzprod')) == head
        assert f'"commit": "{head}"' in (server / '.deploy-rev').read_text()
