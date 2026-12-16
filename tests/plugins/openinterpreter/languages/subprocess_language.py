import io
import os
import queue
import shutil
import tempfile
import threading
from unittest import SkipTest

from plugins.openinterpreter.computer import Computer
from plugins.openinterpreter.languages.ruby import Ruby
from plugins.openinterpreter.languages.shell import Shell
from plugins.openinterpreter.languages.subprocess_language import (
    SubprocessLanguage,
)

F = 'Plugins/openinterpreter/Subprocess sessions'


def run_code(computer, language, code, timeout=30):
    """Run ``code`` on ``computer`` in a thread, failing if it doesn't
    finish within ``timeout`` seconds, and return its output text."""
    result = {}
    thread = threading.Thread(
        target=lambda: result.update(out=computer.run(language, code)),
        daemon=True,
    )
    thread.start()
    thread.join(timeout)
    assert 'out' in result, f"{language} didn't finish within {timeout}s"
    return ''.join(str(chunk['content']) for chunk in result['out']
                   if chunk['format'] == 'output')


def require(command):
    """Skip unless ``command`` is installed."""
    if not shutil.which(command):
        raise SkipTest(f"{command} isn't installed")


class _Bash(SubprocessLanguage):
    name = 'ZZBash'

    def __init__(self):
        super().__init__()
        self.start_cmd = ['bash']

    def preprocess_code(self, code):
        return code + '\necho "##end_of_execution##"'

    def detect_end_of_execution(self, line):
        return '##end_of_execution##' in line


def _drain(lang):
    chunks = []
    while True:
        try:
            chunks.append(lang.output_queue.get_nowait())
        except queue.Empty:
            return chunks


def _io_lines(*lines):
    return io.StringIO(''.join(lines))


class _Lines:
    def __init__(self, error):
        self.error = error

    def readline(self):
        raise self.error


def test_subprocess_session(main, ui):
    require('bash')
    with ui.feature(F):
        computer = Computer()
        computer.languages = [_Bash]
        try:
            assert run_code(computer, 'zzbash', 'echo one\nZZ_V=7') == (
                'one\n'), "Output wasn't read up to the end marker"
            assert run_code(computer, 'zzbash', 'echo "v=$ZZ_V"') == (
                'v=7\n'), "The process wasn't kept between runs"
        finally:
            computer.terminate()


def test_output_handling(main, ui):
    with ui.feature(f'{F}/output lines'):
        lang = Shell()
        lang.handle_stream_output(_io_lines(
            '##active_line2##\n', 'hello ##active_line3##\n', 'plain\n',
        ), False)
        assert _drain(lang) == [
            {'type': 'console', 'format': 'active_line', 'content': 2},
            {'type': 'console', 'format': 'output', 'content': '\n'},
            {'type': 'console', 'format': 'active_line', 'content': 3},
            {'type': 'console', 'format': 'output', 'content': 'hello \n'},
            {'type': 'console', 'format': 'output', 'content': 'plain\n'},
        ]
        assert not lang.done.is_set(), "Ended without an end marker"

        ruby = Ruby()
        ruby.code_line_count = 1
        ruby.handle_stream_output(
            _io_lines('puts 1\n', '=> nil\n', '1\n'), False)
        assert _drain(ruby) == [
            {'type': 'console', 'format': 'output', 'content': '1\n'},
        ], "Filtered lines weren't dropped"

    with ui.feature(f'{F}/end of execution'):
        lang = Shell()
        lang.handle_stream_output(
            _io_lines('done ##end_of_execution##\n'), False)
        assert lang.done.is_set(), "The end marker didn't end the run"
        assert _drain(lang) == [
            {'type': 'console', 'format': 'output', 'content': 'done'}]

        lang = Shell()
        lang.handle_stream_output(_io_lines('##end_of_execution##\n'), False)
        assert lang.done.is_set() and _drain(lang) == []

        lang = Shell()
        lang.handle_stream_output(_io_lines('KeyboardInterrupt\n'), True)
        assert lang.done.is_set(), "KeyboardInterrupt didn't end the run"
        assert _drain(lang) == [{'type': 'console', 'format': 'output',
                                 'content': 'KeyboardInterrupt'}]
        lang = Shell()
        lang.handle_stream_output(_io_lines('KeyboardInterrupt\n'), False)
        assert not lang.done.is_set(), "stdout KeyboardInterrupt ended it"

        ruby = Ruby()
        ruby.handle_stream_output(
            _io_lines('##execution_error##\n', 'oops\n'), False)
        assert ruby.done.is_set(), "An error marker didn't end the run"

    with ui.feature(f'{F}/closed stream'):
        lang = Shell()
        lang.handle_stream_output(
            _Lines(ValueError('I/O operation on closed file.')), False)
        try:
            lang.handle_stream_output(_Lines(ValueError('boom')), False)
            raise AssertionError("Another ValueError was swallowed")
        except ValueError as exc:
            assert str(exc) == 'boom'


def test_start_failure(main, ui):
    with ui.feature(f'{F}/start failure'):
        lang = Shell()
        lang.start_cmd = [os.path.join(tempfile.mkdtemp(), 'no-such-shell')]
        chunks = list(lang.run('echo hi'))
        assert len(chunks) == 1, f"Gave {chunks}"
        assert chunks[0]['format'] == 'output'
        assert 'FileNotFoundError' in chunks[0]['content'], (
            f"The error wasn't returned: {chunks[0]['content']!r}")
        assert lang.process is None
        os.rmdir(os.path.dirname(lang.start_cmd[0]))
