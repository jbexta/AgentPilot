from gui.tests import _load_mirror

_wf = _load_mirror('plugins.workflows.members.workflow')


def test_user(main, ui):
    with _wf._scratch(), ui.feature(
            'Plugins/workflows/Members/User/voice input'):
        wf = _wf._make(main, _wf._config(
            _wf._member(1, {'_TYPE': 'user', 'name': 'You'})))
        user = wf.members['1']
        # Stopping without capturing, or starting twice, does nothing
        _wf._on_loop(user.stop_capture())
        user._capturing = True
        try:
            _wf._on_loop(user.start_capture())
            assert user._audio is None, "A second capture was started"
        finally:
            user._capturing = False
        assert not _wf._messages(wf), "A voice message was saved"
