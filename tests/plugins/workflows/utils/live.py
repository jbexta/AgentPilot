import asyncio
import base64
import os
import struct
import tempfile
import wave
from types import SimpleNamespace

from gui.tests import _load_mirror

_wf = _load_mirror('plugins.workflows.members.workflow')
F = 'Plugins/workflows/Engine/Live voice'


def _event(type_, **attrs):
    return SimpleNamespace(type=type_, **attrs)


class _FakeConnection:
    """A GPT-Live connection replaying ``events``, recording what's sent."""

    def __init__(self, handshake=(), events=()):
        self.sent = []
        self.handshake = list(handshake)
        self.events = list(events)
        self.exited = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.exited = True

    async def send(self, message):
        self.sent.append(message)

    async def recv(self):
        return self.handshake.pop(0)

    async def __aiter__(self):
        for event in self.events:
            yield event


class _FakeOpenAI:
    connection = None

    def __init__(self, api_key):
        conn = _FakeOpenAI.connection
        self.live = SimpleNamespace(
            connect=lambda: conn,
            sideband=SimpleNamespace(connect=lambda session_id: conn))


def _connect(session, connection):
    """Connect ``session`` to ``connection``, return its events once the
    connection has replayed its own."""
    import openai
    real = openai.AsyncOpenAI
    openai.AsyncOpenAI = _FakeOpenAI
    _FakeOpenAI.connection = connection
    try:
        async def connect():
            await session.connect()
            if session._reader_task is not None:
                await session._reader_task
            events = []
            while not session.events.empty():
                events.append(session.events.get_nowait())
            return events
        return _wf._on_loop(connect())
    finally:
        openai.AsyncOpenAI = real


def _pcm(amplitude, ms):
    samples = int(24000 * ms / 1000)
    return struct.pack(f'<{samples}h', *([amplitude] * samples))


