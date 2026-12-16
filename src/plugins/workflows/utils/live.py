"""Live voice: a GPT-Live session (openai>=3.16, full duplex and server-driven,
so audio and transcripts just stream both ways while it's open), the client a
workflow holds for a member, Qt mic/speaker I/O at the API's native 24 kHz mono
int16 (GUI thread only), and an energy-based voice-activity detector."""
import asyncio
import audioop
import base64
import wave

from PySide6.QtCore import QObject, QTimer
from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QAudioSink, QMediaDevices

SAMPLE_RATE = 24000
SAMPLE_WIDTH = 2  # int16
CHANNELS = 1

PCM_FORMAT = {'type': 'audio/pcm', 'rate': SAMPLE_RATE}
DELTA_EVENTS = {
    'session.output_audio.delta': 'audio',
    'session.output_transcript.delta': 'transcript',
    'session.input_transcript.delta': 'user_transcript',
}


class LiveSession:
    def __init__(self, api_key, model_name, voice='marin', instructions='', delegation=None, session_id=None):
        """With ``session_id`` the session already exists (a phone call accepted via
        the SIP webhook) and this attaches to it by sideband instead of starting one."""
        self.api_key = api_key
        self.model_name = model_name
        self.voice = (voice or 'marin').lower()
        self.instructions = instructions or ''
        self.delegation = delegation or {'type': 'client'}
        self.session_id = session_id

        self._client = None
        self._cm = None
        self._conn = None
        self._reader_task = None
        self._closed = False

        # A single ordered stream of tagged events the member drains:
        #   ('audio', bytes) | ('transcript', str) | ('user_transcript', str)
        #   | ('delegation', str) | ('closed', str) | ('error', str)
        self.events: asyncio.Queue = asyncio.Queue()

    @property
    def is_open(self):
        return self._conn is not None and not self._closed

    def _build_session_config(self, for_sip=False):
        audio = {'output': {'voice': self.voice}}
        if not for_sip:  # SIP media format is negotiated by the carrier
            audio['format'] = PCM_FORMAT
        return {
            'model': self.model_name,
            'instructions': self.instructions,
            'audio': audio,
            'delegation': self.delegation,
        }

    def accept_config(self):
        """Session config for ``client.live.sessions.accept`` on an incoming SIP call."""
        return {'type': 'live', **self._build_session_config(for_sip=True)}

    async def connect(self):
        from openai import AsyncOpenAI
        self._client = AsyncOpenAI(api_key=self.api_key)
        if self.session_id:
            self._cm = self._client.live.sideband.connect(session_id=self.session_id)
        else:
            self._cm = self._client.live.connect()
        self._conn = await self._cm.__aenter__()
        if not self.session_id:
            await self._conn.send({'type': 'session.start', 'session': self._build_session_config()})
            while True:
                event = await self._conn.recv()
                etype = getattr(event, 'type', '')
                if etype == 'session.started':
                    self.session_id = getattr(getattr(event, 'session', None), 'id', None)
                    break
                if etype == 'error':
                    await self.close()
                    raise Exception(f'GPT-Live error: {self._error_message(event)}')
        self._reader_task = asyncio.create_task(self._read_events())

    async def send_audio(self, pcm16_bytes):
        if not self.is_open:
            return
        b64 = base64.b64encode(pcm16_bytes).decode('utf-8')
        await self._conn.send({'type': 'session.input_audio.append', 'audio': b64})

    async def _append(self, kind, content, delegation_id=None):
        if self.is_open:
            await self._conn.send({
                'type': f'session.{kind}.append', 'delegation_id': delegation_id, 'content': content,
            })

    async def append_commentary(self, content, delegation_id=None):
        """Text the model should say aloud, e.g. delegated work (max 500 tokens)."""
        await self._append('commentary', content, delegation_id)

    async def append_thinking(self, content, delegation_id=None):
        """Silent context, e.g. the progress of delegated work (max 500 tokens)."""
        await self._append('thinking', content, delegation_id)

    async def append_instructions(self, content):
        """Something new for the running model, e.g. that a call has been answered."""
        await self._append('instructions', content)

    @staticmethod
    def _error_message(event):
        err = getattr(event, 'error', None)
        return getattr(err, 'message', str(err)) if err is not None else 'live error'

    async def _read_events(self):
        reason = 'disconnected'
        try:
            async for event in self._conn:
                etype = getattr(event, 'type', '')
                if tag := DELTA_EVENTS.get(etype):
                    if delta := getattr(event, 'delta', ''):
                        self.events.put_nowait((tag, base64.b64decode(delta) if tag == 'audio' else delta))
                elif etype == 'session.delegation.created':
                    delegation = getattr(event, 'delegation', None)
                    print(f'GPT-Live delegation: {delegation}')
                    if getattr(delegation, 'target', '') == 'client':
                        self.events.put_nowait(('delegation', delegation.id))
                elif etype == 'session.closed':
                    reason = getattr(event, 'reason', '')
                    break
                elif etype == 'error':
                    self.events.put_nowait(('error', self._error_message(event)))
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self.events.put_nowait(('error', str(e)))
        finally:
            self.events.put_nowait(('closed', reason))

    async def close(self):
        if self._closed:
            return
        self._closed = True
        if self._conn is not None and self._reader_task is not None:
            try:
                await self._conn.send({'type': 'session.close'})
                await asyncio.wait_for(self._reader_task, timeout=5)
            except Exception:
                pass
        if self._reader_task is not None and not self._reader_task.done():
            self._reader_task.cancel()
            try:
                await self._reader_task
            except (asyncio.CancelledError, Exception):
                pass
        if self._cm is not None:
            try:
                await self._cm.__aexit__(None, None, None)
            except Exception:
                pass
        self._conn = None


