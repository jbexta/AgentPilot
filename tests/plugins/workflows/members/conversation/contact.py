from gui.tests import _load_mirror

_wf = _load_mirror('plugins.workflows.members.workflow')


def test_contact(main, ui):
    with _wf._scratch(), ui.feature('Plugins/workflows/Members/Contact'):
        wf = _wf._make(main, _wf._config(
            _wf._member(1, _wf._text('A', 'question')),
            _wf._member(2, {'_TYPE': 'contact', 'name': 'Sam'}),
            _wf._member(3, _wf._text('C', 'Sam said {{ sam_2 }}')),
            inputs=[_wf._link(1, 2), _wf._link(2, 3)]))
        assert _wf._run(wf) == [('1', 'block', 'question')], (
            f"The run didn't wait for the contact: {_wf._messages(wf)}")
        ui.run_on_main(lambda: wf.save_message('contact', 'yes', '2'))
        _wf._run(wf, from_member_id='2')
        assert _wf._messages(wf)[-1] == ('3', 'block', 'Sam said yes'), (
            f"The contact's reply wasn't used: {_wf._messages(wf)}")
