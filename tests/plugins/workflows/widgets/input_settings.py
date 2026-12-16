from gui.tests import _load_mirror

_wf = _load_mirror('plugins.workflows.widgets.workflow_settings')
FEATURE = 'Plugins/workflows/Member settings/Connection settings'


def test_connection_settings(main, ui):
    members = [_wf._member('1', 'condition', 40, 60),
               _wf._member('2', 'text', 160, 60),
               _wf._member('3', 'wait', 280, 60)]
    inputs = [_wf._input('1', '2'), _wf._input('2', '3'),
              _wf._input('3', '2', looper=True)]
    _, ws, row_id = _wf._open_workflow(main, ui, members, inputs)

    def open_line(key):
        _wf._click_line(ui, ws, key)
        settings = _wf._member_settings(ui, ws, 'InputSettings')
        ui.wait_until(lambda: settings.input_key == key,
                      message=f"The settings shown aren't those of {key}")
        return settings

    def saved(key):
        return _wf._saved_inputs(row_id).get(key, {})
    try:
        with ui.feature(f'{FEATURE}/loop'):
            looper = open_line(('2', '3')).widgets[0].widgets[0]
            assert not ui.run_on_main(looper.max_loops_tgl.isVisible), (
                "Max loops is shown on a connection that isn't a looper")
            ui.click_widget(looper.looper_wgt)
            ui.wait_until(lambda: saved(('2', '3')).get('looper') is True,
                          message="Checking Loop didn't save the looper")
            ui.wait_until(looper.max_loops_tgl.isVisible,
                          message="Loop didn't show Max loops")
            ui.click_widget(looper.looper_wgt)
            ui.wait_until(lambda: saved(('2', '3')).get('looper') is False,
                          message="Unchecking Loop didn't save it")

        with ui.feature(f'{FEATURE}/circular reference'):
            looper = open_line(('3', '2')).widgets[0].widgets[0]
            assert ui.run_on_main(looper.looper_wgt.isChecked)
            ui.click_widget(looper.looper_wgt)
            ui.wait_until(lambda: _wf._notified(main, 'Circular reference detected'),
                          message="Unlooping a cycle didn't warn about it")
            ui.wait_until(looper.looper_wgt.isChecked,
                          message="Unlooping a cycle didn't keep Loop checked")
            assert saved(('3', '2')).get('looper') is True, "The cycle was saved"

        with ui.feature(f'{FEATURE}/conditional'):
            fields = open_line(('2', '3')).widgets[1]
            assert not ui.run_on_main(fields.condition_wgt.isVisible)
            ui.click_widget(fields.conditional_wgt)
            ui.wait_until(lambda: saved(('2', '3')).get('conditional') is True,
                          message="Checking Conditional didn't save it")
            ui.wait_until(fields.condition_wgt.isVisible,
                          message="Conditional didn't show the condition")
            assert saved(('2', '3')).get('condition') == 'true'

        with ui.feature(f'{FEATURE}/branch'):
            fields = open_line(('1', '2')).widgets[1]
            assert ui.run_on_main(fields.branch_wgt.isVisible), (
                "A connection from a condition doesn't show its branch")
            _wf._choose(ui, fields.branch_wgt, 'False')
            ui.wait_until(lambda: saved(('1', '2')).get('branch') == 'False',
                          message="Choosing a branch didn't save it")
            fields = open_line(('2', '3')).widgets[1]
            assert not ui.run_on_main(fields.branch_wgt.isVisible), (
                "A connection from a text block shows a branch")

        with ui.feature(f'{FEATURE}/mappings'):
            mappings = open_line(('2', '3')).widgets[0].widgets[1]
            buttons = mappings.tree_buttons.inner_widget
            ui.click_widget(buttons.btn_add)
            ui.wait_until(lambda: len(saved(('2', '3')).get('mappings.data', [])) == 1,
                          message="Adding a mapping didn't save it")
            ui.run_on_main(lambda: mappings.tree.setCurrentItem(mappings.tree.topLevelItem(0)))
            ui.click_widget(buttons.btn_delete)
            ui.wait_until(lambda: saved(('2', '3')).get('mappings.data') == [],
                          message="Deleting the mapping didn't save it")
    finally:
        _wf._remove_rows(main, ui)
