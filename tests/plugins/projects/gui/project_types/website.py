"""A Website project, served by a fake virtualenv Python that runs
`http.server` in place of Flask."""
import asyncio
import shutil
import socket
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QUrl

from gui.tests import _load_mirror
from plugins.projects.core.web_stacks.node import NodeStack
from plugins.projects.core.web_stacks.php import PhpStack
from plugins.projects.core.web_stacks.python import PythonStack
from plugins.projects.core.web_stacks.static import StaticStack
from plugins.projects.gui.project_types.website import (
    WebsiteProject, preview_url, resolve_stack,
)
from plugins.projects.utils.services import runner
from plugins.projects.utils.tls_proxy import free_port

pg = _load_mirror('plugins.projects.gui.pages.projects')
_workflow_pages = _load_mirror('plugins.workflows.pages.__init__')


def _serve_here(path):
    """Make ``path`` a Flask project whose venv Python serves the folder."""
    (path / 'app.py').write_text('from flask import Flask\napp = Flask(__name__)\n')
    (path / 'index.html').write_text('<title>ZZ site</title><h1>ZZ</h1>\n')
    python = path / '.venv' / 'bin' / 'python'
    python.parent.mkdir(parents=True)
    python.write_text(
        f'#!/bin/sh\nexec "{sys.executable}" -u -m http.server "$9" '
        '--bind 127.0.0.1\n')
    python.chmod(0o755)


def _pick(ui, combo, text):
    """Choose ``text`` in a Combo field's filter popup."""
    ui.click_widget(combo)
    ui.wait_until(lambda: combo._filter_popup and combo._filter_popup.isVisible(),
                  message="The combo's popup didn't open")

    def coords():
        view = combo._filter_popup.list_view
        model = view.model()
        row = next(r for r in range(model.rowCount())
                   if model.index(r, 0).data() == text)
        point = view.viewport().mapToGlobal(
            view.visualRect(model.index(row, 0)).center())
        return point.x(), point.y()
    ui.click_coords(*ui.run_on_main(coords))


def _output(view):
    return view.widgets[2].pages['Output'].view.toPlainText()


def test_website_project(main, ui):
    try:
        _website_steps(main, ui)
    finally:
        ui.run_on_main(runner.stop)


def _website_steps(main, ui):
    with pg._temp_project(main, ui, 'website') as (page, project_id, path):
        view = page.config_widget
        fields = view.widgets[0]
        run_btn = fields.web_run_wgt

        with ui.feature('Plugins/projects/Project types/Website/view'):
            keys = ui.run_on_main(lambda: [f['key'] for f in fields.schema])
            assert keys == ['working_dir', '_PROJECT_TYPE', 'web_stack',
                            'web_port', 'web_https', 'web_run'], keys
            stacks = ui.run_on_main(lambda: fields.schema[2]['type'])
            assert stacks[0] == 'Auto' and {'Node', 'PHP', 'Python', 'Static'} <= set(stacks)
            tabs = ui.run_on_main(lambda: (
                [view.widgets[1].content.tabText(i) for i in range(view.widgets[1].content.count())],
                view.widgets[2].content.tabText(view.widgets[2].content.count() - 1),
            ))
            assert tabs == (['Files', 'Preview', 'Context'], 'Output'), tabs

        with ui.feature('Plugins/projects/Project types/Website/stack unavailable'):
            _pick(ui, fields.web_stack_wgt, 'Node')
            ui.wait_until(lambda: pg._project_config(project_id).get('web_stack') == 'Node',
                          message="Picking Node wasn't saved")
            missing = NodeStack.requirement(str(path))
            assert missing
            ui.click_widget(run_btn)
            ui.wait_until(lambda: f'[Node] {missing}' in _output(view),
                          message="What's missing wasn't printed")
            assert missing in pg._notifications(main)
            assert not runner.running()
            _workflow_pages.clear_notifications(main, ui)
            _pick(ui, fields.web_stack_wgt, 'Auto')

        _serve_here(path)
        port = free_port()
        with ui.feature('Plugins/projects/Project types/Website/run'):
            spin = ui.run_on_main(lambda: fields.web_port_wgt.inner_widget)
            ui.click_widget(spin)
            ui.hotkey('ctrl', 'a')
            ui.type_text(str(port))
            ui.wait_until(lambda: pg._project_config(project_id).get('web_port') == port,
                          message="The port wasn't saved")
            ui.click_tab(view.widgets[1].content, 'Preview')
            ui.click_widget(run_btn)
            ui.wait_until(runner.running, message="The services didn't start")
            ui.wait_until(lambda: run_btn.toolTip() == 'Stop',
                          message="The run button didn't become Stop")
            preview = view.widgets[1].pages['Preview']
            address = f'http://127.0.0.1:{port}/'
            ui.wait_until(lambda: preview.web_view.title() == 'ZZ site', timeout=25,
                          message="The preview didn't show the site")
            assert ui.run_on_main(preview.address_bar.text) == address
            output = ui.run_on_main(lambda: _output(view))
            assert '[Python] starting' in output and '[python] $ ' in output, output
            assert f'--port {port}' in output, output

        with ui.feature('Plugins/projects/Project types/Website/stop'):
            ui.click_widget(run_btn)
            ui.wait_until(lambda: not runner.running(), message="Stop didn't stop it")
            ui.wait_until(lambda: run_btn.toolTip() == 'Run this project',
                          message="Stop didn't turn back into run")
            assert '[python] stopped' in ui.run_on_main(lambda: _output(view))

        with ui.feature('Plugins/projects/Project types/Website/switching folder stops services'):
            ui.click_widget(run_btn)
            ui.wait_until(runner.running, message="The services didn't start")
            with pg._temp_project(main, ui, 'website', name='ZZ_temp_project_2'):
                assert not ui.run_on_main(runner.running), (
                    "Opening another folder kept the services running")

        with ui.feature('Plugins/projects/Project types/Website/preview'):
            ui.click_tree_item_cell(page.tree, pg.TEMP_PROJECT, 0)
            ui.wait_until(lambda: page.get_selected_item_id() == project_id,
                          message="The project didn't reopen")
            view = page.config_widget
            ui.click_tab(view.widgets[1].content, 'Preview')
            preview = view.widgets[1].pages['Preview']
            page_url = (path / 'index.html').as_uri()
            ui.click_widget(preview.address_bar)
            ui.hotkey('ctrl', 'a')
            ui.type_text(page_url)
            ui.press('enter')
            ui.wait_until(lambda: preview.web_view.url() == QUrl(page_url),
                          message="Enter didn't load the address")
            ui.wait_until(lambda: preview.web_view.title() == 'ZZ site', timeout=10,
                          message="The page didn't load")
            loads = []
            ui.run_on_main(lambda: preview.web_view.loadStarted.connect(
                lambda: loads.append(1)))
            ui.click_widget(preview.reload_btn)
            ui.wait_until(lambda: loads, message="The reload button didn't reload")
            assert ui.run_on_main(preview.web_view.url) == QUrl(page_url)
            ui.click_widget(preview.address_bar)
            ui.hotkey('ctrl', 'a')
            ui.press('backspace')
            ui.press('enter')
            ui.wait_until(lambda: preview.web_view.url() == QUrl('about:blank'),
                          message="An empty address didn't show a blank page")

        with ui.feature('Plugins/projects/Project types/Website/preview follows the server'):
            _follow_steps(ui, preview)

        with ui.feature('Plugins/projects/Project types/Website/run without a path'):
            missing_dir = path / 'missing'
            with pg._temp_project(main, ui, 'website', path=missing_dir,
                                  name='ZZ_temp_project_2') as (page2, _, _):
                _workflow_pages.wait_notified(main, ui, 'Path does not exist')
                _workflow_pages.clear_notifications(main, ui)
                ui.click_widget(page2.config_widget.widgets[0].web_run_wgt)
                ui.wait_until(
                    lambda: _output(page2.config_widget).endswith('Set a project path first'),
                    message="Running without a folder didn't say so")
                assert not runner.running()


