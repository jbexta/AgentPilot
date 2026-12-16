from PySide6.QtWidgets import QApplication, QColorDialog

from gui.tests import _load_mirror

_wf = _load_mirror('plugins.workflows.widgets.workflow_settings')


def test_notif_settings(main, ui):
    ws, row_id, settings = _wf._open_member(main, ui, 'notif', 'NotifSettings')
    fields = settings.widgets[0]
    try:
        with ui.feature('Plugins/workflows/Member settings/Notification'):
            assert ui.run_on_main(lambda: (
                fields.icon_wgt.get_value(), fields.duration_wgt.get_value(),
                fields.title_wgt.isVisible(), fields.color_wgt.get_value(),
            )) == ('Information', 5000, False, '#ff438bb9'), (
                "A new notification's defaults are wrong")

            _wf._choose(ui, fields.icon_wgt, 'Warning')
            _wf._wait_saved(ui, row_id, '1', 'icon', 'Warning')
            _wf._type(ui, fields.duration_wgt.inner_widget, '3000')
            _wf._wait_saved(ui, row_id, '1', 'duration', 3000)

            ui.click_widget(fields.title_tgl)
            ui.wait_until(fields.title_wgt.isVisible,
                          message="Checking Title didn't show the title field")
            _wf._type(ui, fields.title_wgt.widget, 'zz title')
            _wf._wait_saved(ui, row_id, '1', 'title', 'zz title')

            _wf._type(ui, fields.text_wgt.widget, 'zz body')
            _wf._wait_saved(ui, row_id, '1', 'text', 'zz body')

            ui.click_widget(fields.color_wgt)
            ui.wait_for_modal(QColorDialog)
            ui.press('esc')
            ui.wait_until(lambda: not isinstance(QApplication.activeModalWidget(),
                                                 QColorDialog),
                          message="Esc didn't close the color dialog")
            assert ui.run_on_main(fields.color_wgt.get_value) == '#ff438bb9', (
                "Cancelling the color dialog changed the color")
    finally:
        _wf._remove_rows(main, ui)