class LiveClient:
    def __init__(self, member):
        self.member = member
        self.session = None
        self.audio = None
        self.pending_session_id = None  # an accepted phone call waiting for the member to attach
        self.pending_instructions = None  # sent once that call's session is open

    @property
    def is_open(self):
        return self.session is not None and self.session.is_open

    @property
    def events(self):
        return self.session.events

    async def start(self, api_key, model_name, voice, instructions, delegation, session_id=None):
        """With ``session_id``, join that session (a phone call) by sideband: no local audio devices."""
        await self.stop()
        self.session = LiveSession(
            api_key=api_key,
            model_name=model_name,
            voice=voice,
            instructions=instructions,
            delegation=delegation,
            session_id=session_id,
        )
        await self.session.connect()
        if self.pending_instructions:
            await self.session.append_instructions(self.pending_instructions)
            self.pending_instructions = None
        if session_id is None:
            self.audio = AudioHandler()
            self.audio.start_capture(self._on_mic_chunk)

    def _on_mic_chunk(self, pcm):
        if self.is_open:
            asyncio.ensure_future(self.session.send_audio(pcm))

    def play(self, pcm):
        if self.audio is not None:
            self.audio.play_pcm(pcm)

    async def append_commentary(self, content, delegation_id=None):
        if self.is_open:
            await self.session.append_commentary(content, delegation_id)

    async def append_thinking(self, content, delegation_id=None):
        if self.is_open:
            await self.session.append_thinking(content, delegation_id)

    async def stop(self):
        if self.audio is not None:
            self.audio.close()
            self.audio = None
        if self.session is not None:
            await self.session.close()
            self.session = None


def _pcm_format():
    fmt = QAudioFormat()
    fmt.setSampleRate(SAMPLE_RATE)
    fmt.setChannelCount(CHANNELS)
    fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
    return fmt


