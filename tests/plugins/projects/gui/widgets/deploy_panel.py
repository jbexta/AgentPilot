"""The Deploy panel of a project's Files tree, pushing a temp repo to a temp
"server" folder over the fake ssh and pulling from it."""
import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QInputDialog

from gui.tests import _load_mirror

fx = _load_mirror('plugins.projects.utils.vcs')
pg = _load_mirror('plugins.projects.gui.pages.projects')
fd = _load_mirror('plugins.projects.gui.widgets.file_tree_deploy')


def _open(ui, ctx, *menu):
    """Choose ``menu`` in the Deploy menu and return the panel once it has
    compared."""
    ext, tabs = ctx.ext, ctx.files.file_preview.tab_widget
    old = ui.run_on_main(lambda: ext.panel and ext.panel.plan)
    fd._menu(ui, ext, *menu)
    panel = ui.wait_until(
        lambda: ext.panel if tabs.currentWidget() is ext.panel else None,
        message="The Deploy tab didn't open")
    _wait_plan(ui, panel, old)
    return panel


def _wait_plan(ui, panel, old):
    """Wait for the panel to show a plan other than ``old``."""
    ui.wait_until(
        lambda: panel.plan is not None and panel.plan is not old
        and panel.refresh_btn.isEnabled(),
        timeout=15, message="The panel didn't compare with the server")


def _refresh(ui, panel):
    old = ui.run_on_main(lambda: panel.plan)
    ui.click_widget(panel.refresh_btn)
    _wait_plan(ui, panel, old)


def _run(ui, panel):
    """Click Push or Pull and wait for the panel to compare again."""
    old = ui.run_on_main(lambda: panel.plan)
    ui.click_widget(panel.run_btn)
    _wait_plan(ui, panel, old)


def _rows(ui, panel):
    """{path: (change, ticked, disabled)} of the panel's changes."""
    return ui.run_on_main(lambda: {
        item.path: (row.text(1), row.checkState(0) == Qt.Checked,
                    row.isDisabled())
        for row, item in panel.items.values()})


def _groups(ui, panel):
    return ui.run_on_main(lambda: [
        panel.file_tree.topLevelItem(i).text(0)
        for i in range(panel.file_tree.topLevelItemCount())])


def _toggle(ui, panel, path):
    """Tick or untick ``path`` by selecting it and pressing space."""
    def checked():
        return next(row for row, item in panel.items.values()
                    if item.path == path).checkState(0)
    before = ui.run_on_main(checked)
    ui.click_tree_item_cell(panel.file_tree, path, 0)
    ui.press('space')
    ui.wait_until(lambda: checked() != before,
                  message=f"Space didn't toggle {path}")


def _deployed(root):
    return fx._git(root, 'rev-parse', 'refs/deploy/zzprod').strip()


def _output(ui, panel):
    return ui.run_on_main(panel.output.toPlainText).splitlines()


def _warning(ui, panel):
    return ui.run_on_main(lambda: (
        panel.warning_lbl.text() if not panel.warning_lbl.isHidden() else '',
        not panel.commit_btn.isHidden()))


def test_deploy_panel(main, ui):
    with fd._deploy_project(main, ui) as ctx:
        (ctx.server / 'README.md').write_text(fd.SITE['README.md'])
        fd._save_target(ui, ctx, 'zzprod', post=['echo posted'])
        _steps(main, ui, ctx)


