from gui.tests import _load_mirror
from plugins.openinterpreter.computer import Computer

F = 'Plugins/openinterpreter/Languages/R'
helpers = _load_mirror('plugins.openinterpreter.languages.subprocess_language')


def test_run_r(main, ui):
    helpers.require('R')
    with ui.feature(f'{F}/runs code'):
        computer = Computer()
        try:
            out = helpers.run_code(computer, 'r', 'print(6 * 7)')
            assert '42' in out, f"Output was {out!r}"
        finally:
            computer.terminate()
