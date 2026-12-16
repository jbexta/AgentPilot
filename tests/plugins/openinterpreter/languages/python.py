import json
from unittest import SkipTest

from gui.tests import _load_mirror
from plugins.openinterpreter.computer import Computer

helpers = _load_mirror('plugins.openinterpreter.languages.subprocess_language')


def _error(out):
    error = json.loads(out)
    assert error['status'] == 'error', f"Gave {error}"
    return error['result']


def test_run_python(main, ui):
    from jupyter_client.kernelspec import KernelSpecManager, NoSuchKernel
    try:
        KernelSpecManager().get_kernel_spec('python3')
    except NoSuchKernel:
        raise SkipTest("No python3 Jupyter kernel")

    with ui.feature('Plugins/openinterpreter/Languages/Python'):
        computer = Computer()
        try:
            def run(code):
                return helpers.run_code(computer, 'python', code, timeout=60)

            assert run('x = 2\nprint(x * 21)') == '42\n'
            assert run('x + 1') == '3', "The kernel didn't keep x"
            assert 'ZeroDivisionError' in _error(run('1 / 0'))
            assert 'SyntaxError' in _error(run('def (:'))
            chunks = computer.run(
                'python', "from IPython.display import HTML\nHTML('<b>z</b>')")
            assert {'type': 'code', 'format': 'html',
                    'content': '<b>z</b>'} in chunks, f"Gave {chunks}"
            streamed = list(computer.run('python', 'print(1)\nprint(2)',
                                         stream=True))
            lines = {c['content'] for c in streamed
                     if c['format'] == 'active_line'}
            assert lines and lines <= {1, 2}, f"Streamed {streamed}"
            printed = ''.join(c['content'] for c in streamed
                              if c['format'] == 'output')
            assert printed == '1\n2\n', f"Printed {printed!r}"
        finally:
            computer.terminate()