def _steps(main, ui, ctx):
    root, server = ctx.root, ctx.server
    tabs = ctx.files.file_preview.tab_widget

    with ui.feature('Plugins/projects/Deploy/Deploy panel'):
        panel = _open(ui, ctx, 'zzprod', 'Push...')
        assert ui.run_on_main(lambda: (
            tabs.tabText(tabs.indexOf(panel)), panel.title_lbl.text(),
            panel.run_btn.text(), panel.output.toPlainText(),
        )) == ('Deploy', 'Push to zzprod', 'Push', '')

    with ui.feature('Plugins/projects/Deploy/Deploy panel/plan'):
        head = fd._head(root)
        assert ui.run_on_main(panel.detail_lbl.text) == (
            f'Commit {head[:7]}. First sync: compared by file size')
        assert _groups(ui, panel) == [f'. → {server}']
        assert _rows(ui, panel) == {
            'index.html': ('missing on server', True, False),
            'css/site.css': ('missing on server', True, False),
        }, _rows(ui, panel)
        assert ui.run_on_main(panel.run_btn.isEnabled)

    with ui.feature('Plugins/projects/Deploy/Deploy panel/uncommitted changes'):
        assert _warning(ui, panel) == ('', False), "A clean repo warns"
        fx._write(root, {'index.html': '<h1>ZZ edited</h1>\n'})
        _refresh(ui, panel)
        text, commit_shown = _warning(ui, panel)
        assert text.startswith('You have uncommitted changes') and commit_shown
        ui.click_widget(panel.commit_btn)
        dialog = ui.wait_for_modal(QInputDialog)
        ui.press('esc')
        ui.wait_until(lambda: not dialog.isVisible(),
                      message="Esc didn't close the commit prompt")
        assert fd._head(root) == head, "Cancelling the prompt committed"
        ui.click_widget(panel.commit_btn)
        ui.wait_for_modal(QInputDialog)
        ui.type_text('ZZ panel commit')
        ui.press('enter')
        ui.wait_until(lambda: _warning(ui, panel) == ('', False), timeout=10,
                      message="Committing didn't clear the warning")
        assert fx._git(root, 'log', '-1', '--format=%s').strip() == (
            'ZZ panel commit')
        assert fx._git(root, 'status', '--porcelain') == ''
        head = fd._head(root)
        ui.wait_until(
            lambda: panel.detail_lbl.text().startswith(f'Commit {head[:7]}'),
            message="The panel didn't compare the new commit")

    with ui.feature('Plugins/projects/Deploy/Deploy panel/push'):
        _toggle(ui, panel, 'css/site.css')
        _run(ui, panel)
        assert (server / 'index.html').read_text() == '<h1>ZZ edited</h1>\n'
        assert not (server / 'css' / 'site.css').exists(), (
            "An unticked file was pushed")
        output = _output(ui, panel)
        for line in (f'. → {server}: 1 uploaded, 0 deleted',
                     f'Deployed {head[:7]} to zzprod', '$ echo posted',
                     'posted'):
            assert line in output, f"{line!r} isn't in the output {output}"
        assert _deployed(root) == head
        assert _rows(ui, panel) == {
            'css/site.css': ('missing on server', False, False)}, (
            _rows(ui, panel))

        _toggle(ui, panel, 'css/site.css')
        _run(ui, panel)
        assert (server / 'css' / 'site.css').read_text() == fd.SITE['css/site.css']
        assert ui.run_on_main(lambda: (
            panel.detail_lbl.text(), panel.run_btn.isEnabled(),
            panel.file_tree.topLevelItemCount(),
        )) == (f'Commit {head[:7]}. Nothing to push', False, 0)

    with ui.feature('Plugins/projects/Deploy/Deploy panel/pull'):
        (server / 'index.html').write_text('<h1>Edited on the server</h1>\n')
        (server / 'upload.jpg').write_text('jpg')
        (server / 'css' / 'site.css').write_text('body { color: red }\n')
        fx._write(root, {'css/site.css': 'local edit\n'})
        pulled = _open(ui, ctx, 'zzprod', 'Pull...')
        assert pulled is panel, "Pull opened a second Deploy tab"
        assert ui.run_on_main(lambda: (
            [tabs.tabText(i) for i in range(tabs.count())].count('Deploy'),
            panel.title_lbl.text(), panel.run_btn.text(),
            panel.detail_lbl.text(),
        )) == (1, 'Pull from zzprod', 'Pull', f'Compared with {head[:7]}')
        assert _groups(ui, panel) == [f'. ← {server}']
        assert _rows(ui, panel) == {
            'index.html': ('changed on server', True, False),
            'upload.jpg': ('new on server', False, False),
            'css/site.css': ('changed on server (local changes)', False, True),
        }, _rows(ui, panel)
        _toggle(ui, panel, 'upload.jpg')
        _run(ui, panel)
        assert (root / 'index.html').read_text() == (
            '<h1>Edited on the server</h1>\n')
        assert (root / 'upload.jpg').read_text() == 'jpg'
        assert (root / 'css' / 'site.css').read_text() == 'local edit\n', (
            "Pull overwrote a file with local changes")
        assert f'{server} → .: 2 downloaded, 0 deleted' in _output(ui, panel)

    with ui.feature('Plugins/projects/Deploy/Deploy panel/errors'):
        fx._git(root, 'checkout', '--', 'css/site.css')
        head = fd._commit(root, {}, 'Pulled')
        marker = server / '.deploy-rev'
        saved = marker.read_text()
        marker.write_text(json.dumps({'commit': 'f' * 40}))
        ui.click_widget(panel.refresh_btn)
        ui.wait_until(lambda: 'does not have' in _warning(ui, panel)[0],
                      timeout=15, message="A failed comparison showed no error")
        assert ui.run_on_main(lambda: (
            panel.run_btn.isEnabled(), panel.file_tree.topLevelItemCount(),
            panel.refresh_btn.isEnabled())) == (False, 0, True)
        marker.write_text(saved)

        fx._git(root, 'config', '--local', '--replace-all',
                'deploy.zzprod.post', 'exit 3')
        fd._refresh(ui, ctx.ext)
        panel = _open(ui, ctx, 'zzprod', 'Push...')
        _run(ui, panel)
        failed = 'post-deploy step 1 failed'
        assert any(failed in line for line in _output(ui, panel)), (
            _output(ui, panel))
        ui.wait_until(
            lambda: any(failed in text for text in pg._notifications(main)),
            message="A failed push wasn't notified")
        assert _deployed(root) == head, "The failed push wasn't recorded"
