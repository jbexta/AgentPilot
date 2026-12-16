import shutil
import tempfile

from gui.tests import _load_mirror

_wf = _load_mirror('plugins.workflows.widgets.workflow_settings')
_media = _load_mirror('plugins.workflows.widgets.media_settings')
FEATURE = 'Plugins/workflows/Member settings/Previews'


def test_previews(main, ui):
    folder = tempfile.mkdtemp()
    first = _media._png(folder, 'first.png', 'red')
    second = _media._png(folder, 'second.png', 'blue')
    ws, row_id, settings = _wf._open_member(main, ui, 'image', 'ImageSettings')
    preview = settings.multi_preview

    def frame(path):
        return next(f for f, p in preview._filepaths.items() if p == path)
    try:
        # The row is filled by a generation or a download, neither of
        # which can run offline, so the results are handed in directly.
        ui.run_on_main(lambda: preview.set_results(
            [{'filepath': first}, {'filepath': second}]))
        ui.wait_until(lambda: preview.isVisible() and len(preview._previews) == 2,
                      message="Two results didn't show two previews")
        ui.wait_until(lambda: [r['filepath'] for r in
                               _wf._saved_member(row_id, '1').get('preview.results', [])]
                      == [first, second],
                      message="The previews weren't saved with the member")

        with ui.feature(f'{FEATURE}/select and use'):
            assert ui.run_on_main(lambda: preview.use_button.width()) == 0, (
                "Use is shown before a preview is selected")
            ui.click_widget(ui.run_on_main(lambda: frame(first)))
            ui.wait_until(lambda: preview._selected is frame(first)
                          and preview.use_button.width() > 0,
                          message="Clicking a preview didn't select it and show Use")
            ui.click_widget(preview.use_button)
            _wf._wait_saved(ui, row_id, '1', 'browse.path', first)
            assert ui.run_on_main(settings.widgets[0].path_wgt.get_value) == first

        with ui.feature(f'{FEATURE}/double-click'):
            ui.click_widget(ui.run_on_main(lambda: frame(second)), double=True)
            _wf._wait_saved(ui, row_id, '1', 'browse.path', second)
            assert ui.run_on_main(lambda: preview._selected is frame(second)), (
                "Double-clicking a preview didn't select it")
    finally:
        _wf._remove_rows(main, ui)
        shutil.rmtree(folder, ignore_errors=True)
