import json
import shutil
import tempfile
from types import SimpleNamespace

from gui.tests import _load_mirror
from utils import sql

_wf = _load_mirror('plugins.workflows.widgets.workflow_settings')
_media = _load_mirror('plugins.workflows.widgets.media_settings')
FEATURE = 'Plugins/workflows/Member settings/Workflow results'
BLOCK = f'{_wf.PREFIX}_results'


def _image(member_id, path, x):
    return _wf._member(member_id, 'image', x, 60, **{'browse.path': path})


def _add_block(config):
    """Save a block holding ``config`` and return its uuid."""
    sql.execute("DELETE FROM blocks WHERE name = ?", (BLOCK,))
    sql.execute("INSERT INTO blocks (name, config) VALUES (?, ?)",
                (BLOCK, json.dumps(config)))
    return sql.get_scalar("SELECT uuid FROM blocks WHERE name = ?", (BLOCK,))


def _run(main, ui, uuid, filepath, results):
    from plugins.workflows.widgets.workflow_popup import run_entity_workflow_on_file
    ui.run_on_main(lambda: run_entity_workflow_on_file(
        main, uuid, filepath, results.append, entity_table='blocks'))


def _cleanup(main, ui):
    ui.dismiss_modals()
    contexts = f"SELECT id FROM contexts WHERE name LIKE '{_wf.PREFIX}%'"
    sql.execute(f"DELETE FROM contexts_messages WHERE context_id IN ({contexts})")
    sql.execute(f"DELETE FROM contexts WHERE name LIKE '{_wf.PREFIX}%'")
    sql.execute("DELETE FROM blocks WHERE name = ?", (BLOCK,))


def test_workflow_results(main, ui):
    from plugins.workflows.widgets.workflow_popup import RunWorkflowPopup
    folder = tempfile.mkdtemp()
    source = _media._png(folder, 'source.png', 'white')
    first = _media._png(folder, 'first.png', 'red')
    second = _media._png(folder, 'second.png', 'blue')
    results = []
    try:
        with ui.feature(f'{FEATURE}/single image'):
            uuid = _add_block({'_TYPE': 'image', 'browse.path': first})
            _run(main, ui, uuid, source, results)
            ui.wait_until(lambda: results == [first], timeout=15,
                          message="A run producing one image didn't hand it back")

        with ui.feature(f'{FEATURE}/several images'):
            results.clear()
            uuid = _add_block({'_TYPE': 'workflow', 'inputs': [], 'params': [],
                               'members': [_image('1', first, 40),
                                           _image('2', second, 160)]})
            _run(main, ui, uuid, source, results)
            popup = ui.wait_for_modal(RunWorkflowPopup, timeout=15)
            assert ui.run_on_main(popup.windowTitle) == 'Workflow Results'
            preview = popup.multi_preview
            ui.wait_until(lambda: sorted(preview._filepaths.values()) == [first, second],
                          message="The results popup doesn't show both images")
            frame = ui.run_on_main(lambda: next(
                f for f, p in preview._filepaths.items() if p == second))
            ui.click_widget(frame, double=True)
            ui.wait_until(lambda: results == [second],
                          message="Double-clicking a result didn't use it")
            ui.wait_until(lambda: not popup.isVisible(),
                          message="Using a result didn't close the popup")

            results.clear()
            _run(main, ui, uuid, source, results)
            popup = ui.wait_for_modal(RunWorkflowPopup, timeout=15)
            preview = popup.multi_preview
            frame = ui.wait_until(lambda: next(
                (f for f, p in preview._filepaths.items() if p == first), None),
                message="The results popup doesn't show the first image")
            ui.click_widget(frame)
            ui.click_widget(preview.use_button)
            ui.wait_until(lambda: results == [first] and not popup.isVisible(),
                          message="Use didn't hand back the selected result and close")

        with ui.feature(f'{FEATURE}/no image'):
            results.clear()
            uuid = _add_block({'_TYPE': 'image', 'browse.path': source})
            _run(main, ui, uuid, source, results)
            ui.wait_until(lambda: _wf._notified(main, 'finished without producing an image'),
                          timeout=15, message="A run without images didn't say so")
            _run(main, ui, 'zz-missing-uuid', source, results)
            ui.wait_until(lambda: _wf._notified(main, "Couldn't load workflow"),
                          message="A missing workflow didn't say it couldn't load it")
            assert results == [], f"Runs without images handed back {results}"
    finally:
        _cleanup(main, ui)
        shutil.rmtree(folder, ignore_errors=True)


def test_workflow_result_parsing(main, ui):
    from plugins.workflows.widgets.workflow_popup import _collect_image_results
    folder = tempfile.mkdtemp()
    try:
        with ui.feature(f'{FEATURE}/result parsing'):
            image = _media._png(folder, 'out.png')
            source = _media._png(folder, 'in.png')
            sound = _media._wav(folder, 'out.wav')
            request = {'request_id': 'r1', 'model_name': 'm', 'provider': 'fal'}
            contents = [
                json.dumps({'filepath': image}),
                json.dumps({'filepath': source}),
                json.dumps({'filepath': sound}),
                json.dumps({'filepath': f'{folder}/missing.png'}),
                json.dumps(request),
                json.dumps({'request_id': 'no model'}),
                'plain text',
                json.dumps(['not', 'a', 'dict']),
            ]
            workflow = SimpleNamespace(message_history=SimpleNamespace(
                messages=[SimpleNamespace(content=c) for c in contents]))
            found = _collect_image_results(workflow, skip_paths={source})
            assert found == [{'filepath': image}, request], f"Parsed {found}"
            assert _collect_image_results(SimpleNamespace(
                message_history=SimpleNamespace(messages=[]))) == []
    finally:
        shutil.rmtree(folder, ignore_errors=True)