def test_live_voice(main, ui):
    from plugins.workflows.utils.live import (
        AudioHandler, LiveClient, LiveSession, LocalVAD)
    try:
        import openai  # noqa: F401
    except ImportError:
        openai = None

    def session(**kwargs):
        async def make():
            return LiveSession(api_key='ap-test', model_name='gpt-live',
                               **kwargs)
        return _wf._on_loop(make())

    with ui.feature(F + '/session config'):
        live = session(voice='Cedar', instructions='Hi', delegation={
            'type': 'responses'})
        assert live._build_session_config() == {
            'model': 'gpt-live', 'instructions': 'Hi',
            'audio': {'output': {'voice': 'cedar'},
                      'format': {'type': 'audio/pcm', 'rate': 24000}},
            'delegation': {'type': 'responses'}}, (
            f"The config is {live._build_session_config()}")
        default = session()
        assert (default.voice, default.instructions, default.delegation) == (
            'marin', '', {'type': 'client'}), "The defaults are wrong"
        assert session(voice='').voice == 'marin'
        accept = live.accept_config()
        assert accept['type'] == 'live' and 'format' not in accept['audio'], (
            f"A phone call's config is {accept}")
        if openai is not None:
            conn = _FakeConnection(handshake=[
                _event('session.updated'),
                _event('session.started', session=SimpleNamespace(id='s1'))])
            _connect(live, conn)
            assert conn.sent[0] == {'type': 'session.start',
                                    'session': live._build_session_config()}
            assert live.session_id == 's1', "The session id wasn't kept"

            conn = _FakeConnection()
            call = session(session_id='sip-1')
            _connect(call, conn)
            assert conn.sent == [], "Joining a call started a new session"

            conn = _FakeConnection(handshake=[_event(
                'error', error=SimpleNamespace(message='bad key'))])
            failing = session()
            try:
                _connect(failing, conn)
                raise AssertionError("A failed start didn't raise")
            except Exception as e:
                assert 'GPT-Live error: bad key' in str(e), str(e)
            assert not failing.is_open, "A failed session is open"

    with ui.feature(F + '/events'):
        audio = base64.b64encode(b'\x01\x02').decode()
        conn = _FakeConnection(
            events=[
                _event('session.output_audio.delta', delta=audio),
                _event('session.input_transcript.delta', delta='Yo'),
                _event('session.output_transcript.delta', delta='Hi'),
                _event('session.output_transcript.delta', delta=''),
                _event('session.delegation.created', delegation=(
                    SimpleNamespace(id='d1', target='client'))),
                _event('session.delegation.created', delegation=(
                    SimpleNamespace(id='d2', target='server'))),
                _event('error', error=SimpleNamespace(message='oops')),
                _event('session.closed', reason='done'),
                _event('session.output_transcript.delta', delta='late'),
            ])
        streamed = session()

        async def read():
            streamed._cm = streamed._conn = conn
            streamed._reader_task = asyncio.ensure_future(
                streamed._read_events())
            await streamed._reader_task
            return [streamed.events.get_nowait()
                    for _ in range(streamed.events.qsize())]
        events = _wf._on_loop(read())
        assert events == [
            ('audio', b'\x01\x02'), ('user_transcript', 'Yo'),
            ('transcript', 'Hi'), ('delegation', 'd1'), ('error', 'oops'),
            ('closed', 'done')], f"The session streamed {events}"

    with ui.feature(F):
        assert streamed.is_open, "The session closed after streaming"
        _wf._on_loop(streamed.send_audio(b'\x01\x02'))
        _wf._on_loop(streamed.append_commentary('Say it', 'd1'))
        _wf._on_loop(streamed.append_thinking('Note'))
        _wf._on_loop(streamed.append_instructions('Be brief'))
        assert conn.sent == [
            {'type': 'session.input_audio.append', 'audio': audio},
            {'type': 'session.commentary.append', 'delegation_id': 'd1',
             'content': 'Say it'},
            {'type': 'session.thinking.append', 'delegation_id': None,
             'content': 'Note'},
            {'type': 'session.instructions.append', 'delegation_id': None,
             'content': 'Be brief'},
        ], f"The session sent {conn.sent}"

    with ui.feature(F + '/close'):
        sent = len(conn.sent)
        _wf._on_loop(streamed.close())
        assert conn.sent[sent:] == [{'type': 'session.close'}], (
            f"Closing sent {conn.sent[sent:]}")
        assert conn.exited and not streamed.is_open
        _wf._on_loop(streamed.close())
        assert len(conn.sent) == sent + 1, "Closing twice closed it twice"

    with ui.feature(F + '/closed session'):
        idle = session()
        assert not idle.is_open
        _wf._on_loop(idle.send_audio(b'\x00\x00'))
        _wf._on_loop(idle.append_commentary('x'))
        _wf._on_loop(streamed.append_thinking('x'))
        _wf._on_loop(streamed.append_instructions('x'))
        assert len(conn.sent) == sent + 1, (
            f"A closed session sent {conn.sent[sent + 1:]}")
        client = LiveClient(member=None)
        assert not client.is_open
        _wf._on_loop(client.append_commentary('x'))
        _wf._on_loop(client.append_thinking('x'))
        client.play(b'\x00\x00')
        _wf._on_loop(client.stop())

    with ui.feature(F + '/wav files'):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, 'ap.wav')
        try:
            pcm = _pcm(1000, 50)
            assert AudioHandler.write_wav(path, pcm) == path
            with wave.open(path, 'rb') as wav:
                got = (wav.getnchannels(), wav.getsampwidth(),
                       wav.getframerate(), wav.readframes(wav.getnframes()))
            assert got == (1, 2, 24000, pcm), f"The WAV is {got[:3]}"
        finally:
            if os.path.exists(path):
                os.remove(path)
            os.rmdir(folder)

    with ui.feature(F + '/voice activity'):
        vad = LocalVAD()
        assert vad.feed(b'') is None
        assert vad.feed(_pcm(2000, 100)) is None, "100 ms counted as speech"
        assert vad.feed(_pcm(0, 100)) is None
        assert vad.feed(_pcm(2000, 100)) is None, (
            "A pause didn't reset the speech before it started")
        assert vad.feed(_pcm(2000, 100)) == 'speech_started'
        assert vad.feed(_pcm(2000, 100)) is None
        got = [vad.feed(_pcm(0, 100)) for _ in range(7)]
        assert got == [None] * 6 + ['speech_stopped'], (
            f"700 ms of silence gave {got}")
        assert vad.feed(_pcm(0, 100)) is None
