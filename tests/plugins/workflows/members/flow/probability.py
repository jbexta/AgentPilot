import re

from gui.tests import _load_mirror

_wf = _load_mirror('plugins.workflows.members.workflow')
F = 'Plugins/workflows/Members/Probability'


def test_probability(main, ui):
    def roll(**config):
        wf = _wf._make(main, _wf._config(_wf._member(
            1, {'_TYPE': 'probability', **config})))
        messages = _wf._run(wf)
        assert [m[:2] for m in messages] == [('1', 'sys')], (
            f"The roll saved {messages}")
        return messages[0][2]

    with _wf._scratch():
        with ui.feature(F):
            assert re.fullmatch(r'Probability: (True|False) \(rolled \d+, '
                                r'needed <=50\)', roll()), roll()

        with ui.feature(F + '/gaussian'):
            passed = roll(mode='Gaussian', mean=100, std_dev=0)
            assert passed.startswith('Probability: True'), passed
            assert 'effective 100.0, mean=100, std_dev=0' in passed, passed
            failed = roll(mode='Gaussian', mean=-50, std_dev=0)
            assert failed.startswith('Probability: False'), failed
            assert 'effective 0.0' in failed, (
                f"The probability wasn't limited to 0: {failed}")
