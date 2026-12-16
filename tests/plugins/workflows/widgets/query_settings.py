from gui.tests import _load_mirror

_wf = _load_mirror('plugins.workflows.widgets.workflow_settings')


def test_query_settings(main, ui):
    ws, row_id, settings = _wf._open_member(main, ui, 'query', 'QuerySettings')
    fields = settings.widgets[0]
    try:
        with ui.feature('Plugins/workflows/Member settings/Query'):
            assert ui.run_on_main(lambda: (
                fields.method_wgt.get_value(), fields.return_type_wgt.isVisible(),
            )) == ('Results', True), "Results doesn't show the return type"
            _wf._type(ui, fields.query_wgt.widget, 'SELECT 1')
            _wf._wait_saved(ui, row_id, '1', 'query', 'SELECT 1')
            _wf._choose(ui, fields.return_type_wgt, 'Dict')
            _wf._wait_saved(ui, row_id, '1', 'return_type', 'Dict')

            _wf._choose(ui, fields.method_wgt, 'Scalar')
            _wf._wait_saved(ui, row_id, '1', 'method', 'Scalar')
            ui.wait_until(lambda: not fields.return_type_wgt.isVisible(),
                          message="Scalar still shows the return type")
            _wf._choose(ui, fields.method_wgt, 'Results')
            ui.wait_until(fields.return_type_wgt.isVisible,
                          message="Results didn't show the return type again")
    finally:
        _wf._remove_rows(main, ui)
