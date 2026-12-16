from gui.tests import _load_mirror

_wf = _load_mirror('plugins.workflows.widgets.workflow_settings')


def test_probability_settings(main, ui):
    ws, row_id, settings = _wf._open_member(main, ui, 'probability',
                                            'ProbabilitySettings')
    fields = settings.widgets[0]

    def shown():
        return {key for key in ('probability', 'mean', 'std_dev')
                if getattr(fields, f'{key}_wgt').isVisible()}
    try:
        with ui.feature('Plugins/workflows/Member settings/Probability'):
            assert ui.run_on_main(shown) == {'probability'}, (
                f"Uniform mode shows {ui.run_on_main(shown)}")
            ui.click_widget(fields.probability_wgt.inner_widget)
            ui.press('end')
            _wf._wait_saved(ui, row_id, '1', 'probability', 100)

            _wf._choose(ui, fields.mode_wgt, 'Gaussian')
            _wf._wait_saved(ui, row_id, '1', 'mode', 'Gaussian')
            ui.wait_until(lambda: shown() == {'mean', 'std_dev'},
                          message="Gaussian mode didn't swap in mean and spread")
            ui.click_widget(fields.std_dev_wgt.inner_widget)
            ui.press('home')
            _wf._wait_saved(ui, row_id, '1', 'std_dev', 1)

            _wf._choose(ui, fields.mode_wgt, 'Uniform')
            ui.wait_until(lambda: shown() == {'probability'},
                          message="Uniform mode didn't bring back the probability")
    finally:
        _wf._remove_rows(main, ui)
