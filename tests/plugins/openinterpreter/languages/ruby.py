from gui.tests import _load_mirror
from plugins.openinterpreter.computer import Computer

F = 'Plugins/openinterpreter/Languages/Ruby'
helpers = _load_mirror('plugins.openinterpreter.languages.subprocess_language')


def test_run_ruby(main, ui):
    helpers.require('irb')
    with ui.feature(f'{F}/runs code'):
        computer = Computer()
        try:
            out = helpers.run_code(computer, 'ruby', 'puts 6 * 7')
            assert '42' in out, f"Output was {out!r}"
        finally:
            computer.terminate()
