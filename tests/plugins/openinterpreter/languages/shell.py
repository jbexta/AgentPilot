import os
import platform

from gui.tests import _load_mirror
from plugins.openinterpreter.computer import Computer
from plugins.openinterpreter.languages.shell import (
    Shell, has_multiline_commands, preprocess_shell,
)

F = 'Plugins/openinterpreter/Languages/Shell'
helpers = _load_mirror('plugins.openinterpreter.languages.subprocess_language')


def test_shell(main, ui):
    with ui.feature(F):
        assert Shell.aliases == ['bash', 'sh', 'zsh', 'batch', 'bat']
        expected = (['cmd.exe'] if platform.system() == 'Windows'
                    else [os.environ.get('SHELL', 'bash')])
        assert Shell().start_cmd == expected, f"Starts {Shell().start_cmd}"

    with ui.feature(f'{F}/active line markers'):
        assert preprocess_shell('echo a\necho b') == (
            'echo "##active_line1##"\necho a\n'
            'echo "##active_line2##"\necho b\n'
            'echo "##end_of_execution##"')
        loop = 'for i in 1 2; do\necho $i\ndone'
        assert preprocess_shell(loop) == (
            loop + '\necho "##end_of_execution##"'), (
            "Markers were added to a multiline script")
        for line in ('ls |', 'a && ', 'a || ', 'x=1 \\', 'if true; then',
                     'while true', 'for f in *', 'f() {', 'cat <(',
                     '(', 'do'):
            assert has_multiline_commands(line), f"{line!r} isn't multiline"
        for line in ('echo ok', 'echo format', 'ls -la', ''):
            assert not has_multiline_commands(line), f"{line!r} is multiline"
        assert Shell().detect_active_line('x ##active_line12##') == 12
        assert Shell().detect_active_line('plain') is None


def test_run_shell(main, ui):
    helpers.require(Shell().start_cmd[0])
    with ui.feature(f'{F}/runs code'):
        computer = Computer()
        try:
            out = helpers.run_code(computer, 'bash', 'echo hi\nZZ_X=4')
            assert 'hi' in out, f"Output was {out!r}"
            out = helpers.run_code(computer, 'bash', 'echo "x=$ZZ_X"')
            assert 'x=4' in out, f"The session wasn't kept: {out!r}"
            out = helpers.run_code(computer, 'bash', 'echo oops >&2')
            assert 'oops' in out, f"stderr wasn't returned: {out!r}"
            out = helpers.run_code(
                computer, 'bash', 'for i in 1 2; do\necho "n$i"\ndone')
            assert 'n1' in out and 'n2' in out, f"Loop gave {out!r}"
        finally:
            computer.terminate()
