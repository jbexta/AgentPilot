import ast

from plugins.openinterpreter.languages.jupyter_language import (
    JupyterLanguage, preprocess_python,
)


def _markers(code):
    return [int(m.split('##')[0])
            for m in code.split('##active_line')[1:]]


def test_active_line_markers(main, ui):
    with ui.feature(
            'Plugins/openinterpreter/Languages/Python/active line markers'):
        code = preprocess_python(
            'x = 1\n\n# note\nif x:\n    print(x)\nelse:\n    y = 2\n')
        assert _markers(code) == [1, 2, 3, 4, 5, 7], (
            f"Markers were {_markers(code)} in {code!r}")
        assert '\n\n' not in code, "Blank lines were kept"
        assert 'pass' in code, "The comment didn't become pass"
        ast.parse(code)

        code = preprocess_python(
            'try:\n    a = 1\nexcept Exception:\n    b = 2\n'
            'finally:\n    c = 3')
        assert {2, 4, 6} <= set(_markers(code)), (
            f"Try blocks weren't marked: {code!r}")

        code = preprocess_python('def f():\n    return 1\nf()')
        assert _markers(code) == [1, 2, 3], f"Gave {code!r}"

        for magic in ('%time x = 1\n\nprint(x)', '!ls\nprint(1)'):
            code = preprocess_python(magic)
            assert '##active_line' not in code, f"Marked {magic!r}"
            assert '\n\n' not in code

        code = preprocess_python('s = """\n\n# kept\n"""\nprint(s)')
        assert '# kept' in code, "A comment inside a string was replaced"

        try:
            preprocess_python('def (:')
            raise AssertionError("Invalid code was marked")
        except SyntaxError:
            pass

        assert JupyterLanguage.detect_active_line(
            None, '##active_line3##\nhello\n') == ('hello\n', 3)
        assert JupyterLanguage.detect_active_line(None, 'hi\n') == (
            'hi\n', None)
        assert JupyterLanguage.aliases == ['py']
