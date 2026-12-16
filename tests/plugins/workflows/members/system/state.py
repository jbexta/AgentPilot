from gui.tests import _load_mirror

_wf = _load_mirror('plugins.workflows.members.workflow')


def test_set_variable(main, ui):
    with _wf._scratch(), ui.feature(
            'Plugins/workflows/Members/Set Variable/missing name'):
        wf = _wf._make(main, _wf._config(_wf._member(
            1, {'_TYPE': 'state', 'variable': '  ', 'value': 'x'})))
        error = _wf._run_error(wf)
        assert 'needs a variable name' in str(error), (
            f"A missing name raised {error!r}")
