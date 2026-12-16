import io
from contextlib import redirect_stdout

from plugins.openinterpreter.languages.python import Python
from plugins.openinterpreter.languages.shell import Shell
from plugins.openinterpreter.terminal import Terminal

F = 'Plugins/openinterpreter/Terminal'


class _Echo:
    """A fake language that takes the computer and yields fixed chunks."""
    name = 'Echo'
    aliases = ['ec']

    def __init__(self, computer):
        self.computer = computer
        self.runs = []
        self.stopped = 0
        self.terminated = 0

    def run(self, code):
        self.runs.append(code)
        yield {'type': 'console', 'format': 'active_line', 'content': 1}
        yield {'type': 'console', 'format': 'output', 'content': 'a'}
        yield {'type': 'console', 'format': 'output', 'content': 'b'}
        yield {'type': 'code', 'format': 'html', 'content': '<i>'}
        yield {'type': 'console', 'format': 'output', 'content': 'c'}

    def stop(self):
        self.stopped += 1

    def terminate(self):
        self.terminated += 1


class _Plain(_Echo):
    name = 'Plain'
    aliases = []

    def __init__(self):
        super().__init__(computer=None)


def _terminal():
    computer = object()
    terminal = Terminal(computer)
    terminal.languages = [_Echo, _Plain]
    return terminal, computer


def test_get_language(main, ui):
    with ui.feature(f'{F}/get_language()'):
        terminal, _ = _terminal()
        for name in ('Echo', 'echo', 'ECHO', 'ec', 'EC'):
            assert terminal.get_language(name) is _Echo, (
                f"{name!r} didn't find Echo")
        assert terminal.get_language('plain') is _Plain
        assert terminal.get_language('nope') is None
        assert terminal.get_language('') is None

        real = Terminal(None)
        names = [lang.name for lang in real.languages]
        assert names == ['Ruby', 'Python', 'Shell', 'JavaScript', 'HTML',
                         'AppleScript', 'R', 'PowerShell', 'React'], names
        for alias in ('bash', 'SH', 'zsh', 'batch', 'bat', 'shell'):
            assert real.get_language(alias) is Shell, f"{alias!r} isn't Shell"
        assert real.get_language('py') is Python
        assert real.get_language('cobol') is None


def test_run(main, ui):
    expected = [
        {'type': 'console', 'format': 'output', 'content': 'ab'},
        {'type': 'code', 'format': 'html', 'content': '<i>'},
        {'type': 'console', 'format': 'output', 'content': 'c'},
    ]

    with ui.feature(f'{F}/run()'):
        terminal, _ = _terminal()
        assert terminal.run('echo', 'x') == expected, (
            "Chunks weren't merged as expected")
        assert terminal.run('plain', '') == expected

    with ui.feature(f'{F}/run()/streaming'):
        terminal, _ = _terminal()
        chunks = terminal.run('echo', 'x', stream=True)
        assert not isinstance(chunks, list), "stream=True returned a list"
        chunks = list(chunks)
        assert len(chunks) == 5, f"Streamed {len(chunks)} chunks, not 5"
        assert chunks[0]['format'] == 'active_line'

    with ui.feature(f'{F}/run()/display'):
        terminal, _ = _terminal()
        printed = io.StringIO()
        with redirect_stdout(printed):
            terminal.run('echo', 'x', display=True)
        assert printed.getvalue() == 'ab<i>c', (
            f"Printed {printed.getvalue()!r}")
        printed = io.StringIO()
        with redirect_stdout(printed):
            terminal.run('echo', 'x')
        assert printed.getvalue() == '', "Printed without display=True"

    with ui.feature(f'{F}/run()/sessions'):
        terminal, computer = _terminal()
        terminal.run('echo', 'one')
        terminal.run('echo', 'two')
        session = terminal._active_languages['echo']
        assert session.runs == ['one', 'two'], (
            "The second run didn't reuse the session")
        assert session.computer is computer, "Echo wasn't given the computer"
        terminal.run('plain', '')
        assert terminal._active_languages['plain'].computer is None
        assert set(terminal._active_languages) == {'echo', 'plain'}


def test_stop_and_terminate(main, ui):
    with ui.feature(f'{F}/stop()'):
        terminal, _ = _terminal()
        terminal.stop()
        terminal.run('echo', 'x')
        terminal.run('plain', 'x')
        terminal.stop()
        sessions = list(terminal._active_languages.values())
        assert [s.stopped for s in sessions] == [1, 1], "Not every one stopped"
        assert [s.terminated for s in sessions] == [0, 0]

        stream = terminal.run('echo', 'x', stream=True)
        next(stream)
        stream.close()
        assert terminal._active_languages['echo'].stopped == 2, (
            "Closing a stream early didn't stop it")
        assert terminal._active_languages['echo'].runs == ['x', 'x'], (
            "Stopping lost the session")

    with ui.feature(f'{F}/terminate()'):
        sessions = list(terminal._active_languages.values())
        terminal.terminate()
        assert [s.terminated for s in sessions] == [1, 1]
        assert terminal._active_languages == {}, "Sessions were kept"
        terminal.terminate()
        terminal.run('echo', 'y')
        assert terminal._active_languages['echo'] not in sessions, (
            "The next run didn't start afresh")
