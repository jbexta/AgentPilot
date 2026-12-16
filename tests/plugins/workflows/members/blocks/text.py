from gui.tests import _load_mirror

_wf = _load_mirror('plugins.workflows.members.workflow')


def test_text_templates(main, ui):
    with _wf._scratch(), ui.feature(
            'Plugins/workflows/Engine/Templates/syntax errors'):
        count = ui.run_on_main(
            lambda: len(main.notification_manager.notifications))
        wf = _wf._make(main, _wf._config(
            _wf._member(1, _wf._text('Out', '{% if %}x'))))
        assert _wf._run(wf) == [('1', 'block', '{% if %}x')], (
            f"A broken template gave {_wf._messages(wf)}")
        ui.wait_until(
            lambda: len(main.notification_manager.notifications) > count,
            message="A broken template showed no warning")
