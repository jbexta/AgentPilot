from plugins.openinterpreter.computer import Computer, computer
from plugins.openinterpreter.terminal import Terminal


class _Fake:
    name = 'Fake'

    def __init__(self):
        self.calls = []

    def run(self, code):
        self.calls.append(('run', code))
        yield {'type': 'console', 'format': 'output', 'content': code}

    def stop(self):
        self.calls.append(('stop',))

    def terminate(self):
        self.calls.append(('terminate',))


def test_computer(main, ui):
    with ui.feature('Plugins/openinterpreter/Computer'):
        assert isinstance(computer, Computer), "No shared computer"
        assert isinstance(computer.terminal, Terminal)
        assert computer.terminal.computer is computer

        c = Computer()
        assert c.languages is c.terminal.languages
        c.languages = [_Fake]
        assert c.terminal.languages == [_Fake], "Setting languages was lost"
        assert c.run('fake', 'hi') == [
            {'type': 'console', 'format': 'output', 'content': 'hi'}]
        session = c.terminal._active_languages['fake']
        c.stop()
        c.terminate()
        assert session.calls == [('run', 'hi'), ('stop',), ('terminate',)], (
            f"Calls were {session.calls}")
        assert c.terminal._active_languages == {}