class AudioHandler(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._fmt = _pcm_format()

        self._source = None
        self._cap_io = None
        self._capture_cb = None
        self._captured = bytearray()

        self._sink = None
        self._play_io = None
        self._play_buffer = bytearray()
        self._drain_timer = QTimer(self)
        self._drain_timer.setInterval(10)
        self._drain_timer.timeout.connect(self._drain)

    # ---- capture ----
    def start_capture(self, callback=None):
        """Start mic capture. ``callback(pcm_bytes)`` is invoked per chunk (may be None)."""
        self._capture_cb = callback
        self._captured = bytearray()
        device = QMediaDevices.defaultAudioInput()
        self._source = QAudioSource(device, self._fmt, self)
        self._cap_io = self._source.start()
        if self._cap_io is not None:
            self._cap_io.readyRead.connect(self._on_capture_ready)

    def _on_capture_ready(self):
        if self._cap_io is None:
            return
        data = self._cap_io.readAll()
        if not data:
            return
        chunk = bytes(data.data())
        self._captured.extend(chunk)
        if self._capture_cb is not None:
            self._capture_cb(chunk)

    def stop_capture(self):
        """Stop mic capture and return all captured PCM bytes."""
        if self._source is not None:
            self._source.stop()
            self._source = None
        self._cap_io = None
        self._capture_cb = None
        return bytes(self._captured)

    # ---- playback ----
    def start_playback(self):
        if self._sink is not None:
            return
        device = QMediaDevices.defaultAudioOutput()
        self._sink = QAudioSink(device, self._fmt, self)
        self._play_io = self._sink.start()
        self._play_buffer = bytearray()
        self._drain_timer.start()

    def play_pcm(self, pcm_bytes):
        if self._sink is None:
            self.start_playback()
        self._play_buffer.extend(pcm_bytes)
        self._drain()

    def _drain(self):
        if self._sink is None or self._play_io is None:
            return
        while self._play_buffer:
            free = self._sink.bytesFree()
            if free <= 0:
                break
            chunk = bytes(self._play_buffer[:free])
            written = self._play_io.write(chunk)
            if written <= 0:
                break
            del self._play_buffer[:written]

    def stop(self):
        """Instant silence — used for barge-in."""
        self._drain_timer.stop()
        self._play_buffer = bytearray()
        if self._sink is not None:
            self._sink.stop()
            self._sink = None
        self._play_io = None

    def close(self):
        self.stop()
        self.stop_capture()

    # ---- files ----
    @staticmethod
    def write_wav(path, pcm_bytes):
        with wave.open(path, 'wb') as wav:
            wav.setnchannels(CHANNELS)
            wav.setsampwidth(SAMPLE_WIDTH)
            wav.setframerate(SAMPLE_RATE)
            wav.writeframes(pcm_bytes)
        return path


# TODO: webrtcvad / silero-vad seam for more robust endpointing.
class LocalVAD:
    silence_threshold_rms = 500
    min_silence_ms = 700
    min_speech_ms = 200

    def __init__(self):
        self._in_speech = False
        self._speech_ms = 0.0
        self._silence_ms = 0.0

    def feed(self, pcm_bytes):
        """Feed a PCM16 chunk; return 'speech_started' / 'speech_stopped' on transitions, else None."""
        if not pcm_bytes:
            return None
        rms = audioop.rms(pcm_bytes, SAMPLE_WIDTH)
        dur_ms = len(pcm_bytes) / SAMPLE_WIDTH / SAMPLE_RATE * 1000.0

        if rms >= self.silence_threshold_rms:
            self._speech_ms += dur_ms
            self._silence_ms = 0.0
            if not self._in_speech and self._speech_ms >= self.min_speech_ms:
                self._in_speech = True
                return 'speech_started'
        else:
            if self._in_speech:
                self._silence_ms += dur_ms
                if self._silence_ms >= self.min_silence_ms:
                    self._in_speech = False
                    self._speech_ms = 0.0
                    self._silence_ms = 0.0
                    return 'speech_stopped'
            else:
                self._speech_ms = 0.0
        return None
