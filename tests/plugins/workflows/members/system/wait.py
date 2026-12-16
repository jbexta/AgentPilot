import time

from gui.tests import _load_mirror

_wf = _load_mirror('plugins.workflows.members.workflow')
F = 'Plugins/workflows/Members/Wait'


def test_wait(main, ui):
    def wait(**config):
        wf = _wf._make(main, _wf._config(_wf._member(
            1, {'_TYPE': 'wait', **config})))
        started = time.monotonic()
        messages = _wf._run(wf)
        return messages, time.monotonic() - started

    with _wf._scratch():
        with ui.feature(F + '/units'):
            messages, elapsed = wait(duration=0.005, unit='minutes')
            assert 0.25 <= elapsed < 3, (
                f"0.005 minutes took {elapsed:.2f}s, not 0.3s")
            assert messages[0][1] == 'sys', f"The chat has {messages}"
            messages, elapsed = wait(duration=0.0001, unit='hours')
            assert 0.3 <= elapsed < 3, (
                f"0.0001 hours took {elapsed:.2f}s, not 0.36s")
