from gui.tests import _load_mirror
from plugins.openinterpreter.computer import Computer

F = 'Plugins/openinterpreter/Languages/JavaScript'
helpers = _load_mirror('plugins.openinterpreter.languages.subprocess_language')


def test_run_javascript(main, ui):
    helpers.require('node')
    with ui.feature(f'{F}/runs code'):
        computer = Computer()
        try:
            out = helpers.run_code(computer, 'javascript',
                                   'console.log(6 * 7)')
            assert '42' in out, f"Output was {out!r}"
            assert 'Welcome to Node' not in out
        finally:
            computer.terminate()
