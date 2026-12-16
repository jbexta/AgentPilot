from gui.tests import _load_mirror
from plugins.openinterpreter.computer import Computer

F = 'Plugins/openinterpreter/Languages/AppleScript'
helpers = _load_mirror('plugins.openinterpreter.languages.subprocess_language')


def test_run_applescript(main, ui):
    helpers.require('osascript')
    with ui.feature(f'{F}/runs code'):
        computer = Computer()
        try:
            out = helpers.run_code(computer, 'applescript', 'log "zz hi"')
            assert 'zz hi' in out, f"Output was {out!r}"
        finally:
            computer.terminate()
