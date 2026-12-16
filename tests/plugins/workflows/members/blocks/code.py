from gui.tests import _load_mirror
from plugins.workflows.managers.environments import Environment

_wf = _load_mirror('plugins.workflows.members.workflow')
F = 'Plugins/workflows/Members/Code'


def _code(main, code):
    """Run a Code member, return its ``(role, output)`` and the error."""
    wf = _wf._make(main, _wf._config(_wf._member(
        1, {'_TYPE': 'code', 'data': code})))
    try:
        _wf._run(wf)
        error = None
    except Exception as e:
        error = e
    messages = _wf._messages(wf)
    assert len(messages) == 1, f"The code saved {messages}"
    return messages[0][1:], error


def test_code(main, ui):
    with _wf._scratch():
        with ui.feature(F + '/errors'):
            output, error = _code(main, 'raise ValueError("boom")')
            assert output == ('error', 'boom'), f"It output {output}"
            assert error is not None and 'boom' in str(error), (
                "Code that raised didn't end the run")
            output, error = _code(main, 'return (')
            assert output[0] == 'error' and error is not None, (
                f"Code that doesn't parse output {output}")

        with ui.feature(F + '/environment variables'):
            env = Environment({})

            def run(code):
                return ui.run_on_main(lambda: env.run_code(
                    'Python', env.wrap_code('Python', code, {})))
            assert ('No environment variable found for `AP_TEST_NO_SUCH_VAR`'
                    in run('return get_os_environ("AP_TEST_NO_SUCH_VAR")'))
            assert '"output": true' in run(
                'return bool(get_os_environ("PATH"))')
            output, error = _code(main, 'return get_os_environ("PATH")')
            assert output[0] == 'error' and 'get_os_environ' in output[1], (
                "The default environment has get_os_environ")