def _follow_steps(ui, preview):
    from gui import main as gui_main
    closed, served = free_port(), socket.socket()
    served.bind(('127.0.0.1', 0))
    served.listen()
    printed = f'http://localhost:{served.getsockname()[1]}/'
    future = asyncio.run_coroutine_threadsafe(
        preview.open_when_ready(f'http://127.0.0.1:{closed}/'), gui_main.loop)
    try:
        ui.wait_until(lambda: preview._awaiting, message="The preview isn't waiting")
        ui.run_on_main(lambda: runner.output.emit(
            f'[node] also at http://127.0.0.1:{closed}/x'))
        assert ui.run_on_main(lambda: preview._awaiting) == f'http://127.0.0.1:{closed}/'
        ui.run_on_main(lambda: runner.output.emit(f'[node] Local: {printed}.'))
        ui.wait_until(lambda: preview.address_bar.text() == printed, timeout=10,
                      message="The preview didn't follow the printed url")
        future.result(10)
    finally:
        ui.run_on_main(lambda: setattr(preview, '_awaiting', None))
        served.close()


def test_website_helpers(main, ui):
    folder = Path(tempfile.mkdtemp())
    try:
        with ui.feature('Plugins/projects/Project types/Website/preview trusts local certificates'):
            for host, trusted in (('localhost', True), ('127.0.0.1', True),
                                  ('example.com', False)):
                accepted = []
                error = SimpleNamespace(
                    url=lambda h=host: QUrl(f'https://{h}:8443/'),
                    acceptCertificate=lambda: accepted.append(True))
                WebsiteProject.Website_Preview.accept_local_certificate(error)
                assert bool(accepted) == trusted, host

        with ui.feature('Plugins/projects/Project types/Website/preview url'):
            (folder / 'index.html').write_text('<h1>')
            static = {'working_dir': str(folder), 'web_port': 9000}
            assert resolve_stack('Auto', str(folder)) is StaticStack
            assert preview_url(StaticStack, {**static, 'web_https': True}) == (
                folder / 'index.html').as_uri()
            assert resolve_stack('PHP', str(folder)) is PhpStack
            assert resolve_stack('Nope', str(folder)) is None
            assert preview_url(PhpStack, static) == 'http://127.0.0.1:9000/'
            assert preview_url(PythonStack, {**static, 'web_https': True}) == (
                'https://127.0.0.1:9000/')
            assert preview_url(PythonStack, {'working_dir': str(folder)}) == (
                'http://127.0.0.1:8080/')
            (folder / 'main.py').write_text('from fastapi import FastAPI\n')
            assert resolve_stack('', str(folder)) is PythonStack
            assert WebsiteProject.Website_Preview.port_open('file:///x') is False
    finally:
        shutil.rmtree(folder, ignore_errors=True)
